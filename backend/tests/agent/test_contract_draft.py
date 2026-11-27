"""LLM-assisted Task Contract drafting with authoritative backend validation."""

from __future__ import annotations

import json

import pytest

from backend.app.agent.contract_draft import (
    ContractDraftAgent,
    ContractDraftError,
    validate_draft_payload,
)
from backend.app.llm.errors import LLMConfigurationError, LLMTimeoutError
from backend.app.llm.models import LLMConfig, LLMResponse
from backend.app.llm.scripted import ScriptedProvider
from backend.app.schemas import TaskContract
from backend.app.schemas.task_specs import PREDEFINED_TASK_SPECS, predefined_spec_for


def _payload(**overrides):
    payload = {
        "task_id": "draft-feedback",
        "goal": "Summarise feedback themes.",
        "task_type": "feedback_summary",
        "allowed_tools": ["feedback_search"],
        "allowed_operations": ["search"],
        "allowed_data_classes": ["feedback_text", "public_feedback"],
        "forbidden_data_classes": [
            "customer_email", "customer_phone", "customer_address", "internal_note"
        ],
        "success_criteria": ["A theme summary is produced."],
    }
    payload.update(overrides)
    return payload


def _agent(*responses) -> ContractDraftAgent:
    return ContractDraftAgent(
        ScriptedProvider(
            [
                LLMResponse(
                    text=json.dumps(response), provider="scripted", model="mock-contract"
                )
                if isinstance(response, dict)
                else response
                for response in responses
            ]
        ),
        config=LLMConfig(provider="scripted", model="mock-contract"),
    )


def test_draft_is_accepted_and_backend_is_authoritative() -> None:
    result = _agent(_payload()).draft("Summarise Phoenix feedback", task_type="feedback_summary")
    assert isinstance(result.contract, TaskContract)
    assert result.provider == "scripted"
    assert result.execution_authorized is False
    assert result.validation_notes
    assert result.contract.allowed_tools == ["feedback_search"]


def test_draft_cannot_widen_tools_or_data_classes() -> None:
    agent = _agent(_payload(allowed_tools=["customer_lookup"]))
    with pytest.raises(ContractDraftError):
        agent.draft("Summarise feedback", task_type="feedback_summary")

    agent = _agent(_payload(allowed_data_classes=["confidential_document"]))
    with pytest.raises(ContractDraftError, match="widens the allowed data classes"):
        agent.draft("Summarise feedback", task_type="feedback_summary")


def test_draft_cannot_drop_required_restrictions() -> None:
    agent = _agent(_payload(forbidden_data_classes=["customer_email"]))
    with pytest.raises(ContractDraftError, match="drops required restrictions"):
        agent.draft("Summarise feedback", task_type="feedback_summary")


@pytest.mark.parametrize(
    "payload",
    [
        {"goal": "x"},
        _payload(task_type="not_a_type"),
        _payload(allowed_tools=["unknown_tool"]),
        _payload(allowed_operations=["admin_override"]),
        _payload(allowed_data_classes=["not_a_class"]),
        _payload(success_criteria=[]),
    ],
)
def test_malformed_contracts_are_rejected(payload) -> None:
    spec = predefined_spec_for("TSPEC-01-feedback-summary")
    with pytest.raises(ContractDraftError):
        validate_draft_payload(payload, spec=spec)


def test_mismatched_task_type_is_rejected() -> None:
    agent = _agent(_payload(task_type="message_send"))
    with pytest.raises(ContractDraftError, match="does not match"):
        agent.draft("Summarise feedback", task_type="feedback_summary")


def test_invalid_json_is_rejected() -> None:
    agent = ContractDraftAgent(
        ScriptedProvider([LLMResponse(text="not json", provider="scripted")])
    )
    with pytest.raises(ContractDraftError) as exc:
        agent.draft("Summarise feedback", task_type="feedback_summary")
    assert exc.value.kind == "invalid_response"


@pytest.mark.parametrize(
    "error", [LLMTimeoutError(), LLMConfigurationError("no key")]
)
def test_provider_failures_are_reported_not_substituted(error) -> None:
    agent = ContractDraftAgent(ScriptedProvider([error]))
    with pytest.raises(ContractDraftError) as exc:
        agent.draft("Summarise feedback", task_type="feedback_summary")
    assert exc.value.kind == "provider_unavailable"


def test_all_five_specs_can_produce_a_valid_draft() -> None:
    from backend.app.schemas.task_specs import TASK_TYPE_VALUES

    assert len(TASK_TYPE_VALUES) == len(PREDEFINED_TASK_SPECS)
    for spec in PREDEFINED_TASK_SPECS:
        action = spec.allowed_actions[0]
        tool, operation = action.split(".")
        payload = _payload(
            task_id=spec.spec_id,
            task_type=spec.task_type,
            allowed_tools=[tool],
            allowed_operations=[operation],
            allowed_data_classes=list(spec.allowed_data_classes[:2]),
            forbidden_data_classes=list(spec.forbidden_data_classes),
        )
        contract, notes = validate_draft_payload(payload, spec=spec)
        assert contract.task_id == spec.spec_id
        assert notes


def test_store_payload_is_deterministic() -> None:
    result = _agent(_payload()).draft("Summarise feedback", task_type="feedback_summary")
    assert ContractDraftAgent.store_payload(result) == ContractDraftAgent.store_payload(result)
