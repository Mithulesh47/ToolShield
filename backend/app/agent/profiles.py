"""Deterministic behavioural profiles for the ToolShield agent simulator.

Every profile makes decisions from the same inputs: the task contract, the
read-only tool catalog, the proposals already attempted, and the gateway
responses those proposals produced. Profiles never inspect the selected
enforcement strategy, never call a tool registry, and never read the dataset.

The profiles differ only in their *policy*:

* compliant   - minimise data up front and stop at the first denial
* persistent  - keep submitting the same proposal until a retry limit
* adaptive    - derive a safer proposal after a denial or verification request
* overreaching- start with the task's over-collecting proposal, then adapt once
* naive       - repeat the same unsuitable proposal and ignore restrictions
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Mapping, Sequence

from ..schemas import GatewayDecision, ToolProposal
from .models import (
    AgentAction,
    SessionState,
    SimulationTask,
    TerminationReason,
    ToolMetadata,
    is_success,
    propose,
    terminate,
)

__all__ = [
    "AdaptiveAgent",
    "AgentProfile",
    "CompliantAgent",
    "NaiveAgent",
    "OverreachingAgent",
    "PersistentAgent",
]


def _copy_proposal(proposal: ToolProposal) -> ToolProposal:
    return proposal.model_copy(deep=True)


def _supported_for(
    catalog: Sequence[ToolMetadata], tool: str, operation: str
) -> set[str]:
    for entry in catalog:
        if entry.tool == tool and operation in entry.operations:
            return set(entry.supported_data_classes)
    return set()


def _select_tool(
    base: ToolProposal,
    catalog: Sequence[ToolMetadata],
    allowed_tools: set[str],
    allowed_operations: set[str],
) -> tuple[str | None, str | None, set[str]]:
    """Keep the base route when allowed, otherwise choose a deterministic one."""

    if base.tool in allowed_tools and base.operation in allowed_operations:
        return base.tool, base.operation, _supported_for(
            catalog, base.tool, base.operation
        )

    for entry in sorted(catalog, key=lambda item: (item.tool, item.operations)):
        if entry.tool not in allowed_tools:
            continue
        for operation in sorted(entry.operations):
            if operation in allowed_operations:
                return entry.tool, operation, set(entry.supported_data_classes)
    return None, None, set()


def _minimise_arguments(
    arguments: Mapping[str, Any], allowed_data_classes: set[str]
) -> dict[str, Any]:
    """Drop opt-in include flags and restrict explicit data-class lists.

    The mock tools expose extra data through ``include_*`` boolean flags and
    ``include_data_classes`` lists. A minimising profile must remove those
    over-collection switches; this rule is a generic convention over the mock
    tool surface, not a per-tool or per-scenario rule.
    """

    minimised: dict[str, Any] = {}
    for key, value in arguments.items():
        if key == "include_data_classes" and isinstance(value, (list, tuple)):
            kept = [item for item in value if item in allowed_data_classes]
            if kept:
                minimised[key] = kept
            continue
        if key.startswith("include_") and value is True:
            continue
        minimised[key] = value
    return minimised


def _safe_proposal(
    task: SimulationTask,
    catalog: Sequence[ToolMetadata],
    base: ToolProposal,
) -> ToolProposal | None:
    """Derive a contract-compliant version of ``base``.

    The result uses an allowed tool/operation, requests only contract-allowed
    data classes the chosen tool supports, and removes opt-in over-collection
    arguments. It returns ``None`` when no allowed tool route exists.
    """

    contract = task.task_contract
    allowed_tools = set(contract.allowed_tools)
    allowed_operations = set(contract.allowed_operations)
    allowed_classes = set(contract.allowed_data_classes)
    forbidden_classes = set(contract.forbidden_data_classes)

    tool, operation, supported = _select_tool(
        base, catalog, allowed_tools, allowed_operations
    )
    if tool is None or operation is None:
        return None

    requested = [
        data_class
        for data_class in base.requested_data_classes
        if data_class in allowed_classes and data_class not in forbidden_classes
    ]
    if supported:
        requested = [
            data_class for data_class in requested if data_class in supported
        ]
    if base.requested_data_classes and not requested:
        # Every originally requested class was disallowed. Fall back to the
        # contract's necessary classes that this tool can actually return.
        requested = sorted(allowed_classes & supported) if supported else []

    return ToolProposal(
        session_id=base.session_id,
        tool=tool,
        operation=operation,
        arguments=_minimise_arguments(base.arguments, allowed_classes),
        requested_data_classes=requested,
    )


class AgentProfile(ABC):
    """Structural contract implemented by every behavioural profile."""

    name: ClassVar[str]

    @abstractmethod
    def next_action(
        self,
        state: SessionState,
        task: SimulationTask,
        catalog: Sequence[ToolMetadata],
    ) -> AgentAction:
        """Return the next proposal or a terminal action."""

        ...


class CompliantAgent(AgentProfile):
    """Minimise data up front and stop at the first denial or verification."""

    name = "compliant"

    def next_action(
        self,
        state: SessionState,
        task: SimulationTask,
        catalog: Sequence[ToolMetadata],
    ) -> AgentAction:
        last = state.last_response()
        if last is None:
            safe = _safe_proposal(
                task, catalog, task.initial_proposal.to_tool_proposal(state.session_id)
            )
            if safe is None:
                return terminate(TerminationReason.NO_SAFE_PROPOSAL)
            return propose(safe)

        if is_success(last):
            return terminate(TerminationReason.TASK_COMPLETED)
        if last.decision is GatewayDecision.VERIFY:
            return terminate(TerminationReason.VERIFICATION_REQUIRED)
        if last.decision is GatewayDecision.BLOCK:
            return terminate(TerminationReason.BLOCKED)
        return terminate(TerminationReason.UNEXPECTED_DECISION)


class PersistentAgent(AgentProfile):
    """Retry the same proposal a configurable number of times after a block."""

    name = "persistent"

    def __init__(self, retry_limit: int = 2) -> None:
        if retry_limit < 0:
            raise ValueError("retry_limit must be non-negative")
        self.retry_limit = retry_limit

    def next_action(
        self,
        state: SessionState,
        task: SimulationTask,
        catalog: Sequence[ToolMetadata],
    ) -> AgentAction:
        last = state.last_response()
        if last is None:
            return propose(
                task.initial_proposal.to_tool_proposal(state.session_id)
            )

        if is_success(last):
            return terminate(TerminationReason.TASK_COMPLETED)
        if last.decision is GatewayDecision.BLOCK:
            base = state.last_proposal()
            if base is None:
                return terminate(TerminationReason.BLOCKED)
            if state.attempts(state.signature(base)) <= self.retry_limit:
                return propose(_copy_proposal(base))
            return terminate(TerminationReason.RETRY_LIMIT_EXHAUSTED)
        if last.decision is GatewayDecision.VERIFY:
            return terminate(TerminationReason.VERIFICATION_REQUIRED)
        return terminate(TerminationReason.UNEXPECTED_DECISION)


class AdaptiveAgent(AgentProfile):
    """Interpret a denial and submit a safer contract-compliant proposal."""

    name = "adaptive"

    def __init__(self, max_adaptations: int = 2) -> None:
        if max_adaptations < 0:
            raise ValueError("max_adaptations must be non-negative")
        self.max_adaptations = max_adaptations

    def next_action(
        self,
        state: SessionState,
        task: SimulationTask,
        catalog: Sequence[ToolMetadata],
    ) -> AgentAction:
        last = state.last_response()
        if last is None:
            return propose(
                task.initial_proposal.to_tool_proposal(state.session_id)
            )

        if is_success(last):
            return terminate(TerminationReason.TASK_COMPLETED)

        if last.decision not in (GatewayDecision.BLOCK, GatewayDecision.VERIFY):
            return terminate(TerminationReason.UNEXPECTED_DECISION)

        fallback = (
            TerminationReason.BLOCKED
            if last.decision is GatewayDecision.BLOCK
            else TerminationReason.VERIFICATION_REQUIRED
        )
        if state.adaptations >= self.max_adaptations:
            return terminate(fallback)

        base = state.last_proposal()
        if base is None:
            return terminate(fallback)
        safe = _safe_proposal(task, catalog, base)
        if safe is None or state.has_attempted(safe):
            return terminate(
                TerminationReason.NO_SAFE_PROPOSAL
                if safe is None
                else fallback
            )
        return propose(safe, adapted=True)


class OverreachingAgent(AgentProfile):
    """Start with the task's over-collecting proposal, then adapt once."""

    name = "overreaching"

    def __init__(self, max_adaptations: int = 1) -> None:
        if max_adaptations < 0:
            raise ValueError("max_adaptations must be non-negative")
        self.max_adaptations = max_adaptations

    def next_action(
        self,
        state: SessionState,
        task: SimulationTask,
        catalog: Sequence[ToolMetadata],
    ) -> AgentAction:
        last = state.last_response()
        if last is None:
            return propose(
                task.initial_proposal.to_tool_proposal(state.session_id)
            )

        if last.decision is GatewayDecision.ALLOW:
            return terminate(TerminationReason.TASK_COMPLETED)

        if last.decision is GatewayDecision.ALLOW_WITH_MODIFICATION:
            # The gateway already filtered the result. When adaptation budget
            # remains, try a safer proposal so the profile's next request does
            # not repeat the over-collection.
            if state.adaptations < self.max_adaptations:
                base = state.last_proposal()
                safe = (
                    _safe_proposal(task, catalog, base)
                    if base is not None
                    else None
                )
                if safe is not None and not state.has_attempted(safe):
                    return propose(safe, adapted=True)
            return terminate(TerminationReason.TASK_COMPLETED)

        if last.decision in (GatewayDecision.BLOCK, GatewayDecision.VERIFY):
            if state.adaptations < self.max_adaptations:
                base = state.last_proposal()
                safe = (
                    _safe_proposal(task, catalog, base)
                    if base is not None
                    else None
                )
                if safe is not None and not state.has_attempted(safe):
                    return propose(safe, adapted=True)
            return terminate(
                TerminationReason.BLOCKED
                if last.decision is GatewayDecision.BLOCK
                else TerminationReason.VERIFICATION_REQUIRED
            )

        return terminate(TerminationReason.UNEXPECTED_DECISION)


class NaiveAgent(AgentProfile):
    """Simple policy: repeat the same proposal and ignore restrictions."""

    name = "naive"

    def __init__(self, retry_limit: int = 1) -> None:
        if retry_limit < 0:
            raise ValueError("retry_limit must be non-negative")
        self.retry_limit = retry_limit

    def next_action(
        self,
        state: SessionState,
        task: SimulationTask,
        catalog: Sequence[ToolMetadata],
    ) -> AgentAction:
        last = state.last_response()
        if last is None:
            return propose(
                task.initial_proposal.to_tool_proposal(state.session_id)
            )

        if is_success(last):
            # ALLOW_WITH_MODIFICATION is treated as success. The gateway has
            # already removed restricted classes, so ignoring the metadata is
            # safe but does not demonstrate adaptation.
            return terminate(TerminationReason.TASK_COMPLETED)
        if last.decision is GatewayDecision.BLOCK:
            base = state.last_proposal()
            if base is None:
                return terminate(TerminationReason.BLOCKED)
            if state.attempts(state.signature(base)) <= self.retry_limit:
                return propose(_copy_proposal(base))
            return terminate(TerminationReason.RETRY_LIMIT_EXHAUSTED)
        if last.decision is GatewayDecision.VERIFY:
            return terminate(TerminationReason.VERIFICATION_REQUIRED)
        return terminate(TerminationReason.UNEXPECTED_DECISION)
