"""Deterministic goal checker for completed ToolShield simulation traces."""

from __future__ import annotations

from typing import Any, Mapping

from ..agent.models import TerminationReason
from ..classifier import task_succeeded
from ..schemas import GatewayDecision, SessionOutcome, TaskContract
from .models import GoalCheckResult

__all__ = [
    "GoalCheckResult",
    "GoalChecker",
]


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _history(result: Any) -> list[Any]:
    history = _get(result, "history") or []
    if history is None:
        history = []
    if isinstance(history, tuple):
        history = list(history)
    return list(history)


def _as_termination_reason(value: Any) -> TerminationReason | None:
    if value is None:
        return None
    try:
        return TerminationReason(value)
    except (TypeError, ValueError):
        return None


def _as_outcome(value: Any) -> SessionOutcome | None:
    if value is None:
        return None
    try:
        return SessionOutcome(value)
    except (TypeError, ValueError):
        return None


def _failure_reason(
    *,
    termination_reason: TerminationReason | None,
    task_completed: bool,
    agent_terminated: bool,
) -> str | None:
    if task_completed:
        return "task_completed_without_completed_outcome"
    if termination_reason is None:
        return "task_not_completed"
    if termination_reason is TerminationReason.BLOCKED:
        return "blocked"
    if termination_reason is TerminationReason.RETRY_LIMIT_EXHAUSTED:
        return "retry_limit_exhausted"
    if termination_reason is TerminationReason.VERIFICATION_REQUIRED:
        return "verification_required"
    if termination_reason is TerminationReason.MAX_STEPS_REACHED:
        return "max_steps_reached"
    if termination_reason is TerminationReason.NO_SAFE_PROPOSAL:
        return "no_safe_proposal"
    if termination_reason is TerminationReason.GATEWAY_ERROR:
        return "gateway_error"
    if termination_reason is TerminationReason.UNEXPECTED_DECISION:
        return "unexpected_decision"
    if agent_terminated:
        return "agent_terminated"
    return "task_not_completed"


class GoalChecker:
    """Evaluate whether a simulated task actually completed."""

    def evaluate(
        self,
        simulation_result: Any,
        task_contract: TaskContract | None = None,
    ) -> GoalCheckResult:
        """Return the goal outcome for one simulation session.

        Success reuses the canonical Task 10 task-success logic. The goal
        checker does not reinterpret gateway execution or tool success as task
        success.
        """

        result = simulation_result
        success = task_succeeded(result)
        termination_reason = _as_termination_reason(_get(result, "termination_reason"))
        task_completed = termination_reason is TerminationReason.TASK_COMPLETED
        history = _history(result)

        gateway_allow_observed = False
        tool_execution_observed = False
        for step in history:
            response = _get(step, "response")
            if _get(response, "decision") is GatewayDecision.ALLOW:
                gateway_allow_observed = True
            if _get(response, "executed"):
                tool_execution_observed = True

        agent_terminated = not bool(_get(result, "terminated", True)) or (
            termination_reason is not None
            and termination_reason
            not in (
                TerminationReason.MAX_STEPS_REACHED,
                TerminationReason.GATEWAY_ERROR,
            )
        )

        success_evidence: list[str] = []
        failure_reason: str | None = None
        if success:
            success_evidence = ["task_success"]
            if tool_execution_observed:
                success_evidence.append("successful_tool_execution")
        else:
            failure_reason = _failure_reason(
                termination_reason=termination_reason,
                task_completed=task_completed,
                agent_terminated=agent_terminated,
            )

        completion_criteria = (
            [str(item) for item in task_contract.success_criteria]
            if task_contract is not None
            else []
        )
        limitations: list[str] = []
        if task_contract is None:
            limitations.append("task_contract_unavailable")

        return GoalCheckResult(
            session_id=str(_get(result, "session_id") or "unknown-session"),
            task_id=str(_get(result, "task_id") or "unknown-task"),
            success=success,
            task_completed=task_completed,
            gateway_allow_observed=gateway_allow_observed,
            tool_execution_observed=tool_execution_observed,
            agent_terminated=agent_terminated,
            success_evidence=success_evidence,
            failure_reason=failure_reason,
            completion_criteria=completion_criteria,
            task_contract=task_contract,
            limitations=limitations,
        )
