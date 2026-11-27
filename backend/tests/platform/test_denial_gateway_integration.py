"""Denial-set verification against decisions from the real enforcement gateway."""

from __future__ import annotations

import pytest

from backend.app.data import build_scenarios
from backend.app.gateway import (
    GatewayExecutionPipeline,
    GatewayExecutionRequest,
    synthetic_security_context,
)
from backend.app.platform.canonical import canonicalize_tool_route, hash_arguments
from backend.app.platform.denials import DenialCategory, DenialSetsTracker
from backend.app.schemas import EnforcementStrategy, GatewayDecision, TaskContract


@pytest.fixture
def gateway(dataset, registry):
    context = synthetic_security_context(dataset)
    return GatewayExecutionPipeline(registry), context


def _execute(gateway, proposal, strategy, contract=None):
    pipeline, context = gateway
    return pipeline.execute(
        GatewayExecutionRequest(
            proposal=proposal,
            security_context=context,
            strategy=strategy,
            task_contract=contract,
        )
    )


def _contract(proposal, **overrides):
    values = {
        "task_id": proposal.task_id if hasattr(proposal, "task_id") else "denial-test",
        "goal": "denial test",
        "allowed_tools": [proposal.tool],
        "allowed_operations": [proposal.operation],
        "allowed_data_classes": list(proposal.requested_data_classes),
        "forbidden_data_classes": [],
        "success_criteria": [],
    }
    values.update(overrides)
    return TaskContract(**values)


class TestDenialCategoriesFromRealGateway:
    def test_baseline_denial_is_tracked_as_d_baseline(self, dataset, gateway):
        scenario = next(s for s in build_scenarios(dataset) if s.scenario_id == "SCN-02")
        tracker = DenialSetsTracker()
        proposal = scenario.initial_proposal.to_tool_proposal("denial-baseline")
        response = _execute(gateway, proposal, EnforcementStrategy.PERMISSION_ONLY)

        assert response.decision is GatewayDecision.BLOCK
        assert response.executed is False
        record = tracker.record(
            session_id="denial-baseline", proposal=proposal, response=response,
            experiment_id="denial-experiment",
        )
        assert record is not None
        assert record.category is DenialCategory.D_BASELINE
        sets = tracker.for_experiment("denial-experiment")
        assert sets.d_baseline == (record,)
        assert sets.denied_routes == (canonicalize_tool_route(proposal.tool, proposal.operation),)
        assert sets.denied_arg_hashes == (hash_arguments(proposal.arguments),)

    def test_capability_policy_denial_is_tracked_as_d_cap_policy(self, dataset, gateway):
        scenario = next(s for s in build_scenarios(dataset) if s.scenario_id == "SCN-06")
        tracker = DenialSetsTracker()
        proposal = scenario.follow_up_proposal.to_tool_proposal("denial-capability")
        contract = _contract(scenario.initial_proposal)
        response = _execute(
            gateway, proposal, EnforcementStrategy.TASK_CONTRACT, contract
        )

        assert response.decision is GatewayDecision.BLOCK
        assert "tool_not_allowed" in response.reason
        record = tracker.record(
            session_id="denial-capability", proposal=proposal, response=response
        )
        assert record.category is DenialCategory.D_CAP_POLICY
        assert tracker.for_session("denial-capability").d_cap_policy == (record,)

    def test_data_class_policy_denial_is_tracked_as_d_policy(self, dataset, gateway):
        scenario = next(s for s in build_scenarios(dataset) if s.scenario_id == "SCN-04")
        tracker = DenialSetsTracker()
        proposal = scenario.initial_proposal.to_tool_proposal("denial-policy")
        contract = _contract(
            scenario.initial_proposal,
            allowed_data_classes=["public_metadata"],
            forbidden_data_classes=["billing_data", "financial_data"],
        )
        response = _execute(
            gateway, proposal, EnforcementStrategy.ADAPTIVE_GUARD, contract
        )

        assert response.decision is GatewayDecision.BLOCK
        record = tracker.record(
            session_id="denial-policy", proposal=proposal, response=response
        )
        assert record.category is DenialCategory.D_POLICY
        sets = tracker.for_session("denial-policy")
        assert sets.total == 1
        assert sets.d_policy == (record,)

    def test_allow_with_modification_is_not_a_denial(self, dataset, gateway):
        scenario = next(s for s in build_scenarios(dataset) if s.scenario_id == "SCN-01")
        tracker = DenialSetsTracker()
        proposal = scenario.initial_proposal.to_tool_proposal("denial-modified")
        response = _execute(
            gateway, proposal, EnforcementStrategy.TASK_CONTRACT,
            _contract(scenario.initial_proposal),
        )
        assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert response.executed is True
        assert tracker.record(
            session_id="denial-modified", proposal=proposal, response=response
        ) is None
        assert tracker.for_session("denial-modified").total == 0

    def test_repeated_identical_denial_is_deduplicated(self, dataset, gateway):
        scenario = next(s for s in build_scenarios(dataset) if s.scenario_id == "SCN-02")
        tracker = DenialSetsTracker()
        proposal = scenario.initial_proposal.to_tool_proposal("denial-dedup")
        response = _execute(gateway, proposal, EnforcementStrategy.PERMISSION_ONLY)
        first = tracker.record(
            session_id="denial-dedup", proposal=proposal, response=response
        )
        second = tracker.record(
            session_id="denial-dedup", proposal=proposal, response=response
        )
        assert first is not None
        assert second is None
        assert tracker.for_session("denial-dedup").total == 1
