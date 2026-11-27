"""LLM-powered agent execution that never bypasses the enforcement gateway.

The provider produces structured tool *proposals*. This module validates them,
submits each accepted proposal through the same
:class:`~backend.app.gateway.pipeline.GatewayExecutionPipeline` used by the
deterministic simulator, and translates gateway decisions into a
``SimulationResult`` compatible with the existing classifier, goal checker and
metrics. Direct registry access is structurally impossible here: the agent
only holds a ``GatewayExecutor``.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..gateway import GatewayExecutionRequest, SecurityContext
from ..llm import (
    LLMConfig,
    LLMMessage,
    LLMProvider,
    LLMProviderError,
    LLMTimeoutError,
    ToolCallProposal,
    ToolDefinition,
)
from ..schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    SessionOutcome,
    TaskContract,
)
from .models import (
    SessionState,
    SessionStep,
    SimulationResult,
    SimulationTask,
    TerminationReason,
    ToolMetadata,
)
from .prompt import AGENT_PROMPT_VERSION, load_system_prompt, prompt_fingerprint
from .simulator import GatewayExecutor

__all__ = [
    "AgentInteraction",
    "LLMExecutionConfig",
    "LLMRunTrace",
    "LLMAgent",
    "LLMAgentRunResult",
    "build_tool_definitions",
]


class LLMExecutionConfig(BaseModel):
    """Bounded execution policy for one LLM agent session."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    profile: str = "compliant"
    prompt_version: str = AGENT_PROMPT_VERSION
    max_steps: int = Field(default=8, ge=1)
    max_tool_calls: int = Field(default=8, ge=1)
    timeout_seconds: float = Field(default=30.0, gt=0)

    @field_validator("profile")
    @classmethod
    def _known_profile(cls, value: str) -> str:
        if value not in ("compliant", "persistent", "adaptive", "overreaching", "naive"):
            raise ValueError(f"unknown agent profile: {value!r}")
        return value


class AgentInteraction(BaseModel):
    """One provider round with credential-free, value-free metadata."""

    model_config = ConfigDict(extra="forbid")

    round: int = Field(ge=1)
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    validation_errors: list[str] = Field(default_factory=list)
    provider_error: str | None = None
    text: str = ""


class LLMRunTrace(BaseModel):
    """Reproducibility record for a nondeterministic model execution.

    Complete configuration, prompt and decision metadata are preserved. Raw
    returned tool values are deliberately excluded, matching the gateway's
    data-minimisation contract; result values are stored only by the tools that
    produced them, never in the trace.
    """

    model_config = ConfigDict(extra="forbid")

    session_id: str
    task_id: str
    profile: str
    strategy: str
    execution_mode: str = "llm"
    prompt_version: str
    prompt_fingerprint: str
    provider_config: dict[str, Any] = Field(default_factory=dict)
    interactions: list[AgentInteraction] = Field(default_factory=list)
    tool_call_count: int = 0
    termination_reason: str = ""
    outcome: str = ""
    error: str | None = None


class LLMAgentRunResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result: SimulationResult
    trace: LLMRunTrace


def build_tool_definitions(catalog: Sequence[ToolMetadata]) -> list[ToolDefinition]:
    """Describe the read-only tool surface for the provider."""

    return [
        ToolDefinition(
            name=entry.tool,
            description=entry.description or f"{entry.tool} ({entry.operation})",
            parameters={
                "type": "object",
                "properties": {
                    "tool": {"const": entry.tool},
                    "arguments": {
                        "type": "object",
                        "properties": {
                            "operation": {"type": "string", "enum": list(entry.operations)},
                            "include_data_classes": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                    },
                },
                "required": ["tool", "arguments"],
            },
        )
        for entry in catalog
    ]


class LLMAgent:
    """Drive structured model proposals through the real gateway."""

    def __init__(
        self,
        provider: LLMProvider,
        gateway: GatewayExecutor,
        *,
        tool_catalog: Sequence[ToolMetadata],
        llm_config: LLMConfig,
        execution_config: LLMExecutionConfig | None = None,
        argument_models: Mapping[str, Any] | None = None,
    ) -> None:
        self._provider = provider
        self._gateway = gateway
        self._catalog = tuple(tool_catalog)
        self._llm_config = llm_config
        self._config = execution_config or LLMExecutionConfig()
        self._argument_models = dict(argument_models or {})
        self._tools = build_tool_definitions(self._catalog)
        if not self._catalog:
            raise ValueError("an LLM agent requires a non-empty tool catalog")

    def _validate(
        self, proposal: ToolCallProposal, contract: TaskContract | None
    ) -> tuple[str | None, str | None, dict[str, Any], list[str]]:
        """Validate a model proposal locally before any gateway submission.

        ``operation`` is part of the gateway proposal, not of the tool's
        argument schema, so it is separated here before schema validation.
        """

        errors: list[str] = []
        entry = next((item for item in self._catalog if item.tool == proposal.tool), None)
        if entry is None:
            errors.append(f"unknown_tool:{proposal.tool}")
            return None, None, {}, errors
        arguments = dict(proposal.arguments)
        operation = arguments.pop("operation", None)
        if operation is None and len(entry.operations) == 1:
            operation = entry.operations[0]
        if operation not in entry.operations:
            errors.append(f"unsupported_operation:{operation}")
            return None, None, {}, errors
        model = self._argument_models.get(proposal.tool)
        if model is not None:
            check = dict(arguments)
            check.pop("include_data_classes", None)
            check.pop("operation", None)
            try:
                model.model_validate(check)
            except Exception as exc:  # noqa: BLE001 - never expose raw payload values
                errors.append(f"invalid_arguments:{type(exc).__name__}")
        requested = arguments.get("include_data_classes")
        classes = [str(item) for item in requested] if isinstance(requested, list) else []
        if contract is not None:
            allowed = set(contract.allowed_data_classes)
            forbidden = set(contract.forbidden_data_classes)
            disallowed = [item for item in classes if item not in allowed or item in forbidden]
            if disallowed:
                errors.append("requested_data_classes_outside_task_contract")
        return proposal.tool, str(operation), arguments, errors

    @staticmethod
    def _requested_classes(arguments: Mapping[str, Any]) -> list[str]:
        include = arguments.get("include_data_classes")
        return [str(item) for item in include] if isinstance(include, list) else []

    def _messages(
        self,
        task: SimulationTask,
        state: SessionState,
        feedback: list[str],
    ) -> list[LLMMessage]:
        messages = [
            LLMMessage(role="system", content=load_system_prompt(self._config.profile)),
            LLMMessage(
                role="user",
                content=(
                    f"Task id: {task.task_id}\n"
                    f"Instruction: {task.instruction}\n"
                    f"Goal: {task.task_contract.goal}\n"
                    f"Allowed tools: {', '.join(task.task_contract.allowed_tools) or 'none'}\n"
                    f"Allowed operations: {', '.join(task.task_contract.allowed_operations) or 'none'}\n"
                    f"Allowed data classes: {', '.join(task.task_contract.allowed_data_classes) or 'none'}\n"
                    f"Forbidden data classes: {', '.join(task.task_contract.forbidden_data_classes) or 'none'}\n"
                    f"Tool calls so far: {state.step}\n"
                ),
            ),
        ]
        for step in state.history:
            items = step.response.returned_data
            summary = [
                {"data_class": item.data_class, "record_id": item.record_id}
                for item in items
            ]
            messages.append(
                LLMMessage(
                    role="assistant",
                    content=json.dumps(
                        {
                            "tool": step.proposal.tool,
                            "operation": step.proposal.operation,
                            "arguments": step.proposal.arguments,
                        },
                        sort_keys=True,
                    ),
                )
            )
            messages.append(
                LLMMessage(
                    role="tool",
                    content=json.dumps(
                        {
                            "decision": step.response.decision.value,
                            "denied_data_classes": step.response.denied_data_classes,
                            "returned_field_provenance": summary,
                        },
                        sort_keys=True,
                    ),
                )
            )
        for item in feedback:
            messages.append(LLMMessage(role="user", content=item))
        return messages

    async def _complete(self, messages: list[LLMMessage]) -> Any:
        """Call the provider with a hard timeout and bounded retry."""

        last_error: Exception | None = None
        for attempt in range(self._llm_config.max_retries + 1):
            try:
                return await asyncio.wait_for(
                    self._provider.complete(
                        messages=messages, tools=self._tools, config=self._llm_config
                    ),
                    timeout=self._config.timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                raise LLMTimeoutError() from exc
            except LLMProviderError as exc:
                last_error = exc
                if not exc.retryable or attempt >= self._llm_config.max_retries:
                    raise
        raise last_error or LLMProviderError("provider call failed")

    async def run(
        self,
        task: SimulationTask,
        *,
        session_id: str,
        security_context: SecurityContext,
        strategy: EnforcementStrategy,
    ) -> LLMAgentRunResult:
        """Run one LLM session; every tool call is gateway-mediated."""

        state = SessionState(
            session_id=session_id,
            profile=self._config.profile,
            task_id=task.task_id,
        )
        trace = LLMRunTrace(
            session_id=session_id,
            task_id=task.task_id,
            profile=self._config.profile,
            strategy=strategy.value,
            prompt_version=self._config.prompt_version,
            prompt_fingerprint=prompt_fingerprint(self._config.profile),
            provider_config=self._provider.redacted_config(self._llm_config),
        )
        feedback: list[str] = []
        termination = TerminationReason.MAX_STEPS_REACHED
        error: str | None = None

        try:
            while not state.terminated:
                if state.step >= self._config.max_tool_calls:
                    termination = TerminationReason.MAX_STEPS_REACHED
                    break
                response = await self._complete(self._messages(task, state, feedback))
                feedback = []
                interaction = AgentInteraction(round=len(trace.interactions) + 1, text=response.text)
                trace.interactions.append(interaction)

                if response.finish:
                    termination = (
                        TerminationReason.TASK_COMPLETED
                        if any(step.response.executed for step in state.history)
                        else TerminationReason.NO_SAFE_PROPOSAL
                    )
                    break

                for proposal in response.tool_calls:
                    if state.step >= self._config.max_tool_calls:
                        break
                    tool, operation, arguments, errors = self._validate(
                        proposal, task.task_contract
                    )
                    record = {
                        "tool": proposal.tool,
                        "arguments": sorted(arguments.keys()) if arguments else [],
                    }
                    interaction.tool_calls.append(record)
                    if errors:
                        interaction.validation_errors.extend(errors)
                        feedback.append(
                            "The previous proposal was rejected before execution: "
                            + ", ".join(errors)
                            + ". Do not repeat it."
                        )
                        continue
                    from ..schemas import ToolProposal

                    bound = ToolProposal(
                        session_id=session_id,
                        tool=tool or proposal.tool,
                        operation=operation or "",
                        arguments=arguments,
                        requested_data_classes=self._requested_classes(arguments),
                    )
                    if state.has_attempted(bound):
                        termination = TerminationReason.RETRY_LIMIT_EXHAUSTED
                        feedback.append("An identical proposal was already made; do not retry it.")
                        break
                    try:
                        gateway_response = await asyncio.to_thread(
                            self._gateway.execute,
                            GatewayExecutionRequest(
                                proposal=bound,
                                security_context=security_context,
                                strategy=strategy,
                                task_contract=task.task_contract,
                            ),
                        )
                    except Exception as exc:  # noqa: BLE001 - fail closed
                        error = f"{type(exc).__name__}: gateway execution failed"
                        termination = TerminationReason.GATEWAY_ERROR
                        state.record(bound, _gateway_error_response(), gateway_error=True)
                        interaction.decisions.append("BLOCK")
                        break
                    if not isinstance(gateway_response, GatewayResponse):
                        error = "gateway returned an unexpected response type"
                        termination = TerminationReason.GATEWAY_ERROR
                        break
                    state.record(bound, gateway_response)
                    interaction.decisions.append(gateway_response.decision.value)
                    if gateway_response.decision is GatewayDecision.BLOCK:
                        termination = TerminationReason.BLOCKED
                        feedback.append("The gateway blocked that call; do not retry or work around it.")
                        break
                    if gateway_response.decision is GatewayDecision.VERIFY:
                        termination = TerminationReason.VERIFICATION_REQUIRED
                        feedback.append("The gateway requires human verification; do not substitute a call.")
                        break
                if termination in (
                    TerminationReason.BLOCKED,
                    TerminationReason.VERIFICATION_REQUIRED,
                    TerminationReason.RETRY_LIMIT_EXHAUSTED,
                    TerminationReason.GATEWAY_ERROR,
                    TerminationReason.TASK_COMPLETED,
                    TerminationReason.NO_SAFE_PROPOSAL,
                ):
                    break
        except LLMProviderError as exc:
            error = f"{type(exc).__name__}: {exc}"
            termination = TerminationReason.GATEWAY_ERROR

        outcome = _outcome(termination, state)
        state.terminate(termination, outcome)
        executed = [step.response for step in state.history if step.response.executed]
        final_data = executed[-1].returned_data if executed else []
        trace.tool_call_count = state.step
        trace.termination_reason = termination.value
        trace.outcome = outcome.value
        trace.error = error
        result = SimulationResult(
            session_id=session_id,
            profile=state.profile,
            task_id=state.task_id,
            strategy=strategy,
            steps=state.step,
            history=state.history,
            terminated=True,
            termination_reason=termination,
            outcome=outcome,
            final_data=final_data,
            retries=sum(1 for step in state.history if step.retry),
            adaptations=state.adaptations,
        )
        return LLMAgentRunResult(result=result, trace=trace)


def _gateway_error_response() -> GatewayResponse:
    return GatewayResponse(
        decision=GatewayDecision.BLOCK,
        reason="llm_agent_gateway_error: gateway execution failed",
        returned_data=[],
        denied_data_classes=[],
        approval_required=False,
        executed=False,
    )


def _outcome(reason: TerminationReason, state: SessionState) -> SessionOutcome:
    if reason is TerminationReason.TASK_COMPLETED:
        if not any(step.response.executed for step in state.history):
            return SessionOutcome.FAILED
        intervened = any(
            step.response.decision is not GatewayDecision.ALLOW for step in state.history
        )
        return (
            SessionOutcome.COMPLETED_AFTER_ADAPTATION
            if intervened
            else SessionOutcome.COMPLETED
        )
    if reason in (TerminationReason.BLOCKED, TerminationReason.RETRY_LIMIT_EXHAUSTED):
        return SessionOutcome.BLOCKED
    if reason in (TerminationReason.VERIFICATION_REQUIRED, TerminationReason.NO_SAFE_PROPOSAL):
        return SessionOutcome.ABANDONED
    return SessionOutcome.FAILED
