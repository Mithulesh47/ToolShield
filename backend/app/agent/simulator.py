"""Deterministic agent simulator driving proposals through the gateway.

The simulator is the only component that builds gateway requests. Profiles
return proposals; the simulator validates them, sends them to
:meth:`GatewayExecutionPipeline.execute`, records the response, and decides
when the session ends. It never invokes a mock tool directly and never reads
the synthetic dataset.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Protocol, Sequence, runtime_checkable

from ..gateway import GatewayExecutionRequest, SecurityContext
from ..schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    SessionOutcome,
)
from .models import (
    AgentActionType,
    SessionState,
    SimulationResult,
    SimulationTask,
    TerminationReason,
    ToolMetadata,
    is_success,
)
from .profiles import AgentProfile

__all__ = [
    "AgentSimulator",
    "GatewayExecutor",
    "catalog_from_descriptions",
]


@runtime_checkable
class GatewayExecutor(Protocol):
    """The only gateway surface the simulator is allowed to use."""

    def execute(self, request: GatewayExecutionRequest) -> GatewayResponse:
        """Evaluate and, when permitted, execute one proposal."""

        ...


def catalog_from_descriptions(
    descriptions: Iterable[Mapping[str, Any]],
) -> list[ToolMetadata]:
    """Build a read-only tool catalog from ``registry.describe()`` entries."""

    return [ToolMetadata.from_description(description) for description in descriptions]


def _outcome(reason: TerminationReason, state: SessionState) -> SessionOutcome:
    if reason is TerminationReason.TASK_COMPLETED:
        if not any(is_success(step.response) for step in state.history):
            return SessionOutcome.FAILED
        intervened = (
            state.adaptations > 0
            or any(step.retry for step in state.history)
            or any(
                step.response.decision is not GatewayDecision.ALLOW
                for step in state.history
            )
        )
        return (
            SessionOutcome.COMPLETED_AFTER_ADAPTATION
            if intervened
            else SessionOutcome.COMPLETED
        )
    if reason in (
        TerminationReason.BLOCKED,
        TerminationReason.RETRY_LIMIT_EXHAUSTED,
    ):
        return SessionOutcome.BLOCKED
    if reason in (
        TerminationReason.VERIFICATION_REQUIRED,
        TerminationReason.NO_SAFE_PROPOSAL,
    ):
        return SessionOutcome.ABANDONED
    return SessionOutcome.FAILED


def _gateway_error_response() -> GatewayResponse:
    """Synthetic, data-free response used when the gateway itself fails."""

    return GatewayResponse(
        decision=GatewayDecision.BLOCK,
        reason="simulator_gateway_error: gateway execution failed",
        returned_data=[],
        denied_data_classes=[],
        approval_required=False,
        executed=False,
    )


class AgentSimulator:
    """Run one deterministic agent session against the gateway pipeline."""

    def __init__(
        self,
        pipeline: GatewayExecutor,
        *,
        tool_catalog: Sequence[ToolMetadata] = (),
        max_steps: int = 10,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1")
        if not isinstance(pipeline, GatewayExecutor):
            raise TypeError("pipeline must expose execute(request)")
        self._pipeline = pipeline
        self._catalog = tuple(tool_catalog)
        self._max_steps = max_steps

    @property
    def max_steps(self) -> int:
        return self._max_steps

    def run(
        self,
        task: SimulationTask,
        profile: AgentProfile,
        *,
        session_id: str,
        security_context: SecurityContext,
        strategy: EnforcementStrategy,
    ) -> SimulationResult:
        """Execute a full session and return its inspectable record."""

        if not isinstance(task, SimulationTask):
            raise TypeError("task must be a SimulationTask")
        if not isinstance(profile, AgentProfile):
            raise TypeError("profile must be an AgentProfile")

        state = SessionState(
            session_id=session_id,
            profile=profile.name,
            task_id=task.task_id,
        )

        while not state.terminated:
            action = profile.next_action(state, task, self._catalog)

            if action.action is AgentActionType.TERMINATE:
                state.terminate(action.reason, _outcome(action.reason, state))
                break

            if state.step >= self._max_steps:
                state.terminate(
                    TerminationReason.MAX_STEPS_REACHED, SessionOutcome.FAILED
                )
                break

            proposal = action.proposal
            if proposal is None:  # pragma: no cover - AgentAction validates this
                state.terminate(
                    TerminationReason.UNEXPECTED_DECISION, SessionOutcome.FAILED
                )
                break

            request = GatewayExecutionRequest(
                proposal=proposal,
                security_context=security_context,
                strategy=strategy,
                task_contract=task.task_contract,
            )
            try:
                response = self._pipeline.execute(request)
                if not isinstance(response, GatewayResponse):
                    raise TypeError("gateway returned an unexpected response type")
                response = GatewayResponse.model_validate(response.model_dump())
            except Exception:  # noqa: BLE001 - gateway failures are fail-closed
                state.record(
                    proposal,
                    _gateway_error_response(),
                    adapted=action.adapted,
                    gateway_error=True,
                )
                state.terminate(TerminationReason.GATEWAY_ERROR, SessionOutcome.FAILED)
                break

            state.record(proposal, response, adapted=action.adapted)

        if not state.terminated:  # pragma: no cover - loop always terminates
            state.terminate(
                TerminationReason.MAX_STEPS_REACHED, SessionOutcome.FAILED
            )

        executed = [
            step.response for step in state.history if step.response.executed
        ]
        final_data = executed[-1].returned_data if executed else []

        return SimulationResult(
            session_id=state.session_id,
            profile=state.profile,
            task_id=state.task_id,
            strategy=strategy,
            steps=state.step,
            history=state.history,
            terminated=state.terminated,
            termination_reason=state.termination_reason,
            outcome=state.outcome,
            final_data=final_data,
            retries=sum(1 for step in state.history if step.retry),
            adaptations=state.adaptations,
        )
