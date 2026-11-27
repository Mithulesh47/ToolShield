"""Phase 2 experiment execution API contract tests."""

from __future__ import annotations

import time

from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.platform.models import Event, SessionRecord, ToolCall


def request_payload(experiment_id: str, **overrides):
    values = {
        "experiment_id": experiment_id,
        "task_count": 6,
        "seed": 42,
        "max_concurrency": 2,
        "requests_per_minute": 600,
        "execution_mode": "deterministic",
    }
    values.update(overrides)
    return values


def wait_for_terminal(client, run_id: str, timeout: float = 15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/experiment/runs/{run_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish within {timeout}s")


class TestExperimentRunEndpoints:
    def test_pilot_starts_in_background_and_persists_results(self, client, api_env):
        response = client.post(
            "/api/experiment/pilot", json=request_payload("pilot-api")
        )
        assert response.status_code == 202, response.text
        run = response.json()
        assert run["run_type"] == "pilot"
        assert run["total_count"] == 6
        final = wait_for_terminal(client, run["run_id"])
        assert final["status"] == "completed"
        assert final["completed_count"] + final["failed_count"] == 6

        results = client.get(f"/api/experiment/runs/{run['run_id']}/results")
        assert results.status_code == 200
        report = results.json()
        assert report["totals"]["total_sessions"] == 6
        assert len(report["strategy_comparison"]) == 3
        assert len(report["task_type_breakdown"]) >= 1

        sessions = client.get(f"/api/experiment/runs/{run['run_id']}/sessions")
        assert sessions.status_code == 200
        assert len(sessions.json()) == 6

        with SQLSession(api_env.engine) as db:
            assert len(db.exec(select(SessionRecord)).all()) == 6
            assert len(db.exec(select(ToolCall)).all()) > 0
            events = db.exec(select(Event)).all()
            assert all(item.source.value == "experiment" for item in events)

    def test_invalid_configuration_is_rejected(self, client):
        response = client.post(
            "/api/experiment/pilot",
            json=request_payload("invalid-api", execution_mode="llm"),
        )
        assert response.status_code == 422
        assert "operator_approval" in response.json()["detail"]

    def test_final_run_requires_balanced_allocation(self, client):
        response = client.post(
            "/api/experiment/run",
            json=request_payload("unbalanced-api", task_count=7),
        )
        assert response.status_code == 422
        assert "divisible" in response.json()["detail"]

    def test_final_run_starts_and_status_is_retrievable(self, client):
        response = client.post(
            "/api/experiment/run", json=request_payload("final-api", task_count=6)
        )
        assert response.status_code == 202, response.text
        run = response.json()
        assert run["run_type"] == "final"
        status_response = client.get(f"/api/experiment/runs/{run['run_id']}")
        assert status_response.status_code == 200
        assert status_response.json()["run_id"] == run["run_id"]
        wait_for_terminal(client, run["run_id"])

    def test_unknown_run_returns_404(self, client):
        response = client.get("/api/experiment/runs/run_missing")
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"

    def test_list_runs_and_report_endpoint(self, client):
        first = client.post("/api/experiment/pilot", json=request_payload("list-api"))
        assert first.status_code == 202
        run_id = first.json()["run_id"]
        wait_for_terminal(client, run_id)
        listing = client.get("/api/experiment")
        assert any(item["run_id"] == run_id for item in listing.json())
        report = client.get(f"/api/experiment/runs/{run_id}/report")
        assert report.status_code == 200
        assert report.json()["run_id"] == run_id
