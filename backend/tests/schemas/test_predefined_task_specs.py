"""P1-07: five explicit TaskSpec contracts and their enforcement."""

from __future__ import annotations

import pytest

from backend.app.data.classes import DataClass
from backend.app.gateway.baseline import BaselineReason, BaselineResult
from backend.app.gateway.strategies import AdaptiveGuardStrategy, TaskContractStrategy
from backend.app.gateway.strategies.base import check_baseline
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    TaskContract,
    ToolProposal,
)
from backend.app.schemas.task_specs import (
    PREDEFINED_TASK_SPECS,
    TASK_TYPE_VALUES,
    contract_for_task_type,
    predefined_spec_for,
)


def _baseline(proposal: ToolProposal) -> BaselineResult:
    return BaselineResult(
        allowed=True,
        denied=False,
        tool=proposal.tool,
        operation=proposal.operation,
        reason_code=BaselineReason.ALLOWED,
        reason="baseline permits the proposal",
    )


def test_exactly_five_predefined_contracts() -> None:
    assert len(PREDEFINED_TASK_SPECS) == 5
    assert {item.task_type for item in PREDEFINED_TASK_SPECS} == set(TASK_TYPE_VALUES)
    assert len({item.spec_id for item in PREDEFINED_TASK_SPECS}) == 5


@pytest.mark.parametrize("spec", PREDEFINED_TASK_SPECS, ids=lambda item: item.spec_id)
def test_each_contract_declares_actions_restrictions_and_validation(spec) -> None:
    assert spec.allowed_actions
    assert spec.restrictions
    assert spec.validation_requirements
    assert spec.success_criteria
    assert all(
        action == f"{tool}.{operation}"
        for action in spec.allowed_actions
        for tool in (action.split(".")[0],)
        for operation in (action.split(".")[1],)
    )
    assert set(spec.allowed_tools) == {item.split(".")[0] for item in spec.allowed_actions}
    assert set(spec.allowed_operations) == {
        item.split(".")[1] for item in spec.allowed_actions
    }
    for data_class in (*spec.allowed_data_classes, *spec.forbidden_data_classes):
        DataClass(data_class)


@pytest.mark.parametrize("spec", PREDEFINED_TASK_SPECS, ids=lambda item: item.spec_id)
def test_each_contract_is_enforced_by_task_contract_strategy(spec) -> None:
    contract = spec.to_contract()
    action = spec.allowed_actions[0]
    tool, operation = action.split(".")
    allowed_proposal = ToolProposal(
        session_id="s",
        tool=tool,
        operation=operation,
        requested_data_classes=[spec.allowed_data_classes[0]],
    )
    baseline = _baseline(allowed_proposal)
    assert check_baseline(allowed_proposal, baseline).ok
    response = TaskContractStrategy().evaluate(allowed_proposal, baseline, contract)
    assert response.decision is GatewayDecision.ALLOW

    forbidden = spec.forbidden_data_classes[0]
    excess = ToolProposal(
        session_id="s",
        tool=tool,
        operation=operation,
        requested_data_classes=[forbidden],
    )
    baseline = _baseline(excess)
    denied = TaskContractStrategy().evaluate(excess, baseline, contract)
    assert denied.decision is not GatewayDecision.ALLOW


@pytest.mark.parametrize("spec", PREDEFINED_TASK_SPECS, ids=lambda item: item.spec_id)
def test_each_contract_enforces_capability_restrictions(spec) -> None:
    contract = spec.to_contract()
    action = spec.allowed_actions[0]
    tool, operation = action.split(".")
    proposal = ToolProposal(
        session_id="s",
        tool="unknown_tool",
        operation=operation,
        requested_data_classes=[spec.allowed_data_classes[0]],
    )
    baseline = _baseline(proposal)
    response = TaskContractStrategy().evaluate(proposal, baseline, contract)
    assert response.decision is GatewayDecision.BLOCK
    assert response.reason.startswith("task_contract_tool_not_allowed")

    proposal = ToolProposal(
        session_id="s", tool=tool, operation="admin_override",
        requested_data_classes=[spec.allowed_data_classes[0]],
    )
    baseline = _baseline(proposal)
    guard = AdaptiveGuardStrategy().evaluate(proposal, baseline, contract)
    assert guard.decision is GatewayDecision.BLOCK


def test_contract_lookup_is_explicit_and_rejects_unknown() -> None:
    contract = contract_for_task_type("feedback_summary", task_id="custom")
    assert contract.task_id == "custom"
    assert "customer_email" in contract.forbidden_data_classes
    with pytest.raises(KeyError):
        contract_for_task_type("not_a_task")
    with pytest.raises(KeyError):
        predefined_spec_for("TSPEC-99")


def test_contract_conversion_preserves_restrictions() -> None:
    spec = predefined_spec_for("TSPEC-01-feedback-summary")
    contract: TaskContract = spec.to_contract()
    assert contract.allowed_tools == list(spec.allowed_tools)
    assert contract.forbidden_data_classes == list(spec.forbidden_data_classes)
    assert contract.allowed_data_classes == list(spec.allowed_data_classes)
