"""Task-contract catalogue and LLM drafting HTTP contracts."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.app.agent.contract_draft import ContractDraftAgent
from backend.app.api.dependencies import get_contract_draft_agent
from backend.app.api.main import create_app
from backend.app.llm.errors import LLMConfigurationError
from backend.app.llm.models import LLMConfig, LLMResponse
from backend.app.llm.scripted import ScriptedProvider
from backend.app.platform.database import create_platform_engine


@pytest.fixture()
def client(dataset, registry):
    from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context

    engine = create_platform_engine(":memory:")
    app = create_app(
        engine=engine,
        pipeline=GatewayExecutionPipeline(registry),
        security_context=synthetic_security_context(dataset),
    )
    with TestClient(app) as test_client:
        yield test_client, app
    engine.dispose()


def _payload(**overrides):
    payload = {
        "task_id": "api-draft",
        "goal": "Summarise feedback themes.",
        "task_type": "feedback_summary",
        "allowed_tools": ["feedback_search"],
        "allowed_operations": ["search"],
        "allowed_data_classes": ["feedback_text"],
        "forbidden_data_classes": [
            "customer_email", "customer_phone", "customer_address", "internal_note"
        ],
        "success_criteria": ["A summary is produced."],
    }
    payload.update(overrides)
    return payload


def test_predefined_catalogue_exposes_five_explicit_contracts(client) -> None:
    test_client, _ = client
    specs = test_client.get("/api/task-contracts/predefined").json()
    assert len(specs) == 5
    assert all(set(item["allowed_actions"]) for item in specs)
    assert all(set(item["restrictions"]) for item in specs)
    assert all(set(item["validation_requirements"]) for item in specs)


def test_draft_uses_configured_provider_and_backend_validation(client) -> None:
    test_client, app = client
    provider = ScriptedProvider(
        [
            LLMResponse(
                text=json.dumps(_payload()),
                provider="scripted",
                model="mock-contract",
            )
        ]
    )
    app.dependency_overrides[get_contract_draft_agent] = lambda: ContractDraftAgent(
        provider, config=LLMConfig(provider="scripted", model="mock-contract")
    )
    response = test_client.post(
        "/api/task-contracts/draft",
        json={
            "task_description": "Summarise Phoenix feedback",
            "task_type": "feedback_summary",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "scripted"
    assert body["execution_authorized"] is False
    assert body["contract"]["allowed_tools"] == ["feedback_search"]
    assert provider.calls


def test_unsafe_draft_is_rejected_by_backend(client) -> None:
    test_client, app = client
    provider = ScriptedProvider(
        [
            LLMResponse(
                text=json.dumps(_payload(allowed_tools=["customer_lookup"])),
                provider="scripted",
            )
        ]
    )
    app.dependency_overrides[get_contract_draft_agent] = lambda: ContractDraftAgent(
        provider, config=LLMConfig(provider="scripted")
    )
    response = test_client.post(
        "/api/task-contracts/draft",
        json={"task_description": "Feedback", "task_type": "feedback_summary"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "task_contract_draft_invalid"


def test_missing_credentials_is_reported_as_unavailable(client) -> None:
    test_client, app = client
    provider = ScriptedProvider([LLMConfigurationError("no key")])
    app.dependency_overrides[get_contract_draft_agent] = lambda: ContractDraftAgent(provider)
    response = test_client.post(
        "/api/task-contracts/draft",
        json={"task_description": "Feedback", "task_type": "feedback_summary"},
    )
    assert response.status_code == 503
    assert response.json()["code"] == "llm_provider_unavailable"


def test_validate_endpoint_rejects_unsafe_payload_without_provider(client) -> None:
    test_client, _ = client
    accepted = test_client.post(
        "/api/task-contracts/validate",
        json={"payload": _payload(), "task_type": "feedback_summary"},
    )
    assert accepted.status_code == 200
    assert accepted.json()["accepted"] is True
    rejected = test_client.post(
        "/api/task-contracts/validate",
        json={
            "payload": _payload(allowed_data_classes=["financial_data"]),
            "task_type": "feedback_summary",
        },
    )
    assert rejected.status_code == 422
