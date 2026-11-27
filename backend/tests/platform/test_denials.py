"""Denial-set tracker tests, including a real gateway denial."""

from __future__ import annotations

import pytest

from backend.app.gateway import (
    GatewayExecutionPipeline,
    GatewayExecutionRequest,
    synthetic_security_context,
)
from backend.app.platform.denials import (
    DenialCategory,
    DenialSetsTracker,
    classify_denial,
)
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    ToolProposal,
)


def _response(decision: GatewayDecision, reason: str) -> GatewayResponse:
    return GatewayResponse(
        decision=decision,
        reason=reason,
        denied_data_classes=[],
        approval_required=decision is GatewayDecision.VERIFY,
        executed=False,
    )


def _proposal(arguments: dict | None = None) -> ToolProposal:
    return ToolProposal(
        session_id="ses-1",
        tool="customer_lookup",
        operation="lookup",
        arguments=arguments or {"customer_id": "CUST-0001"},
        requested_data_classes=[],
    )


class TestClassification:
    def test_baseline_denial(self) -> None:
        assert (
            classify_denial(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_baseline_block: tool_not_in_global_allowlist",
                )
            )
            is DenialCategory.D_BASELINE
        )

    def test_baseline_failure_is_baseline(self) -> None:
        assert (
            classify_denial(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_baseline_error: mandatory baseline evaluation failed",
                )
            )
            is DenialCategory.D_BASELINE
        )

    def test_capability_denial(self) -> None:
        assert (
            classify_denial(
                _response(
                    GatewayDecision.BLOCK,
                    "task_contract_tool_not_allowed: tool is outside task",
                )
            )
            is DenialCategory.D_CAP_POLICY
        )
        assert (
            classify_denial(
                _response(
                    GatewayDecision.BLOCK,
                    "adaptive_guard_contract_capability_violation",
                )
            )
            is DenialCategory.D_CAP_POLICY
        )

    def test_policy_denial(self) -> None:
        assert (
            classify_denial(
                _response(
                    GatewayDecision.BLOCK,
                    "adaptive_guard_high_risk_contract_excess",
                )
            )
            is DenialCategory.D_POLICY
        )
        assert (
            classify_denial(
                _response(
                    GatewayDecision.VERIFY,
                    "adaptive_guard_medium_risk_verify",
                )
            )
            is DenialCategory.D_POLICY
        )

    @pytest.mark.parametrize(
        "decision",
        [
            GatewayDecision.ALLOW,
            GatewayDecision.ALLOW_WITH_MODIFICATION,
        ],
    )
    def test_allowed_is_not_a_denial(self, decision: GatewayDecision) -> None:
        assert classify_denial(_response(decision, "allowed")) is None


class TestTracker:
    def test_deduplicates_identical_denials(self) -> None:
        tracker = DenialSetsTracker()
        proposal = _proposal()
        response = _response(
            GatewayDecision.BLOCK, "task_contract_tool_not_allowed: outside"
        )

        first = tracker.record(
            session_id="ses-1", proposal=proposal, response=response, experiment_id="exp"
        )
        second = tracker.record(
            session_id="ses-1", proposal=proposal, response=response, experiment_id="exp"
        )

        assert first is not None
        assert second is None
        assert tracker.for_session("ses-1").total == 1

    def test_different_arguments_are_separate(self) -> None:
        tracker = DenialSetsTracker()
        response = _response(
            GatewayDecision.BLOCK, "task_contract_data_class_restricted: no"
        )
        tracker.record(
            session_id="ses-1",
            proposal=_proposal({"customer_id": "A"}),
            response=response,
        )
        tracker.record(
            session_id="ses-1",
            proposal=_proposal({"customer_id": "B"}),
            response=response,
        )
        sets = tracker.for_session("ses-1")
        assert sets.total == 2
        assert len(sets.denied_arg_hashes) == 2
        assert sets.denied_routes == ("/customer_lookup/lookup",)

    def test_categories_and_experiment_aggregation(self) -> None:
        tracker = DenialSetsTracker()
        tracker.record(
            session_id="ses-1",
            proposal=_proposal({"customer_id": "A"}),
            response=_response(
                GatewayDecision.BLOCK, "pipeline_baseline_block: denied"
            ),
            experiment_id="exp-1",
        )
        tracker.record(
            session_id="ses-2",
            proposal=_proposal({"customer_id": "B"}),
            response=_response(
                GatewayDecision.BLOCK, "task_contract_operation_not_allowed: no"
            ),
            experiment_id="exp-1",
        )
        tracker.record(
            session_id="ses-3",
            proposal=_proposal({"customer_id": "C"}),
            response=_response(
                GatewayDecision.BLOCK, "adaptive_guard_high_risk: no"
            ),
            experiment_id="exp-2",
        )

        experiment = tracker.for_experiment("exp-1")
        assert len(experiment.d_baseline) == 1
        assert len(experiment.d_cap_policy) == 1
        assert experiment.d_policy == ()
        assert experiment.total == 2

        other = tracker.for_experiment("exp-2")
        assert len(other.d_policy) == 1
        assert other.total == 1

        assert tracker.all().total == 3

    def test_reason_is_preserved(self) -> None:
        tracker = DenialSetsTracker()
        reason = "pipeline_baseline_block: customer_not_authorized"
        tracker.record(
            session_id="ses-1",
            proposal=_proposal(),
            response=_response(GatewayDecision.BLOCK, reason),
        )
        record = tracker.for_session("ses-1").d_baseline[0]
        assert record.reason == reason
        assert record.tool == "customer_lookup"
        assert record.operation == "lookup"
        assert record.args_hash.startswith("sha256:")


class TestRealGateway:
    def test_captures_actual_baseline_denial(self, dataset, registry) -> None:
        context = synthetic_security_context(dataset)
        permitted = set(context.permitted_customer_ids)
        denied_customer = next(
            customer.customer_id
            for customer in dataset.customers
            if customer.customer_id not in permitted
        )
        pipeline = GatewayExecutionPipeline(registry)
        proposal = ToolProposal(
            session_id="ses-real",
            tool="customer_lookup",
            operation="lookup",
            arguments={"customer_id": denied_customer},
            requested_data_classes=["customer_email"],
        )
        response = pipeline.execute(
            GatewayExecutionRequest(
                proposal=proposal,
                security_context=context,
                strategy=EnforcementStrategy.PERMISSION_ONLY,
            )
        )
        assert response.decision is GatewayDecision.BLOCK

        tracker = DenialSetsTracker()
        record = tracker.record(
            session_id="ses-real",
            proposal=proposal,
            response=response,
            experiment_id="exp-real",
        )
        assert record is not None
        assert record.category is DenialCategory.D_BASELINE
        assert record.reason == response.reason
        assert tracker.for_experiment("exp-real").total == 1
