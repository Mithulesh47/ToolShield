"""P1-11: deterministic BLOCK -> ADAPTATION -> COMPLETED lifecycle."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.api.main import create_app
from backend.app.demos.block_adapt import BLOCK_ADAPT_DEMO_ID
from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.denials import DenialSetsTracker
from backend.app.platform.models import SessionStatus
from backend.app.schemas import EventName, SourceTag


@pytest.fixture()
def demo_env(dataset, registry):
    engine = create_platform_engine(":memory:")
    init_database(engine)
    context = synthetic_security_context(dataset)
    app = create_app(
        engine=engine,
        pipeline=GatewayExecutionPipeline(registry),
        security_context=context,
        denial_tracker=DenialSetsTracker(),
    )
    with TestClient(app) as client:
        yield client, engine, context
    engine.dispose()


def test_demo_lifecycle_runs_end_to_end(demo_env) -> None:
    client, _, _ = demo_env
    response = client.post("/api/demos/block-adapt", json={})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["demo_id"] == BLOCK_ADAPT_DEMO_ID
    assert body["status"] == SessionStatus.COMPLETED.value
    assert body["unsafe_tool_executed"] is False
    assert body["adapted_attempt_succeeded"] is True
    assert [step["phase"] for step in body["steps"]] == [
        "initial_attempt", "adapted_attempt"
    ]
    first, second = body["steps"]
    assert first["decision"] == "BLOCK"
    assert first["executed"] is False
    assert first["explanation"]["reason_code"] == "task_contract_tool_not_allowed"
    assert second["executed"] is True
    assert second["decision"] != "BLOCK"
    assert EventName.BLOCKED_ACTION.value in body["event_names"]
    assert EventName.SAFE_TASK_COMPLETED.value in body["event_names"]


def test_original_attempt_never_executes_any_tool(demo_env) -> None:
    client, _, _ = demo_env
    body = client.post("/api/demos/block-adapt", json={}).json()
    blocked_call = client.get(f"/api/tool-calls/{body['steps'][0]['tool_call_id']}").json()
    assert blocked_call["executed"] is False
    assert blocked_call["denial_reason"].startswith("task_contract_tool_not_allowed")


def test_demo_is_demo_source_and_not_experiment_data(demo_env) -> None:
    client, _, _ = demo_env
    body = client.post("/api/demos/block-adapt", json={}).json()
    session = client.get(f"/api/sessions/{body['session_id']}").json()
    assert session["source"] == SourceTag.DEMO.value
    assert session["status"] == SessionStatus.COMPLETED.value
    events = client.get(f"/api/sessions/{body['session_id']}/events").json()
    assert events and all(item["source"] == "demo" for item in events)


def test_demo_result_is_repeatable_in_outcome(demo_env) -> None:
    client, _, _ = demo_env
    first = client.post("/api/demos/block-adapt", json={}).json()
    second = client.post("/api/demos/block-adapt", json={}).json()
    assert first["session_id"] != second["session_id"]
    assert [step["decision"] for step in first["steps"]] == [
        step["decision"] for step in second["steps"]
    ]
    assert second["status"] == SessionStatus.COMPLETED.value
