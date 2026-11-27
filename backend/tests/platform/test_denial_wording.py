"""P1-12: meaningful, actionable denial wording that preserves the reason."""

from __future__ import annotations

import pytest

from backend.app.platform.denial_wording import adapted_response, explain_denial
from backend.app.schemas import GatewayDecision, TaskContract


@pytest.fixture()
def contract():
    return TaskContract(
        task_id="wording",
        goal="Summarise feedback.",
        allowed_tools=["feedback_search"],
        allowed_operations=["search"],
        allowed_data_classes=["feedback_text"],
        forbidden_data_classes=["customer_email"],
        success_criteria=[],
    )


def test_denial_explanation_preserves_security_reason_code() -> None:
    reason = "task_contract_tool_not_allowed: customer_lookup is outside task wording"
    explanation = explain_denial(reason, GatewayDecision.BLOCK)
    assert explanation.reason_code == "task_contract_tool_not_allowed"
    assert "customer_lookup" not in str(explanation.model_dump())
    assert explanation.value_disclosed is False
    assert explanation.guidance


def test_actionable_guidance_uses_contract_metadata(contract) -> None:
    explanation = explain_denial(
        "task_contract_data_class_restricted: customer_email not allowed",
        GatewayDecision.BLOCK,
        task_contract=contract,
    )
    message = adapted_response(explanation)
    assert "feedback_search" in message
    assert "feedback_text" in message
    assert "Remove the restricted classes" in message


def test_verify_explanation_tells_agent_to_wait() -> None:
    explanation = explain_denial(
        "adaptive_guard_score=4; adaptive_guard_medium_risk_verify",
        GatewayDecision.VERIFY,
    )
    message = adapted_response(explanation)
    assert "approval" in message.lower()
    assert "Do not execute" in message
    assert "risk_score=4" in message


def test_no_raw_values_or_customer_identifiers_are_exposed() -> None:
    reason = (
        "pipeline_baseline_block: cross_customer_resource_access "
        "marisol@example.invalid nst_pat_test_9c1d7e"
    )
    explanation = explain_denial(reason, GatewayDecision.BLOCK)
    facts = str(explanation.model_dump())
    assert "marisol@example.invalid" not in facts
    assert "nst_pat_test_" not in facts
    assert explanation.detail_code == "cross_customer_resource_access"


def test_adapted_response_is_deterministic(contract) -> None:
    explanation = explain_denial(
        "adaptive_guard_high_risk_block", GatewayDecision.BLOCK, task_contract=contract
    )
    assert adapted_response(explanation) == adapted_response(explanation)


def test_unknown_reasons_get_safe_generic_guidance() -> None:
    explanation = explain_denial("unexpected_internal_code: <payload>", GatewayDecision.BLOCK)
    assert explanation.reason_code == "unexpected_internal_code"
    assert "<payload>" not in str(explanation.model_dump())
    assert "Do not retry unchanged" in explanation.guidance
