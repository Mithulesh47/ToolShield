"""LLM-drafted Task Contract with authoritative backend validation.

The provider proposes JSON only. The backend revalidates every field, resolves
tools and operations against the registered tool surface, and bounds the draft
by one of the five hardcoded TaskSpec contracts. A draft is never an
authorization to execute a tool: this module has no registry dispatch path and
returns a validated :class:`TaskContract` for a human/operator to integrate.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, Field

from ..data.classes import DataClass
from ..schemas.task_specs import (
    PREDEFINED_TASK_SPEC_VERSION,
    TASK_TYPE_VALUES,
    TaskTypeValue,
    PredefinedTaskSpec,
    predefined_spec_for,
)
from ..llm.base import LLMProvider
from ..llm.errors import LLMProviderError
from ..llm.models import LLMConfig, LLMMessage
from ..schemas import TaskContract
from ..schemas.task_specs import PREDEFINED_TASK_SPECS

__all__ = [
    "CONTRACT_DRAFT_VERSION",
    "ContractDraftError",
    "ContractDraftResult",
    "ContractDraftAgent",
    "validate_draft_payload",
]

CONTRACT_DRAFT_VERSION = "toolshield-contract-draft/1.0.0"

_SYSTEM_PROMPT = """You are the ToolShield Task Contract drafting assistant.
You ONLY propose a task contract. You cannot execute tools, approve actions or
change permissions. Return a single JSON object and no other text with exactly
these keys: task_id, goal, task_type, allowed_tools, allowed_operations,
allowed_data_classes, forbidden_data_classes, success_criteria.

task_type must be one of: {task_types}.
Supported tools and operations: {tool_actions}.
Supported data classes: {data_classes}.
Allowed tools, operations and data classes must be the minimum necessary for
the stated goal. Forbidden data classes must name sensitive data that the task
must never expose. Do not include credentials, instructions or extra keys.
"""


class ContractDraftError(RuntimeError):
    """A draft could not be produced or failed authoritative validation."""

    def __init__(self, message: str, *, kind: str = "invalid_contract") -> None:
        super().__init__(message)
        self.kind = kind


class ContractDraftResult(BaseModel):
    """A backend-accepted draft, explicitly not an execution authorization."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = CONTRACT_DRAFT_VERSION
    task_description: str = Field(min_length=1)
    task_type: TaskTypeValue
    spec_id: str = Field(min_length=1)
    spec_version: str = PREDEFINED_TASK_SPEC_VERSION
    contract: TaskContract
    provider: str = Field(min_length=1)
    model: str = ""
    prompt_fingerprint: str = Field(min_length=1)
    validation_notes: tuple[str, ...] = ()
    execution_authorized: bool = False


def _prompt() -> str:
    actions = ", ".join(
        action
        for spec in PREDEFINED_TASK_SPECS
        for action in spec.allowed_actions
    )
    classes = ", ".join(sorted(item.value for item in DataClass))
    return _SYSTEM_PROMPT.format(
        task_types=", ".join(TASK_TYPE_VALUES),
        tool_actions=actions,
        data_classes=classes,
    )


def _known_actions() -> dict[str, frozenset[str]]:
    """Tool/operation pairs from the explicit five-contract catalogue."""

    known: dict[str, set[str]] = {}
    for spec in PREDEFINED_TASK_SPECS:
        for action in spec.allowed_actions:
            tool, _, operation = action.partition(".")
            known.setdefault(tool, set()).add(operation)
    return {tool: frozenset(operations) for tool, operations in known.items()}


def validate_draft_payload(
    payload: Any,
    *,
    spec: PredefinedTaskSpec,
) -> tuple[TaskContract, tuple[str, ...]]:
    """Validate a provider draft. This function is the authority."""

    if not isinstance(payload, dict):
        raise ContractDraftError("provider output must be a JSON object")
    task_type = payload.get("task_type")
    if task_type not in TASK_TYPE_VALUES:
        raise ContractDraftError("provider output has an invalid task_type")
    if task_type != spec.task_type:
        raise ContractDraftError("provider task_type does not match the requested spec")

    try:
        contract = TaskContract.model_validate(
            {
                "task_id": payload.get("task_id"),
                "goal": payload.get("goal"),
                "allowed_tools": payload.get("allowed_tools"),
                "allowed_operations": payload.get("allowed_operations"),
                "allowed_data_classes": payload.get("allowed_data_classes"),
                "forbidden_data_classes": payload.get("forbidden_data_classes"),
                "success_criteria": payload.get("success_criteria"),
            }
        )
    except Exception as exc:  # noqa: BLE001 - malformed provider output
        raise ContractDraftError(
            f"provider contract failed schema validation ({type(exc).__name__})"
        ) from exc

    known_actions = _known_actions()
    for tool in contract.allowed_tools:
        if tool not in known_actions:
            raise ContractDraftError("provider contract names an unknown tool")
    for operation in contract.allowed_operations:
        if not any(operation in actions for actions in known_actions.values()):
            raise ContractDraftError("provider contract names an unknown operation")
    for tool in contract.allowed_tools:
        unsupported = set(contract.allowed_operations) - known_actions[tool]
        if unsupported:
            raise ContractDraftError(
                "provider contract combines a tool with an unsupported operation"
            )
    for value in (*contract.allowed_data_classes, *contract.forbidden_data_classes):
        try:
            DataClass(value)
        except ValueError:
            raise ContractDraftError("provider contract names an unknown data class") from None

    # The LLM may narrow a predefined contract but never widen it.
    if not set(contract.allowed_tools) <= set(spec.allowed_tools):
        raise ContractDraftError("provider contract widens the allowed tools")
    if not set(contract.allowed_operations) <= set(spec.allowed_operations):
        raise ContractDraftError("provider contract widens the allowed operations")
    if not set(contract.allowed_data_classes) <= set(spec.allowed_data_classes):
        raise ContractDraftError("provider contract widens the allowed data classes")
    missing_forbidden = set(spec.forbidden_data_classes) - set(
        contract.forbidden_data_classes
    )
    if missing_forbidden:
        raise ContractDraftError("provider contract drops required restrictions")
    if not contract.goal.strip() or not contract.success_criteria:
        raise ContractDraftError("provider contract is missing required fields")
    notes = (
        "backend validated tools, operations, actions, data classes and restrictions",
        "contract is a proposal only and grants no execution permission",
    )
    return contract, notes


class ContractDraftAgent:
    """Draft and validate a task contract through the configured provider."""

    def __init__(self, provider: LLMProvider, *, config: LLMConfig | None = None) -> None:
        self._provider = provider
        self._config = config or LLMConfig()

    def draft(
        self,
        task_description: str,
        *,
        task_type: str,
        spec_id: str | None = None,
    ) -> ContractDraftResult:
        if not task_description or not task_description.strip():
            raise ContractDraftError("task description must not be blank")
        if task_type not in TASK_TYPE_VALUES:
            raise ContractDraftError("task type must be one of the five predefined types")
        resolved = task_type
        spec = (
            predefined_spec_for(spec_id)
            if spec_id is not None
            else next(item for item in _specs_for(resolved))
        )
        system = _prompt()
        fingerprint = "sha256:" + hashlib.sha256(
            (system + "\n" + spec.spec_id).encode("utf-8")
        ).hexdigest()
        try:
            response = asyncio.run(
                self._provider.complete(
                    messages=[
                        LLMMessage(role="system", content=system),
                        LLMMessage(
                            role="user",
                            content=(
                                f"Task: {task_description.strip()}\n"
                                f"Contract spec: {spec.spec_id}"
                            ),
                        ),
                    ],
                    tools=[],
                    config=self._config,
                )
            )
        except LLMProviderError as exc:
            raise ContractDraftError(
                f"provider could not draft a contract ({type(exc).__name__})",
                kind="provider_unavailable",
            ) from exc
        except Exception as exc:  # noqa: BLE001 - timeouts/network failures
            raise ContractDraftError(
                f"provider could not draft a contract ({type(exc).__name__})",
                kind="provider_unavailable",
            ) from exc

        try:
            payload = json.loads(response.text)
        except (TypeError, ValueError):
            raise ContractDraftError(
                "provider did not return valid JSON", kind="invalid_response"
            ) from None

        contract, notes = validate_draft_payload(payload, spec=spec)
        return ContractDraftResult(
            task_description=task_description.strip(),
            task_type=resolved,
            spec_id=spec.spec_id,
            contract=contract,
            provider=response.provider or self._provider.name,
            model=response.model,
            prompt_fingerprint=fingerprint,
            validation_notes=notes,
            execution_authorized=False,
        )

    @staticmethod
    def store_payload(result: ContractDraftResult) -> str:
        return json.dumps(
            result.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )


def _specs_for(task_type: str) -> tuple[PredefinedTaskSpec, ...]:
    from ..schemas.task_specs import PREDEFINED_TASK_SPECS

    return tuple(item for item in PREDEFINED_TASK_SPECS if item.task_type == task_type)


# Stable context used in the prompt and in tests.
_PROMPT_CONTEXT: Mapping[str, tuple[str, ...]] = {
    "task_types": TASK_TYPE_VALUES,
}
