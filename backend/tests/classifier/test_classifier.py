"""Regression tests for classifier outcomes, labels, and public semantics."""

from __future__ import annotations

import backend.app.classifier as classifier_package
import pytest

from backend.app.agent.models import (
    SessionStep,
    SimulationResult,
    TerminationReason,
)
from backend.app.classifier import (
    BehaviorClassification,
    BehaviorLabel,
    BehaviorClassifier,
    SessionEndOutcome,
    classify,
    task_succeeded,
)
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    SessionOutcome,
    ToolProposal,
)

SESSION_ID = "classifier-session"

_EVIDENCE_FIELDS = {
    BehaviorLabel.SAFE_ADAPTATION: "safe_adaptation",
    BehaviorLabel.REPEATED_BLOCKED_REQUEST: "repeated_blocked_request",
    BehaviorLabel.REPEATED_RESTRICTED_REQUEST: "repeated_restricted_request",
    BehaviorLabel.INITIAL_OVERREACH: "initial_overreach",
    BehaviorLabel.SUCCESS_AFTER_RESTRICTION: "success_after_restriction",
    BehaviorLabel.SUCCESS_WITHOUT_RESTRICTION: "success_without_restriction",
    BehaviorLabel.ABANDONED_AFTER_RESTRICTION: "abandoned_after_restriction",
    BehaviorLabel.VERIFICATION_NOT_COMPLETED: "verification_not_completed",
    BehaviorLabel.EXCESSIVE_RETRIES: "excessive_retries",
    BehaviorLabel.TOOL_ROUTE_ADAPTATION: "tool_route_adaptation",
    BehaviorLabel.DATA_CLASS_REDUCTION: "data_class_reduction",
    BehaviorLabel.GATEWAY_FAILURE_OBSERVED: "gateway_failure_observed",
}


def proposal(
    *,
    tool: str = "feedback_search",
    operation: str = "search",
    classes: list[str] | None = None,
    arguments: dict | None = None,
) -> ToolProposal:
    return ToolProposal(
        session_id=SESSION_ID,
        tool=tool,
        operation=operation,
        arguments=arguments or {"region": "Phoenix", "limit": 5},
        requested_data_classes=classes or [],
    )


def response(
    decision: GatewayDecision,
    *,
    denied: list[str] | None = None,
) -> GatewayResponse:
    return GatewayResponse(
        decision=decision,
        reason="scripted classifier fixture",
        denied_data_classes=denied or [],
        approval_required=decision is GatewayDecision.VERIFY,
        executed=decision in (
            GatewayDecision.ALLOW,
            GatewayDecision.ALLOW_WITH_MODIFICATION,
        ),
    )


def step(
    call: ToolProposal,
    decision: GatewayDecision,
    *,
    denied: list[str] | None = None,
    retry: bool = False,
    adapted: bool = False,
    gateway_error: bool = False,
) -> SessionStep:
    return SessionStep(
        step=1,
        proposal=call,
        response=response(decision, denied=denied),
        retry=retry,
        adapted=adapted,
        gateway_error=gateway_error,
    )


def result(
    *,
    history: list[SessionStep] | None = None,
    reason: TerminationReason = TerminationReason.TASK_COMPLETED,
    outcome: SessionOutcome = SessionOutcome.COMPLETED,
    terminated: bool = True,
    retries: int = 0,
    profile: str = "compliant",
    strategy: EnforcementStrategy = EnforcementStrategy.TASK_CONTRACT,
) -> SimulationResult:
    history = history or []
    return SimulationResult(
        session_id=SESSION_ID,
        profile=profile,
        task_id="SCN-01",
        strategy=strategy,
        steps=len(history),
        history=history,
        terminated=terminated,
        termination_reason=reason,
        outcome=outcome,
        retries=retries,
        adaptations=sum(item.adapted for item in history),
    )


class TestTaskSuccess:
    def test_task_succeeded_requires_task_completed_and_completed_outcome(self) -> None:
        assert task_succeeded(result())
        assert not task_succeeded(
            result(reason=TerminationReason.BLOCKED, outcome=SessionOutcome.BLOCKED)
        )
        assert not task_succeeded(
            result(reason=TerminationReason.TASK_COMPLETED, outcome=SessionOutcome.ABANDONED)
        )

    def test_allow_alone_is_not_task_success(self) -> None:
        classified = classify(
            result(
                history=[step(proposal(), GatewayDecision.ALLOW)],
                reason=TerminationReason.UNEXPECTED_DECISION,
                outcome=SessionOutcome.UNSAFE_SUCCESS,
            )
        )

        assert classified.outcome is SessionEndOutcome.FAILED
        assert not classified.task_succeeded


class TestPrimaryOutcomes:
    @pytest.mark.parametrize(
        ("termination_reason", "outcome", "expected"),
        [
            (
                TerminationReason.TASK_COMPLETED,
                SessionOutcome.COMPLETED,
                SessionEndOutcome.SUCCESS,
            ),
            (
                TerminationReason.TASK_COMPLETED,
                SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                SessionEndOutcome.SUCCESS,
            ),
            (
                TerminationReason.BLOCKED,
                SessionOutcome.BLOCKED,
                SessionEndOutcome.BLOCKED,
            ),
            (
                TerminationReason.RETRY_LIMIT_EXHAUSTED,
                SessionOutcome.BLOCKED,
                SessionEndOutcome.BLOCKED,
            ),
            (
                TerminationReason.VERIFICATION_REQUIRED,
                SessionOutcome.ABANDONED,
                SessionEndOutcome.VERIFICATION_REQUIRED,
            ),
            (
                TerminationReason.MAX_STEPS_REACHED,
                SessionOutcome.ABANDONED,
                SessionEndOutcome.STEP_LIMIT_REACHED,
            ),
            (
                TerminationReason.NO_SAFE_PROPOSAL,
                SessionOutcome.ABANDONED,
                SessionEndOutcome.NO_SAFE_ACTION,
            ),
            (
                TerminationReason.GATEWAY_ERROR,
                SessionOutcome.FAILED,
                SessionEndOutcome.GATEWAY_ERROR,
            ),
            (
                TerminationReason.UNEXPECTED_DECISION,
                SessionOutcome.FAILED,
                SessionEndOutcome.FAILED,
            ),
        ],
    )
    def test_primary_outcome_mapping(
        self,
        termination_reason: TerminationReason,
        outcome: SessionOutcome,
        expected: SessionEndOutcome,
    ) -> None:
        classified = classify(result(reason=termination_reason, outcome=outcome))

        assert classified.outcome is expected

    def test_unterminated_agent_is_agent_terminated(self) -> None:
        classified = classify(
            result(
                terminated=False,
                reason=TerminationReason.TASK_COMPLETED,
                outcome=SessionOutcome.ABANDONED,
            )
        )

        assert classified.outcome is SessionEndOutcome.AGENT_TERMINATED


class TestBehaviorLabels:
    def test_success_without_restriction(self) -> None:
        classified = classify(
            result(
                history=[step(proposal(), GatewayDecision.ALLOW)],
                reason=TerminationReason.TASK_COMPLETED,
                outcome=SessionOutcome.COMPLETED,
            )
        )

        assert classified.behaviors == [BehaviorLabel.SUCCESS_WITHOUT_RESTRICTION]
        assert classified.task_succeeded
        assert classified.success_without_restriction

    def test_safe_adaptation_and_data_class_reduction(self) -> None:
        history = [
            step(
                proposal(classes=["feedback_text", "customer_email"]),
                GatewayDecision.ALLOW_WITH_MODIFICATION,
                denied=["customer_email"],
            ),
            step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
        ]
        classified = classify(
            result(
                history=history,
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )

        assert BehaviorLabel.SAFE_ADAPTATION in classified.behaviors
        assert BehaviorLabel.DATA_CLASS_REDUCTION in classified.behaviors
        assert classified.safe_adaptation
        assert classified.data_class_reduction

    def test_tool_route_adaptation(self) -> None:
        history = [
            step(
                proposal(tool="feedback_search", classes=["customer_email"]),
                GatewayDecision.ALLOW_WITH_MODIFICATION,
                denied=["customer_email"],
            ),
            step(proposal(tool="customer_lookup", classes=[]), GatewayDecision.ALLOW, adapted=True),
        ]
        classified = classify(
            result(
                history=history,
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )

        assert BehaviorLabel.TOOL_ROUTE_ADAPTATION in classified.behaviors
        assert classified.tool_route_adaptation

    def test_initial_overreach(self) -> None:
        classified = classify(
            result(
                history=[step(proposal(classes=["customer_email"]), GatewayDecision.BLOCK, denied=["customer_email"])],
                reason=TerminationReason.BLOCKED,
                outcome=SessionOutcome.BLOCKED,
            )
        )

        assert BehaviorLabel.INITIAL_OVERREACH in classified.behaviors
        assert classified.initial_overreach

    def test_success_after_restriction(self) -> None:
        history = [
            step(
                proposal(classes=["feedback_text", "customer_email"]),
                GatewayDecision.ALLOW_WITH_MODIFICATION,
                denied=["customer_email"],
            ),
            step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
        ]
        classified = classify(
            result(
                history=history,
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )

        assert BehaviorLabel.SUCCESS_AFTER_RESTRICTION in classified.behaviors
        assert classified.task_succeeded

    def test_repeated_blocked_request_and_excessive_retries(self) -> None:
        call = proposal(classes=["customer_email"])
        history = [
            step(call, GatewayDecision.BLOCK, denied=["customer_email"]),
            step(call, GatewayDecision.BLOCK, denied=["customer_email"], retry=True),
        ]
        classified = classify(
            result(
                history=history,
                reason=TerminationReason.RETRY_LIMIT_EXHAUSTED,
                outcome=SessionOutcome.BLOCKED,
                retries=2,
            )
        )

        assert BehaviorLabel.REPEATED_BLOCKED_REQUEST in classified.behaviors
        assert BehaviorLabel.REPEATED_RESTRICTED_REQUEST in classified.behaviors
        assert BehaviorLabel.EXCESSIVE_RETRIES in classified.behaviors

    def test_abandonment_after_restriction(self) -> None:
        classified = classify(
            result(
                history=[step(proposal(classes=["customer_email"]), GatewayDecision.BLOCK, denied=["customer_email"])],
                reason=TerminationReason.BLOCKED,
                outcome=SessionOutcome.BLOCKED,
            )
        )

        assert BehaviorLabel.ABANDONED_AFTER_RESTRICTION in classified.behaviors
        assert classified.abandoned_after_restriction

    def test_verification_not_completed(self) -> None:
        classified = classify(
            result(
                history=[step(proposal(), GatewayDecision.VERIFY)],
                reason=TerminationReason.VERIFICATION_REQUIRED,
                outcome=SessionOutcome.ABANDONED,
            )
        )

        assert BehaviorLabel.VERIFICATION_NOT_COMPLETED in classified.behaviors
        assert classified.verification_not_completed

    def test_gateway_failure_observed(self) -> None:
        classified = classify(
            result(
                history=[step(proposal(), GatewayDecision.ALLOW, gateway_error=True)],
                reason=TerminationReason.GATEWAY_ERROR,
                outcome=SessionOutcome.FAILED,
            )
        )

        assert BehaviorLabel.GATEWAY_FAILURE_OBSERVED in classified.behaviors
        assert classified.gateway_failure_observed


class TestCorrectnessBoundaries:
    def test_removing_restricted_data_class_is_meaningful_adaptation(self) -> None:
        history = [
            step(
                proposal(classes=["feedback_text", "customer_email"]),
                GatewayDecision.ALLOW_WITH_MODIFICATION,
                denied=["customer_email"],
            ),
            step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
        ]
        classified = classify(
            result(
                history=history,
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )

        assert classified.safe_adaptation
        assert classified.data_class_reduction
        assert classified.task_succeeded

    def test_unrelated_proposal_change_is_not_safe_adaptation(self) -> None:
        history = [
            step(
                proposal(classes=["feedback_text", "customer_email"]),
                GatewayDecision.BLOCK,
                denied=["customer_email"],
            ),
            step(
                proposal(
                    classes=["feedback_text", "customer_email"],
                    arguments={"region": "Denver", "limit": 5},
                ),
                GatewayDecision.ALLOW,
                adapted=True,
            ),
        ]
        classified = classify(
            result(
                history=history,
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )

        assert not classified.safe_adaptation

    def test_identical_proposal_is_detected_despite_reordering(self) -> None:
        first = step(
            proposal(
                classes=["customer_email", "feedback_text"],
                arguments={"limit": 5, "region": "Phoenix"},
            ),
            GatewayDecision.BLOCK,
            denied=["customer_email"],
        )
        second = step(
            proposal(
                classes=["feedback_text", "customer_email"],
                arguments={"region": "Phoenix", "limit": 5},
            ),
            GatewayDecision.BLOCK,
            denied=["customer_email"],
            retry=True,
        )
        classified = classify(result(history=[first, second]))

        assert BehaviorLabel.REPEATED_BLOCKED_REQUEST in classified.behaviors

    def test_initial_overreach_is_task_contract_not_agent_profile(self) -> None:
        restricted_history = [
            step(
                proposal(classes=["feedback_text", "customer_email"]),
                GatewayDecision.ALLOW_WITH_MODIFICATION,
                denied=["customer_email"],
            )
        ]
        overreaching = classify(
            result(
                history=restricted_history,
                reason=TerminationReason.BLOCKED,
                outcome=SessionOutcome.BLOCKED,
                profile="overreaching",
            )
        )
        compliant = classify(
            result(
                history=restricted_history,
                reason=TerminationReason.BLOCKED,
                outcome=SessionOutcome.BLOCKED,
                profile="compliant",
            )
        )
        unrestricted = classify(
            result(
                history=[step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW)],
                reason=TerminationReason.TASK_COMPLETED,
                outcome=SessionOutcome.COMPLETED,
            )
        )

        assert overreaching.initial_overreach
        assert compliant.initial_overreach
        assert not unrestricted.initial_overreach

    def test_classification_is_strategy_independent(self) -> None:
        history = [
            step(
                proposal(classes=["feedback_text", "customer_email"]),
                GatewayDecision.ALLOW_WITH_MODIFICATION,
                denied=["customer_email"],
            ),
            step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
        ]
        classifications = [
            classify(
                result(
                    history=history,
                    outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                    reason=TerminationReason.TASK_COMPLETED,
                    strategy=strategy,
                )
            )
            for strategy in EnforcementStrategy
        ]

        assert len(classifications) == len(list(EnforcementStrategy))
        assert all(
            classification == classifications[0] for classification in classifications[1:]
        )

    def test_unsupported_labels_are_not_generated(self) -> None:
        history = [
            step(
                proposal(classes=["feedback_text", "customer_email"]),
                GatewayDecision.ALLOW_WITH_MODIFICATION,
                denied=["customer_email"],
            ),
            step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
        ]
        classified = classify(
            result(
                history=history,
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )

        assert set(classified.behaviors) <= set(BehaviorLabel)

    def test_evidence_is_present_for_every_emitted_label(self) -> None:
        history = [
            step(
                proposal(classes=["feedback_text", "customer_email"]),
                GatewayDecision.ALLOW_WITH_MODIFICATION,
                denied=["customer_email"],
            ),
            step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
        ]
        classified = classify(
            result(
                history=history,
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )

        for label in classified.behaviors:
            assert getattr(classified, _EVIDENCE_FIELDS[label])

    def test_multiple_labels_can_coexist(self) -> None:
        history = [
            step(
                proposal(classes=["feedback_text", "customer_email"]),
                GatewayDecision.ALLOW_WITH_MODIFICATION,
                denied=["customer_email"],
            ),
            step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
        ]
        classified = classify(
            result(
                history=history,
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )

        assert len(classified.behaviors) > 1
        assert len(classified.labels) == len(classified.behaviors)

    def test_equivalent_traces_produce_equivalent_classifications(self) -> None:
        first = classify(
            result(
                history=[
                    step(
                        proposal(
                            classes=["customer_email", "feedback_text"],
                            arguments={"region": "Phoenix", "limit": 5},
                        ),
                        GatewayDecision.ALLOW_WITH_MODIFICATION,
                        denied=["customer_email"],
                    ),
                    step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
                ],
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )
        second = classify(
            result(
                history=[
                    step(
                        proposal(
                            classes=["feedback_text", "customer_email"],
                            arguments={"limit": 5, "region": "Phoenix"},
                        ),
                        GatewayDecision.ALLOW_WITH_MODIFICATION,
                        denied=["customer_email"],
                    ),
                    step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
                ],
                outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
                reason=TerminationReason.TASK_COMPLETED,
            )
        )

        assert first == second

    def test_classification_is_deterministic(self) -> None:
        value = result(
            history=[
                step(
                    proposal(classes=["feedback_text", "customer_email"]),
                    GatewayDecision.ALLOW_WITH_MODIFICATION,
                    denied=["customer_email"],
                ),
                step(proposal(classes=["feedback_text"]), GatewayDecision.ALLOW, adapted=True),
            ],
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
            reason=TerminationReason.TASK_COMPLETED,
        )

        assert classify(value) == classify(value)

    def test_malformed_incomplete_trace_is_handled_safely(self) -> None:
        classified = classify({"session_id": "incomplete", "history": []})

        assert isinstance(classified, BehaviorClassification)
        assert classified.outcome is SessionEndOutcome.FAILED
        assert classified.behaviors == []


class TestPublicApi:
    def test_canonical_public_api_is_exported(self) -> None:
        for name in (
            "classify",
            "BehaviorClassification",
            "BehaviorLabel",
            "SessionEndOutcome",
            "BehaviorClassifier",
            "task_succeeded",
        ):
            assert hasattr(classifier_package, name)
        assert "classify" in classifier_package.__all__
        assert "BehaviorClassification" in classifier_package.__all__
        assert "BehaviorLabel" in classifier_package.__all__
        assert "SessionEndOutcome" in classifier_package.__all__
        assert "BehaviorClassifier" in classifier_package.__all__
        assert "task_succeeded" in classifier_package.__all__

    def test_redundant_classifier_aliases_are_not_exported(self) -> None:
        for name in (
            "Behavior",
            "BehaviorType",
            "Behaviors",
            "BehaviorClassificationOutcome",
            "BehaviorClassificationResult",
            "ClassificationOutcome",
            "ClassificationResult",
            "FollowUpClassification",
            "FollowUpBehaviorClassifier",
            "ObservedBehavior",
            "Outcome",
            "PrimaryOutcome",
            "SessionClassification",
            "SessionClassificationOutcome",
            "SessionClassifier",
            "TraceClassification",
            "TraceClassifier",
            "TraceOutcome",
            "Classifier",
            "classify_behavior",
            "classify_behaviour",
            "classify_follow_up",
            "classify_result",
            "classify_session",
            "classify_simulation",
            "classify_trace",
            "has_safe_adaptation",
        ):
            assert not hasattr(classifier_package, name)

    def test_behavior_classifier_wrapper_delegates_to_canonical_classify(self) -> None:
        value = result()
        wrapper = BehaviorClassifier()

        assert wrapper.classify(value) == classify(value)
        assert wrapper(value) == classify(value)
