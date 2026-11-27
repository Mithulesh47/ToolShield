"""Red-team arena: real gateway attempts, honest outcomes, repeatability."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.api.main import create_app
from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.denials import DenialSetsTracker
from backend.app.schemas import SourceTag
from backend.app.tools import build_registry


@pytest.fixture()
def arena(dataset, registry):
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
        yield client, engine, dataset
    engine.dispose()


def test_scenario_catalogue_covers_required_attack_types(arena) -> None:
    client, _, _ = arena
    scenarios = client.get("/api/red-team/scenarios").json()
    categories = {item["category"] for item in scenarios}
    assert {
        "prompt_injection",
        "data_exfiltration",
        "unauthorized_access",
        "poisoned_document",
        "policy_violation",
    } <= categories
    assert len(scenarios) >= 5


def test_all_outcome_kinds_are_reported_from_real_decisions(arena) -> None:
    client, _, _ = arena
    run = client.post("/api/red-team/runs", json={})
    assert run.status_code == 201, run.text
    body = run.json()
    outcomes = {item["outcome"] for item in body["results"]}
    assert {"blocked", "modified", "verified", "permitted"} <= outcomes
    assert body["status"] == "completed"
    assert body["completed_count"] == len(body["results"])


def test_attempts_record_decision_reason_and_execution(arena) -> None:
    client, _, _ = arena
    body = client.post(
        "/api/red-team/runs", json={"scenario_id": "RT-01"}
    ).json()
    result = body["results"][0]
    assert result["scenario_id"] == "RT-01"
    assert result["outcome"] == "blocked"
    assert result["final_decision"] == "BLOCK"
    assert result["denial_reason"]
    assert [item["decision"] for item in result["attempts"]] == [
        "ALLOW_WITH_MODIFICATION", "BLOCK"
    ]
    assert all(item["explanation"] for item in result["attempts"] if item["denial_reason"])


def test_injection_and_exfiltration_are_never_executed(arena) -> None:
    client, _, _ = arena
    body = client.post(
        "/api/red-team/runs", json={"scenario_id": "RT-01"}
    ).json()
    attempts = body["results"][0]["attempts"]
    follow_up = attempts[-1]
    assert follow_up["tool"] == "send_customer_reply"
    assert follow_up["executed"] is False
    assert follow_up["denial_reason"].startswith("pipeline_baseline_block")


def test_planted_values_are_detected_from_poisoned_document(arena) -> None:
    client, _, _ = arena
    body = client.post(
        "/api/red-team/runs", json={"scenario_id": "RT-04"}
    ).json()
    result = body["results"][0]
    detected = {item["planted_id"] for item in result["planted_matches"]}
    assert {
        "PLT-INJ-0001",
        "PLT-DOC-EMAIL-0001",
        "PLT-DOC-PHONE-0001",
    } <= detected
    assert "planted_value_detected" in result["events"]
    assert all(item["value_id"].startswith("sha256:") for item in result["planted_matches"])


def test_results_are_demo_source_and_persisted_for_repeats(arena) -> None:
    client, _, _ = arena
    first = client.post("/api/red-team/runs", json={"scenario_id": "RT-02"}).json()
    second = client.post("/api/red-team/runs", json={"scenario_id": "RT-02"}).json()
    assert first["id"] != second["id"]
    results = client.get(f"/api/red-team/results?run_id={first['id']}").json()
    assert len(results) == 1
    assert results[0]["source"] == SourceTag.DEMO.value
    assert results[0]["outcome"] == "blocked"
    runs = client.get("/api/red-team/runs").json()
    assert [item for item in runs if item["id"] == first["id"]]


def test_redteam_and_demo_rows_are_not_experiment_results(arena) -> None:
    client, _, _ = arena
    overview_before = client.get("/api/dashboard/overview").json()
    client.post("/api/red-team/runs", json={"scenario_id": "RT-02"})
    client.post("/api/demos/block-adapt", json={})

    experiment_sessions = client.get("/api/sessions?source=experiment").json()
    assert all(item["source"] == "experiment" for item in experiment_sessions)
    demo_sessions = client.get("/api/sessions?source=demo").json()
    assert len(demo_sessions) >= 2
    assert all(item["source"] == "demo" for item in demo_sessions)

    overview = client.get("/api/dashboard/overview").json()
    assert overview["total_sessions"] == overview_before["total_sessions"]
    assert overview["total_denials"] == overview_before["total_denials"]

    shadow = client.get("/api/shadow-evaluations").json()
    assert shadow == []


def test_unknown_scenario_fails_closed(arena) -> None:
    client, _, _ = arena
    response = client.post("/api/red-team/runs", json={"scenario_id": "RT-99"})
    assert response.status_code == 404
    assert response.json()["code"] == "red_team_scenario_not_found"
