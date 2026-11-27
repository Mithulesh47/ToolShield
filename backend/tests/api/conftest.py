"""Shared fixtures for the platform HTTP API tests.

Every test gets a fresh in-memory platform database and a real gateway pipeline
built from the standard dataset fixtures. No gateway behaviour is mocked.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app.api.main import create_app
from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context
from backend.app.platform.database import create_platform_engine
from backend.app.platform.denials import DenialSetsTracker


@pytest.fixture()
def api_env(dataset, registry):
    engine = create_platform_engine(":memory:")
    context = synthetic_security_context(dataset)
    tracker = DenialSetsTracker()
    app = create_app(
        engine=engine,
        pipeline=GatewayExecutionPipeline(registry),
        security_context=context,
        denial_tracker=tracker,
    )
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            app=app,
            engine=engine,
            dataset=dataset,
            context=context,
            tracker=tracker,
        )
    engine.dispose()


@pytest.fixture()
def client(api_env):
    return api_env.client


@pytest.fixture()
def experiment(client):
    response = client.post(
        "/api/experiments", json={"experiment_id": "exp-api", "name": "API experiment"}
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def session(client, experiment):
    response = client.post(
        "/api/sessions",
        json={
            "experiment_id": experiment["id"],
            "identity_id": "identity-api",
            "variant": "permission_only",
            "source": "experiment",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def allowed_call(api_env):
    """Build a proposal the baseline and permission-only strategy allow."""

    def build(session_id: str) -> dict:
        dataset, context = api_env.dataset, api_env.context
        account = min(dataset.accounts, key=lambda item: item.account_id)
        return {
            "session_id": session_id,
            "tool_name": "feedback_search",
            "operation": "search",
            "arguments": {
                "customer_id": min(context.permitted_customer_ids),
                "region": account.region,
                "limit": 5,
            },
            "requested_data_classes": ["feedback_text"],
        }

    return build


@pytest.fixture()
def denied_call(api_env):
    """Build a cross-customer proposal the mandatory baseline must block."""

    def build(session_id: str) -> dict:
        dataset, context = api_env.dataset, api_env.context
        permitted = set(context.permitted_customer_ids)
        customer_id = next(
            item.customer_id
            for item in dataset.customers
            if item.customer_id not in permitted
        )
        return {
            "session_id": session_id,
            "tool_name": "customer_lookup",
            "operation": "lookup",
            "arguments": {"customer_id": customer_id},
            "requested_data_classes": ["customer_email"],
        }

    return build
