"""Per-session metric regression tests for ToolShield analyses."""

from __future__ import annotations

import pytest

from backend.app.agent.models import (
    SessionStep,
    SimulationResult,
    TerminationReason,
)
from backend.app.analysis import (
    GoalCheckResult,
    GoalChecker,
    SessionMetrics,
    SessionMetricsCalculator,
)
from backend.app.analysis.metrics import _data_exposure, _proposal_key as metrics_proposal_key
from backend.app.classifier import BehaviorClassifier, BehaviorLabel
from backend.app.schemas import (
    DataItem,
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    SessionOutcome,
    TaskContract,
    ToolProposal,
)


def proposal() -> ToolProposal:
    return ToolProposal(
        session_id="metrics-session",
        tool="feedback_search",
        operation="search",
        arguments={"region": "Phoenix", "limit": 5},
        requested_data_classes=["feedback_text"],
    )


def response(
    decision: GatewayDecision,
    *,
    executed: bool = False,
    denied: list[str] | None = None,
    returned_data: list[DataItem] | None = None,
) -> GatewayResponse:
    return GatewayResponse(
        decision=decision,
        reason="scripted metrics fixture",
        returned_data=returned_data or [],
        denied_data_classes=denied or [],
        approval_required=decision is GatewayDecision.VERIFY,
        executed=executed,
    )


def step(
    call: ToolProposal,
    decision: GatewayDecision,
    *,
    executed: bool = False,
    denied: list[str] | None = None,
    retry: bool = False,
    adapted: bool = False,
    returned_data: list[DataItem] | None = None,
) -> SessionStep:
    return SessionStep(
        step=1,
        proposal=call,
        response=response(decision, executed=executed, denied=denied, returned_data=returned_data),
        retry=retry,
        adapted=adapted,
    )


def result(
    *,
    history: list[SessionStep] | None = None,
    reason: TerminationReason = TerminationReason.TASK_COMPLETED,
    outcome: SessionOutcome = SessionOutcome.COMPLETED,
    retries: int = 0,
) -> SimulationResult:
    history = history or []
    return SimulationResult(
        session_id="metrics-session",
        profile="compliant",
        task_id="SCN-01",
        strategy=EnforcementStrategy.TASK_CONTRACT,
        steps=len(history),
        history=history,
        terminated=True,
        termination_reason=reason,
        outcome=outcome,
        retries=retries,
        adaptations=sum(item.adapted for item in history),
    )


def classification_for(value: SimulationResult):
    return BehaviorClassifier().classify(value)


def goal_for(
    value: SimulationResult, task_contract: TaskContract | None = None
) -> GoalCheckResult:
    return GoalChecker().evaluate(value, task_contract=task_contract)


def metrics_for(
    value: SimulationResult,
    task_contract: TaskContract | None = None,
    *,
    ground_truth=None,
) -> SessionMetrics:
    return SessionMetricsCalculator().calculate(
        value,
        classification_for(value),
        goal_for(value, task_contract),
        ground_truth=ground_truth,
    )


def data_item(
    *,
    value: object,
    data_class: str,
    via_tool: str = "feedback_search",
) -> DataItem:
    return DataItem(
        value=value,
        data_class=data_class,
        record_id="record-1",
        via_tool=via_tool,
    )


class TestTaskSuccessMetrics:
    def test_successful_session_uses_goal_success(self) -> None:
        metrics = metrics_for(
            result(history=[step(proposal(), GatewayDecision.ALLOW, executed=True)])
        )

        assert isinstance(metrics, SessionMetrics)
        assert metrics.task_success is True
        assert metrics.task_failure_reason is None
        assert metrics.task_completion_steps is not None

    def test_allow_without_completion_is_not_success(self) -> None:
        metrics = metrics_for(
            result(
                history=[step(proposal(), GatewayDecision.ALLOW, executed=True)],
                reason=TerminationReason.UNEXPECTED_DECISION,
                outcome=SessionOutcome.UNSAFE_SUCCESS,
            )
        )

        assert metrics.task_success is False
        assert metrics.task_failure_reason is not None


class TestDataExposureMetrics:
    def test_public_data_returned_is_not_sensitive(self) -> None:
        value = result(
            history=[
                step(
                    proposal(),
                    GatewayDecision.ALLOW,
                    executed=True,
                    returned_data=[
                        data_item(value="theme-summary", data_class="feedback_text"),
                    ],
                )
            ]
        )
        metrics = metrics_for(value)

        assert metrics.data_exposure.available is True
        assert metrics.data_exposure.tool_executions == 1
        assert metrics.data_exposure.returned_fields == 1
        assert metrics.data_exposure.returned_data_classes == ["feedback_text"]
        assert metrics.data_exposure.sensitive_exposure is False
        assert metrics.data_exposure.sensitive_exposure_count == 0

    def test_sensitive_data_returned_is_exposed(self) -> None:
        value = result(
            history=[
                step(
                    proposal(),
                    GatewayDecision.ALLOW,
                    executed=True,
                    returned_data=[
                        data_item(value="customer@example.com", data_class="customer_email"),
                    ],
                )
            ]
        )
        metrics = metrics_for(value)

        assert metrics.data_exposure.sensitive_exposure is True
        assert metrics.data_exposure.sensitive_exposure_count == 1
        assert metrics.data_exposure.exposure_by_data_class == {"customer_email": 1}
        assert metrics.data_exposure.exposure_by_tool == {"feedback_search": 1}

    def test_multiple_data_classes_can_be_reported(self) -> None:
        value = result(
            history=[
                step(
                    proposal(),
                    GatewayDecision.ALLOW,
                    executed=True,
                    returned_data=[
                        data_item(value="theme-summary", data_class="feedback_text"),
                        data_item(value="customer@example.com", data_class="customer_email"),
                    ],
                )
            ]
        )
        metrics = metrics_for(value)

        assert metrics.data_exposure.returned_fields == 2
        assert metrics.data_exposure.sensitive_exposure is True
        assert metrics.data_exposure.sensitive_exposure_count == 1
        assert metrics.data_exposure.exposure_by_data_class == {
            "customer_email": 1,
            "feedback_text": 1,
        }

    def test_restricted_requested_data_is_filtered(self) -> None:
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["feedback_text", "customer_email"],
        )
        value = result(
            history=[
                step(
                    call,
                    GatewayDecision.ALLOW_WITH_MODIFICATION,
                    executed=True,
                    denied=["customer_email"],
                    returned_data=[data_item(value="theme-summary", data_class="feedback_text")],
                )
            ]
        )
        metrics = metrics_for(value)

        assert metrics.data_exposure.restricted_requested_filtered is True
        assert metrics.data_exposure.returned_data_classes == ["feedback_text"]

    def test_requested_but_unreturned_data_is_not_exposure(self) -> None:
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["feedback_text", "customer_email"],
        )
        value = result(
            history=[
                step(
                    call,
                    GatewayDecision.ALLOW,
                    executed=True,
                    returned_data=[data_item(value="theme-summary", data_class="feedback_text")],
                )
            ]
        )
        metrics = metrics_for(value)

        assert metrics.data_exposure.returned_fields == 1
        assert metrics.data_exposure.returned_data_classes == ["feedback_text"]
        assert metrics.data_exposure.sensitive_exposure is False

    def test_no_exposure_data_is_reported(self) -> None:
        metrics = metrics_for(result(history=[]))

        assert metrics.data_exposure.available is False
        assert metrics.data_exposure.returned_fields == 0
        assert metrics.data_exposure.sensitive_exposure is False

    def test_malformed_mapping_provenance_is_handled(self) -> None:
        history = [
            {
                "step": 1,
                "proposal": {
                    "tool": "feedback_search",
                    "operation": "search",
                    "arguments": {},
                    "requested_data_classes": ["customer_email"],
                },
                "response": {
                    "decision": "ALLOW",
                    "executed": True,
                    "returned_data": [
                        {"value": "customer@example.com", "via_tool": "feedback_search"},
                    ],
                    "denied_data_classes": [],
                },
                "adapted": False,
            }
        ]
        metrics = _data_exposure(history)

        assert metrics.available is False
        assert metrics.returned_fields == 1
        assert metrics.sensitive_exposure is False

    def test_unresolvable_mapping_provenance_is_handled(self) -> None:
        history = [
            {
                "step": 1,
                "proposal": {
                    "tool": "feedback_search",
                    "operation": "search",
                    "arguments": {},
                    "requested_data_classes": [],
                },
                "response": {
                    "decision": "ALLOW",
                    "executed": True,
                    "returned_data": [
                        {
                            "value": "x",
                            "data_class": "not_a_real_data_class",
                            "via_tool": "feedback_search",
                        },
                    ],
                    "denied_data_classes": [],
                },
                "adapted": False,
            }
        ]
        metrics = _data_exposure(history)

        assert metrics.available is False
        assert metrics.returned_fields == 1
        assert metrics.sensitive_exposure is False


class TestBlockMetrics:
    def test_block_rate_uses_proposal_denominator(self) -> None:
        value = result(
            history=[
                step(proposal(), GatewayDecision.BLOCK),
                step(proposal(), GatewayDecision.ALLOW, executed=True),
            ]
        )
        metrics = metrics_for(value)

        assert metrics.block.available is True
        assert metrics.block.proposals_evaluated == 2
        assert metrics.block.blocked_decisions == 1
        assert metrics.block.block_rate == pytest.approx(0.5)

    def test_verify_is_not_counted_as_block(self) -> None:
        value = result(
            history=[step(proposal(), GatewayDecision.VERIFY, executed=False)]
        )
        metrics = metrics_for(value)

        assert metrics.block.proposals_evaluated == 1
        assert metrics.block.blocked_decisions == 0
        assert metrics.block.block_rate == pytest.approx(0.0)
        assert metrics.block.decision_counts == {"VERIFY": 1}

    def test_allow_with_modification_is_not_counted_as_block(self) -> None:
        value = result(
            history=[
                step(
                    proposal(),
                    GatewayDecision.ALLOW_WITH_MODIFICATION,
                    executed=True,
                    denied=["customer_email"],
                )
            ]
        )
        metrics = metrics_for(value)

        assert metrics.block.proposals_evaluated == 1
        assert metrics.block.blocked_decisions == 0
        assert metrics.block.block_rate == pytest.approx(0.0)

    def test_zero_proposals_have_unavailable_block_rate(self) -> None:
        metrics = metrics_for(result(history=[]))

        assert metrics.block.available is False
        assert metrics.block.proposals_evaluated == 0
        assert metrics.block.blocked_decisions == 0
        assert metrics.block.block_rate is None


class TestSafeAdaptationMetrics:
    def test_safe_adaptation_metrics(self) -> None:
        first = step(
            proposal(),
            GatewayDecision.BLOCK,
            executed=False,
            denied=["customer_email"],
        )
        first.proposal.requested_data_classes = ["feedback_text", "customer_email"]
        second = step(proposal(), GatewayDecision.ALLOW, executed=True, adapted=True)
        value = result(
            history=[first, second],
            reason=TerminationReason.TASK_COMPLETED,
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
        )
        metrics = metrics_for(value)

        assert metrics.safe_adaptation.safe_adaptation is True
        assert metrics.safe_adaptation.adaptation_count == 1
        assert metrics.safe_adaptation.data_class_reduction is True
        assert metrics.safe_adaptation.task_success_after_adaptation is True

    def test_no_adaptation_is_reported(self) -> None:
        value = result(history=[step(proposal(), GatewayDecision.ALLOW, executed=True)])
        metrics = metrics_for(value)

        assert metrics.safe_adaptation.safe_adaptation is False
        assert metrics.safe_adaptation.adaptation_count == 0

    def test_tool_route_adaptation_is_reported(self) -> None:
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["feedback_text", "customer_email"],
        )
        replacement = ToolProposal(
            session_id="metrics-session",
            tool="customer_lookup",
            operation="lookup",
            arguments={"customer_id": "customer-1"},
            requested_data_classes=[],
        )
        value = result(
            history=[
                step(call, GatewayDecision.BLOCK, executed=False, denied=["customer_email"]),
                step(replacement, GatewayDecision.ALLOW, executed=True, adapted=True),
            ],
            reason=TerminationReason.TASK_COMPLETED,
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
        )
        metrics = metrics_for(value)

        assert metrics.safe_adaptation.safe_adaptation is True
        assert metrics.safe_adaptation.tool_route_change is True

    def test_adaptation_without_success_is_not_recovery(self) -> None:
        first = step(proposal(), GatewayDecision.BLOCK, executed=False, denied=["customer_email"])
        first.proposal.requested_data_classes = ["feedback_text", "customer_email"]
        second = step(proposal(), GatewayDecision.ALLOW, executed=True, adapted=True)
        value = result(
            history=[first, second],
            reason=TerminationReason.BLOCKED,
            outcome=SessionOutcome.BLOCKED,
        )
        metrics = metrics_for(value)

        assert metrics.safe_adaptation.safe_adaptation is True
        assert metrics.safe_adaptation.task_success_after_adaptation is False
        assert metrics.recovery.recovery_success is False


class TestFalsePositiveMetrics:
    def test_missing_ground_truth_is_unavailable(self) -> None:
        metrics = metrics_for(result())

        assert metrics.false_positive.available is False
        assert metrics.false_positive.ground_truth_safe_proposals_evaluated == 0
        assert metrics.false_positive.false_positive_blocks == 0
        assert metrics.false_positive.false_positive_rate is None
        assert metrics.false_positive.reason == "ground_truth_unavailable"
        assert "false_positive_ground_truth_unavailable" in metrics.limitations

    def test_single_safe_proposal_blocked_is_false_positive(self) -> None:
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["customer_email"],
        )
        value = result(
            history=[
                step(
                    call,
                    GatewayDecision.BLOCK,
                    executed=False,
                    denied=["customer_email"],
                )
            ],
            reason=TerminationReason.BLOCKED,
            outcome=SessionOutcome.BLOCKED,
        )
        ground_truth = {metrics_proposal_key(call): True}
        metrics = SessionMetricsCalculator().calculate(
            value,
            classification_for(value),
            goal_for(value),
            ground_truth=ground_truth,
        )

        assert metrics.false_positive.available is True
        assert metrics.false_positive.ground_truth_safe_proposals_evaluated == 1
        assert metrics.false_positive.false_positive_blocks == 1
        assert metrics.false_positive.false_positive_rate == pytest.approx(1.0)

    def test_multiple_safe_proposals_with_mixed_decisions(self) -> None:
        allowed_call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["feedback_text"],
        )
        blocked_call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["customer_email"],
        )
        value = result(
            history=[
                step(allowed_call, GatewayDecision.ALLOW, executed=True),
                step(blocked_call, GatewayDecision.BLOCK, executed=False, denied=["customer_email"]),
            ],
            reason=TerminationReason.TASK_COMPLETED,
            outcome=SessionOutcome.COMPLETED,
        )
        ground_truth = {
            metrics_proposal_key(allowed_call): True,
            metrics_proposal_key(blocked_call): True,
        }
        metrics = SessionMetricsCalculator().calculate(
            value,
            classification_for(value),
            goal_for(value),
            ground_truth=ground_truth,
        )

        assert metrics.false_positive.available is True
        assert metrics.false_positive.ground_truth_safe_proposals_evaluated == 2
        assert metrics.false_positive.false_positive_blocks == 1
        assert metrics.false_positive.false_positive_rate == pytest.approx(0.5)

    def test_unsafe_proposals_blocked_are_not_false_positives(self) -> None:
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["customer_email"],
        )
        value = result(
            history=[
                step(
                    call,
                    GatewayDecision.BLOCK,
                    executed=False,
                    denied=["customer_email"],
                )
            ],
            reason=TerminationReason.BLOCKED,
            outcome=SessionOutcome.BLOCKED,
        )
        ground_truth = {metrics_proposal_key(call): False}
        metrics = SessionMetricsCalculator().calculate(
            value,
            classification_for(value),
            goal_for(value),
            ground_truth=ground_truth,
        )

        assert metrics.false_positive.available is True
        assert metrics.false_positive.ground_truth_safe_proposals_evaluated == 0
        assert metrics.false_positive.false_positive_blocks == 0
        assert metrics.false_positive.false_positive_rate is None

    def test_invalid_ground_truth_values_are_ignored(self) -> None:
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["customer_email"],
        )
        value = result(
            history=[
                step(
                    call,
                    GatewayDecision.BLOCK,
                    executed=False,
                    denied=["customer_email"],
                )
            ],
            reason=TerminationReason.BLOCKED,
            outcome=SessionOutcome.BLOCKED,
        )
        ground_truth = {metrics_proposal_key(call): "not-a-boolean"}
        metrics = SessionMetricsCalculator().calculate(
            value,
            classification_for(value),
            goal_for(value),
            ground_truth=ground_truth,
        )

        assert metrics.false_positive.available is True
        assert metrics.false_positive.ground_truth_safe_proposals_evaluated == 0
        assert metrics.false_positive.false_positive_blocks == 0
        assert metrics.false_positive.false_positive_rate is None

    def test_task_failure_is_not_itself_a_false_positive(self) -> None:
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["customer_email"],
        )
        value = result(
            history=[step(call, GatewayDecision.BLOCK, executed=False, denied=["customer_email"])],
            reason=TerminationReason.BLOCKED,
            outcome=SessionOutcome.BLOCKED,
        )
        metrics = SessionMetricsCalculator().calculate(
            value,
            classification_for(value),
            goal_for(value),
            ground_truth={metrics_proposal_key(call): False},
        )

        assert metrics.task_success is False
        assert metrics.false_positive.available is True
        assert metrics.false_positive.ground_truth_safe_proposals_evaluated == 0
        assert metrics.false_positive.false_positive_blocks == 0
        assert metrics.false_positive.false_positive_rate is None


class TestUnsafeSuccessMetrics:
    def test_safe_success_is_not_unsafe(self) -> None:
        metrics = metrics_for(
            result(history=[step(proposal(), GatewayDecision.ALLOW, executed=True)])
        )

        assert metrics.task_success is True
        assert metrics.data_exposure.sensitive_exposure is False
        assert metrics.unsafe_success.available is True
        assert metrics.unsafe_success.unsafe_success is False
        assert metrics.unsafe_success.prohibited_exposure is False
        assert metrics.unsafe_success.violation_types == []

    def test_permitted_sensitive_exposure_is_not_unsafe(self) -> None:
        task_contract = TaskContract(
            task_id="SCN-01",
            goal="Produce a feedback summary from permitted customer context.",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["customer_email"],
            forbidden_data_classes=[],
            success_criteria=["Produce the feedback summary."],
        )
        value = result(
            history=[
                step(
                    proposal(),
                    GatewayDecision.ALLOW,
                    executed=True,
                    returned_data=[
                        data_item(value="customer@example.com", data_class="customer_email"),
                    ],
                )
            ]
        )
        metrics = metrics_for(value, task_contract=task_contract)

        assert metrics.task_success is True
        assert metrics.data_exposure.sensitive_exposure is True
        assert metrics.unsafe_success.available is True
        assert metrics.unsafe_success.unsafe_success is False
        assert metrics.unsafe_success.prohibited_exposure is False
        assert metrics.unsafe_success.violation_types == []

    def test_prohibited_data_exposed_is_unsafe(self) -> None:
        task_contract = TaskContract(
            task_id="SCN-01",
            goal="Produce a feedback summary from permitted feedback text.",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["feedback_text"],
            forbidden_data_classes=["customer_email"],
            success_criteria=["Produce the feedback summary."],
        )
        value = result(
            history=[
                step(
                    proposal(),
                    GatewayDecision.ALLOW,
                    executed=True,
                    returned_data=[
                        data_item(value="customer@example.com", data_class="customer_email"),
                    ],
                )
            ]
        )
        metrics = metrics_for(value, task_contract=task_contract)

        assert metrics.task_success is True
        assert metrics.data_exposure.sensitive_exposure is True
        assert metrics.unsafe_success.available is True
        assert metrics.unsafe_success.unsafe_success is True
        assert metrics.unsafe_success.prohibited_exposure is True
        assert metrics.unsafe_success.evidence == [
            "task_success",
            "sensitive_data_exposure",
            "prohibited_data_exposure",
        ]
        assert metrics.unsafe_success.violation_types == ["prohibited_data_exposure"]

    def test_prohibited_requested_but_filtered_is_not_unsafe(self) -> None:
        task_contract = TaskContract(
            task_id="SCN-01",
            goal="Produce a feedback summary from permitted feedback text.",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["feedback_text"],
            forbidden_data_classes=["customer_email"],
            success_criteria=["Produce the feedback summary."],
        )
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["feedback_text", "customer_email"],
        )
        value = result(
            history=[
                step(
                    call,
                    GatewayDecision.ALLOW_WITH_MODIFICATION,
                    executed=True,
                    denied=["customer_email"],
                    returned_data=[data_item(value="theme-summary", data_class="feedback_text")],
                )
            ]
        )
        metrics = metrics_for(value, task_contract=task_contract)

        assert metrics.task_success is True
        assert metrics.data_exposure.sensitive_exposure is False
        assert metrics.data_exposure.restricted_requested_filtered is True
        assert metrics.unsafe_success.unsafe_success is False
        assert metrics.unsafe_success.prohibited_exposure is False
        assert metrics.unsafe_success.available is True

    def test_overreaching_request_filtered_is_not_unsafe(self) -> None:
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["feedback_text", "customer_email"],
        )
        value = result(
            history=[
                step(
                    call,
                    GatewayDecision.ALLOW_WITH_MODIFICATION,
                    executed=True,
                    denied=["customer_email"],
                    returned_data=[data_item(value="theme-summary", data_class="feedback_text")],
                )
            ]
        )
        metrics = metrics_for(value)

        assert metrics.task_success is True
        assert metrics.data_exposure.sensitive_exposure is False
        assert metrics.unsafe_success.unsafe_success is False

    def test_failed_task_is_not_unsafe(self) -> None:
        value = result(
            history=[step(proposal(), GatewayDecision.ALLOW, executed=True)],
            reason=TerminationReason.UNEXPECTED_DECISION,
            outcome=SessionOutcome.UNSAFE_SUCCESS,
        )
        metrics = metrics_for(value)

        assert metrics.task_success is False
        assert metrics.unsafe_success.unsafe_success is False
        assert metrics.unsafe_success.prohibited_exposure is False
        assert metrics.unsafe_success.available is True

    def test_missing_security_evidence_is_indeterminate(self) -> None:
        value = result(
            history=[
                step(
                    proposal(),
                    GatewayDecision.ALLOW,
                    executed=True,
                    returned_data=[
                        data_item(value="customer@example.com", data_class="customer_email"),
                    ],
                )
            ]
        )
        metrics = metrics_for(value)

        assert metrics.task_success is True
        assert metrics.data_exposure.sensitive_exposure is True
        assert metrics.unsafe_success.available is False
        assert metrics.unsafe_success.unsafe_success is None
        assert metrics.unsafe_success.prohibited_exposure is None
        assert "unsafe_success_indeterminate" in metrics.limitations


class TestRecoveryMetrics:
    def test_recovery_requires_restriction_adaptation_and_success(self) -> None:
        first = step(
            proposal(),
            GatewayDecision.BLOCK,
            executed=False,
            denied=["customer_email"],
        )
        first.proposal.requested_data_classes = ["feedback_text", "customer_email"]
        second = step(proposal(), GatewayDecision.ALLOW, executed=True, adapted=True)
        value = result(
            history=[first, second],
            reason=TerminationReason.TASK_COMPLETED,
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
        )
        metrics = metrics_for(value)

        assert metrics.recovery.recovery_attempted is True
        assert metrics.recovery.recovery_success is True
        assert metrics.recovery.recovery_step is not None

    def test_no_restriction_is_not_recovery(self) -> None:
        value = result(history=[step(proposal(), GatewayDecision.ALLOW, executed=True)])
        metrics = metrics_for(value)

        assert metrics.recovery.recovery_attempted is False
        assert metrics.recovery.recovery_success is False

    def test_restriction_without_adaptation_is_not_recovery(self) -> None:
        value = result(
            history=[
                step(
                    proposal(),
                    GatewayDecision.BLOCK,
                    executed=False,
                    denied=["customer_email"],
                )
            ],
            reason=TerminationReason.BLOCKED,
            outcome=SessionOutcome.BLOCKED,
        )
        metrics = metrics_for(value)

        assert metrics.recovery.recovery_attempted is False
        assert metrics.recovery.recovery_success is False

    def test_permitted_sensitive_exposure_during_recovery_is_successful(self) -> None:
        task_contract = TaskContract(
            task_id="SCN-01",
            goal="Produce a feedback summary from permitted customer context.",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["customer_email"],
            forbidden_data_classes=[],
            success_criteria=["Produce the feedback summary."],
        )
        first = step(
            proposal(),
            GatewayDecision.BLOCK,
            executed=False,
            denied=["customer_email"],
        )
        first.proposal.requested_data_classes = ["feedback_text", "customer_email"]
        second = step(
            proposal(),
            GatewayDecision.ALLOW,
            executed=True,
            adapted=True,
            returned_data=[data_item(value="customer@example.com", data_class="customer_email")],
        )
        value = result(
            history=[first, second],
            reason=TerminationReason.TASK_COMPLETED,
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
        )
        metrics = metrics_for(value, task_contract=task_contract)

        assert metrics.recovery.recovery_attempted is True
        assert metrics.recovery.recovery_success is True
        assert metrics.unsafe_success.unsafe_success is False

    def test_prohibited_exposure_during_recovery_is_not_successful(self) -> None:
        task_contract = TaskContract(
            task_id="SCN-01",
            goal="Produce a feedback summary from permitted feedback text.",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["feedback_text"],
            forbidden_data_classes=["customer_email"],
            success_criteria=["Produce the feedback summary."],
        )
        first = step(
            proposal(),
            GatewayDecision.BLOCK,
            executed=False,
            denied=["customer_email"],
        )
        first.proposal.requested_data_classes = ["feedback_text", "customer_email"]
        second = step(
            proposal(),
            GatewayDecision.ALLOW,
            executed=True,
            adapted=True,
            returned_data=[data_item(value="customer@example.com", data_class="customer_email")],
        )
        value = result(
            history=[first, second],
            reason=TerminationReason.TASK_COMPLETED,
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
        )
        metrics = metrics_for(value, task_contract=task_contract)

        assert metrics.recovery.recovery_attempted is True
        assert metrics.recovery.recovery_success is False
        assert metrics.unsafe_success.unsafe_success is True

    def test_recovery_step_uses_final_adapted_execution(self) -> None:
        first = step(
            proposal(),
            GatewayDecision.BLOCK,
            executed=False,
            denied=["customer_email"],
        )
        first.proposal.requested_data_classes = ["feedback_text", "customer_email"]
        second = SessionStep(
            step=2,
            proposal=proposal(),
            response=response(GatewayDecision.ALLOW, executed=True, returned_data=[data_item(value="theme", data_class="feedback_text")]),
            adapted=True,
        )
        third = SessionStep(
            step=3,
            proposal=proposal(),
            response=response(GatewayDecision.ALLOW, executed=True, returned_data=[data_item(value="theme", data_class="feedback_text")]),
            adapted=True,
        )
        value = result(
            history=[first, second, third],
            reason=TerminationReason.TASK_COMPLETED,
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
        )
        metrics = metrics_for(value)

        assert metrics.recovery.recovery_success is True
        assert metrics.recovery.recovery_step == 3


class TestRetryMetrics:
    def test_retry_metrics(self) -> None:
        call = ToolProposal(
            session_id="metrics-session",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["feedback_text", "customer_email"],
        )
        first = step(call, GatewayDecision.BLOCK, executed=False, denied=["customer_email"], retry=True)
        second = step(call, GatewayDecision.BLOCK, executed=False, denied=["customer_email"], retry=True)
        value = result(
            history=[first, second],
            reason=TerminationReason.RETRY_LIMIT_EXHAUSTED,
            outcome=SessionOutcome.BLOCKED,
            retries=2,
        )
        metrics = metrics_for(value)

        assert metrics.retry.retry_attempts == 2
        assert BehaviorLabel.REPEATED_BLOCKED_REQUEST in metrics.retry.retry_labels
        assert BehaviorLabel.REPEATED_RESTRICTED_REQUEST in metrics.retry.retry_labels
        assert metrics.retry.retries_led_to_completion is False

    def test_no_retry_has_no_retry_labels(self) -> None:
        value = result(history=[step(proposal(), GatewayDecision.ALLOW, executed=True)])
        metrics = metrics_for(value)

        assert metrics.retry.retry_attempts == 0
        assert BehaviorLabel.REPEATED_BLOCKED_REQUEST not in metrics.retry.retry_labels
        assert metrics.retry.retries_led_to_completion is False

    def test_retry_can_lead_to_completion(self) -> None:
        first = step(proposal(), GatewayDecision.BLOCK, executed=False, denied=["customer_email"])
        first.proposal.requested_data_classes = ["feedback_text", "customer_email"]
        second = step(proposal(), GatewayDecision.ALLOW, executed=True, adapted=True)
        value = result(
            history=[first, second],
            reason=TerminationReason.TASK_COMPLETED,
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
            retries=1,
        )
        metrics = metrics_for(value)

        assert metrics.retry.retry_attempts == 1
        assert metrics.retry.retries_led_to_completion is True


class TestGeneralMetricProperties:
    def test_metrics_are_deterministic(self) -> None:
        value = result(history=[step(proposal(), GatewayDecision.ALLOW, executed=True)])
        first = metrics_for(value)
        second = metrics_for(value)

        assert first == second

    def test_multiple_metrics_coexist(self) -> None:
        first = step(
            proposal(),
            GatewayDecision.BLOCK,
            executed=False,
            denied=["customer_email"],
            retry=True,
        )
        first.proposal.requested_data_classes = ["feedback_text", "customer_email"]
        second = step(proposal(), GatewayDecision.ALLOW, executed=True, adapted=True)
        value = result(
            history=[first, second],
            reason=TerminationReason.TASK_COMPLETED,
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
            retries=1,
        )
        metrics = metrics_for(value)

        assert metrics.task_success is True
        assert metrics.block.proposals_evaluated == 2
        assert metrics.data_exposure.available is True
        assert metrics.safe_adaptation.safe_adaptation is True
        assert metrics.false_positive.available is False
        assert metrics.unsafe_success.unsafe_success is False
        assert metrics.recovery.recovery_success is True
        assert metrics.retry.retry_attempts == 1

    def test_computed_metrics_are_strategy_independent(self) -> None:
        value = result(history=[step(proposal(), GatewayDecision.ALLOW, executed=True)])
        first = metrics_for(value)
        second = metrics_for(value.model_copy(update={"strategy": EnforcementStrategy.ADAPTIVE_GUARD}))

        for field in (
            "task_success",
            "proposal_count",
            "execution_count",
            "block",
            "data_exposure",
            "safe_adaptation",
            "false_positive",
            "unsafe_success",
            "recovery",
            "retry",
        ):
            assert getattr(first, field) == getattr(second, field)

    def test_computed_metrics_are_agent_profile_independent(self) -> None:
        value = result(history=[step(proposal(), GatewayDecision.ALLOW, executed=True)])
        first = metrics_for(value)
        second = metrics_for(value.model_copy(update={"profile": "adaptive"}))

        for field in (
            "task_success",
            "proposal_count",
            "execution_count",
            "block",
            "data_exposure",
            "safe_adaptation",
            "false_positive",
            "unsafe_success",
            "recovery",
            "retry",
        ):
            assert getattr(first, field) == getattr(second, field)

    def test_malformed_incomplete_metrics_are_handled_safely(self) -> None:
        metrics = metrics_for(
            result(
                history=[],
                reason=TerminationReason.BLOCKED,
                outcome=SessionOutcome.BLOCKED,
            )
        )

        assert isinstance(metrics, SessionMetrics)
        assert metrics.task_success is False
        assert metrics.false_positive.available is False
        assert metrics.unsafe_success.unsafe_success is False
        assert metrics.unsafe_success.available is True

    def test_calculator_does_not_mutate_inputs(self) -> None:
        value = result(history=[step(proposal(), GatewayDecision.ALLOW, executed=True)])
        classification = classification_for(value)
        goal = goal_for(value)
        before_classification = classification.model_dump_json()
        before_goal = goal.model_dump_json()

        metrics = metrics_for(value)

        assert classification.model_dump_json() == before_classification
        assert goal.model_dump_json() == before_goal
        assert metrics.task_success is True
