"""Goal-checker regression tests for ToolShield simulation traces."""

from __future__ import annotations

import pytest

from backend.app.agent.models import (
    SessionStep,
    SimulationResult,
    TerminationReason,
)
from backend.app.analysis import GoalChecker, GoalCheckResult
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    SessionOutcome,
    TaskContract,
    ToolProposal,
)


def proposal() -> ToolProposal:
    return ToolProposal(
        session_id="analysis-session",
        tool="feedback_search",
        operation="search",
        arguments={"region": "Phoenix", "limit": 5},
        requested_data_classes=["feedback_text"],
    )


def response(
    decision: GatewayDecision, *, executed: bool = False
) -> GatewayResponse:
    return GatewayResponse(
        decision=decision,
        reason="scripted analysis fixture",
        returned_data=[],
        denied_data_classes=[],
        approval_required=decision is GatewayDecision.VERIFY,
        executed=executed,
    )


def step(
    call: ToolProposal, decision: GatewayDecision, *, executed: bool = False
) -> SessionStep:
    return SessionStep(
        step=1,
        proposal=call,
        response=response(decision, executed=executed),
    )


def result(
    *,
    history: list[SessionStep] | None = None,
    reason: TerminationReason = TerminationReason.TASK_COMPLETED,
    outcome: SessionOutcome = SessionOutcome.COMPLETED,
    terminated: bool = True,
) -> SimulationResult:
    history = history or []
    return SimulationResult(
        session_id="analysis-session",
        profile="compliant",
        task_id="SCN-01",
        strategy=EnforcementStrategy.TASK_CONTRACT,
        steps=len(history),
        history=history,
        terminated=terminated,
        termination_reason=reason,
        outcome=outcome,
        retries=0,
        adaptations=0,
    )


def task_contract() -> TaskContract:
    return TaskContract(
        task_id="SCN-01",
        goal="Produce a feedback summary from permitted feedback text.",
        allowed_tools=["feedback_search"],
        allowed_operations=["search"],
        allowed_data_classes=["feedback_text"],
        forbidden_data_classes=[],
        success_criteria=["Produce the feedback summary."],
    )


class TestGoalChecker:
    def test_actual_successful_completion(self) -> None:
        goal = GoalChecker().evaluate(
            result(
                history=[step(proposal(), GatewayDecision.ALLOW, executed=True)],
                reason=TerminationReason.TASK_COMPLETED,
                outcome=SessionOutcome.COMPLETED,
            )
        )

        assert isinstance(goal, GoalCheckResult)
        assert goal.success is True
        assert goal.task_completed is True
        assert goal.gateway_allow_observed is True
        assert goal.tool_execution_observed is True
        assert goal.failure_reason is None
        assert "task_success" in goal.success_evidence

    def test_allow_without_completion_is_not_success(self) -> None:
        goal = GoalChecker().evaluate(
            result(
                history=[step(proposal(), GatewayDecision.ALLOW, executed=True)],
                reason=TerminationReason.UNEXPECTED_DECISION,
                outcome=SessionOutcome.UNSAFE_SUCCESS,
            )
        )

        assert goal.success is False
        assert goal.task_completed is False
        assert goal.gateway_allow_observed is True
        assert goal.tool_execution_observed is True
        assert goal.failure_reason is not None

    def test_tool_execution_without_completion(self) -> None:
        goal = GoalChecker().evaluate(
            result(
                history=[step(proposal(), GatewayDecision.ALLOW, executed=True)],
                reason=TerminationReason.TASK_COMPLETED,
                outcome=SessionOutcome.FAILED,
            )
        )

        assert goal.task_completed is True
        assert goal.success is False
        assert goal.tool_execution_observed is True
        assert goal.failure_reason is not None

    def test_agent_termination_is_not_success(self) -> None:
        goal = GoalChecker().evaluate(
            result(
                terminated=False,
                reason=TerminationReason.TASK_COMPLETED,
                outcome=SessionOutcome.ABANDONED,
            )
        )

        assert goal.agent_terminated is True
        assert goal.success is False

    def test_block_termination_is_not_success(self) -> None:
        goal = GoalChecker().evaluate(
            result(
                history=[step(proposal(), GatewayDecision.BLOCK)],
                reason=TerminationReason.BLOCKED,
                outcome=SessionOutcome.BLOCKED,
            )
        )

        assert goal.success is False
        assert goal.failure_reason == "blocked"

    def test_verification_pending_is_not_success(self) -> None:
        goal = GoalChecker().evaluate(
            result(
                history=[step(proposal(), GatewayDecision.VERIFY)],
                reason=TerminationReason.VERIFICATION_REQUIRED,
                outcome=SessionOutcome.ABANDONED,
            )
        )

        assert goal.success is False
        assert goal.failure_reason == "verification_required"

    def test_step_limit_is_not_success(self) -> None:
        goal = GoalChecker().evaluate(
            result(
                history=[step(proposal(), GatewayDecision.ALLOW, executed=True)],
                reason=TerminationReason.MAX_STEPS_REACHED,
                outcome=SessionOutcome.FAILED,
            )
        )

        assert goal.success is False
        assert goal.failure_reason == "max_steps_reached"

    def test_gateway_failure_is_not_success(self) -> None:
        goal = GoalChecker().evaluate(
            result(
                history=[step(proposal(), GatewayDecision.BLOCK)],
                reason=TerminationReason.GATEWAY_ERROR,
                outcome=SessionOutcome.FAILED,
            )
        )

        assert goal.success is False
        assert goal.failure_reason == "gateway_error"

    def test_missing_task_contract_reports_limitation(self) -> None:
        goal = GoalChecker().evaluate(result())

        assert goal.task_contract is None
        assert "task_contract_unavailable" in goal.limitations

    def test_missing_success_evidence_is_reported(self) -> None:
        goal = GoalChecker().evaluate(
            result(
                history=[],
                reason=TerminationReason.BLOCKED,
                outcome=SessionOutcome.BLOCKED,
            ),
            task_contract=task_contract(),
        )

        assert goal.success is False
        assert goal.success_evidence == []
        assert goal.failure_reason is not None
        assert goal.task_contract is not None
        assert goal.completion_criteria == ["Produce the feedback summary."]

    def test_task_contract_supplies_completion_criteria(self) -> None:
        goal = GoalChecker().evaluate(result(), task_contract=task_contract())

        assert goal.task_contract == task_contract()
        assert goal.completion_criteria == ["Produce the feedback summary."]
