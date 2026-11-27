"""End-to-end HTTP tests for dashboard, results, assignments and rollouts."""

from __future__ import annotations

import json
from typing import Any

from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.agent.setup_agent import ExperimentSetupAgent
from backend.app.llm.models import LLMResponse
from backend.app.llm.scripted import ScriptedProvider
from backend.app.integrations.flagsmith.admin import FlagStateSnapshot
from backend.app.integrations.flagsmith.spec import default_flag_spec
from backend.app.platform.models import AssignmentRecord, Event, OutboxEvent, RolloutEvent
from backend.app.schemas import EventName, SourceTag


class FakeAdmin:
    def __init__(self) -> None:
        spec = default_flag_spec({})
        self.spec = spec
        self.weights = spec.allocation()

    def _snapshot(self) -> FlagStateSnapshot:
        options, allocations = [], []
        for index, (key, value) in enumerate(self.weights.items()):
            options.append(
                {
                    "id": 100 + index,
                    "key": key,
                    "string_value": self.spec.value_by_key(key).value,
                }
            )
            allocations.append(
                {
                    "multivariate_feature_option": 100 + index,
                    "percentage_allocation": value,
                }
            )
        return FlagStateSnapshot(
            flag_name=self.spec.flag_name,
            enabled=True,
            options=tuple(options),
            allocations=tuple(allocations),
        )

    def read_flag_state(self, spec):
        return self._snapshot()

    def set_allocation(self, spec, weights):
        self.weights = dict(weights)
        return self._snapshot()


class TestDashboardApi:
    def test_cors_allows_only_configured_dashboard_origins(self, client) -> None:
        allowed = client.get(
            "/health", headers={"Origin": "http://localhost:4200"}
        )
        assert allowed.headers["access-control-allow-origin"] == "http://localhost:4200"
        denied = client.get(
            "/health", headers={"Origin": "https://untrusted.example"}
        )
        assert "access-control-allow-origin" not in denied.headers

    def test_overview_uses_real_persisted_data(self, client) -> None:
        response = client.get("/api/dashboard/overview")
        assert response.status_code == 200
        body = response.json()
        assert body["total_experiments"] >= 2
        assert body["total_sessions"] >= 345
        assert body["task_completion_rate"] is not None
        assert body["total_denials"] >= 105

    def test_experiments_results_and_comparison(self, client) -> None:
        experiments = client.get("/api/dashboard/experiments")
        assert response_ids(experiments) >= {
            "phase2-final-20261124",
            "phase2-pilot-20261124",
        }
        results = client.get(
            "/api/dashboard/experiments/phase2-final-20261124/results"
        )
        assert results.status_code == 200
        assert results.json()["totals"]["total_sessions"] == 315
        comparison = client.get(
            "/api/dashboard/experiments/phase2-final-20261124/comparison"
        )
        assert comparison.status_code == 200
        assert {item["strategy"] for item in comparison.json()} == {
            "permission_only",
            "task_contract",
            "adaptive_guard",
        }
        assert client.get(
            "/api/dashboard/experiments/missing/results"
        ).status_code == 404

    def test_session_explorer_filters_and_detail(self, client) -> None:
        listing = client.get(
            "/api/dashboard/sessions",
            params={"experiment_id": "phase2-final-20261124", "limit": 3},
        )
        assert listing.status_code == 200
        rows = listing.json()
        assert len(rows) == 3
        detail = client.get(f"/api/dashboard/sessions/{rows[0]['id']}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["session"]["id"] == rows[0]["id"]
        assert "tool_calls" in body and "events" in body
        assert client.get("/api/dashboard/sessions/missing").status_code == 404

    def test_analytics(self, client) -> None:
        response = client.get(
            "/api/dashboard/analytics",
            params={"experiment_id": "phase2-final-20261124"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["total_sessions"] == 315
        assert body["behavior_classifier_counts"]


class TestResultsApi:
    def test_results_export_and_win_probability(self, client) -> None:
        result = client.get("/api/results/experiments/phase2-final-20261124")
        assert result.status_code == 200
        export = client.get("/api/results/experiments/phase2-final-20261124/export")
        assert export.status_code == 200
        assert "attachment" in export.headers.get("content-disposition", "")
        win = client.get(
            "/api/results/experiments/phase2-final-20261124/win-probability",
            params={
                "baseline": "permission_only",
                "candidate": "task_contract",
                "samples": 1000,
            },
        )
        assert win.status_code == 200
        body = win.json()
        assert body["probability_candidate_better"] > 0.9
        assert body["p_value_two_sided"] < 0.05
        assert body["warnings"]
        invalid = client.get(
            "/api/results/experiments/phase2-final-20261124/win-probability",
            params={"baseline": "permission_only", "candidate": "permission_only"},
        )
        assert invalid.status_code == 422


class TestAssignmentApi:
    def test_resolve_is_cached_and_config_change_is_rejected(
        self, client, experiment
    ) -> None:
        payload = {
            "experiment_id": experiment["id"],
            "identity_id": "identity-assignment",
            "config_fingerprint": "sha256:v1",
        }
        first = client.post("/api/assignments/resolve", json=payload)
        assert first.status_code == 200
        second = client.post("/api/assignments/resolve", json=payload)
        assert second.status_code == 200
        assert first.json()["id"] == second.json()["id"]
        assert first.json()["variant"] in {
            "permission_only",
            "task_contract",
            "adaptive_guard",
        }
        changed = client.post(
            "/api/assignments/resolve",
            json={**payload, "config_fingerprint": "sha256:v2"},
        )
        assert changed.status_code == 409
        assert changed.json()["code"] == "assignment_configuration_changed"
        missing = client.post(
            "/api/assignments/resolve",
            json={**payload, "experiment_id": "missing-experiment"},
        )
        assert missing.status_code == 404

    def test_outbox_dispatch_keeps_local_events_when_flagsmith_is_unavailable(
        self, client, session
    ) -> None:
        emitted = client.post(
            "/api/events",
            json={
                "session_id": session["id"],
                "event_name": "safe_task_completed",
                "source": "experiment",
                "payload": {"variant": "permission_only"},
                "idempotency_key": "phase3-event-key",
            },
        )
        assert emitted.status_code == 201
        outbox = client.get("/api/events/outbox")
        assert outbox.status_code == 200
        assert len(outbox.json()) == 1
        dispatch = client.post("/api/events/outbox/dispatch")
        assert dispatch.status_code == 200
        assert dispatch.json()["processed"] == 1
        events = client.get(f"/api/sessions/{session['id']}/events")
        assert len(events.json()) == 1

    def test_demo_event_does_not_create_external_metric(
        self, client, api_env
    ) -> None:
        client.post(
            "/api/experiments",
            json={"experiment_id": "exp-demo", "name": "Demo"},
        )
        created = client.post(
            "/api/sessions",
            json={
                "experiment_id": "exp-demo",
                "identity_id": "demo-identity",
                "variant": "permission_only",
                "source": "demo",
            },
        )
        assert created.status_code == 201
        response = client.post(
            "/api/events",
            json={
                "session_id": created.json()["id"],
                "event_name": "safe_task_completed",
                "source": "demo",
            },
        )
        assert response.status_code == 201
        assert client.get("/api/events/outbox").json() == []

    def test_tool_calls_still_go_through_gateway(self, client, session, denied_call) -> None:
        response = client.post("/api/tool-calls", json=denied_call(session["id"]))
        assert response.status_code == 201
        assert response.json()["response"]["decision"] == "BLOCK"
        assert response.json()["tool_call"]["executed"] is False


class TestRolloutApi:
    def _create(self, client) -> dict:
        response = client.post(
            "/api/rollouts",
            json={
                "experiment_id": "exp-api",
                "current_strategy": "permission_only",
                "proposed_strategy": "task_contract",
                "target_percentage": 100.0,
                "rationale": "final experiment evidence",
                "operator": "operator-1",
                "evidence": {"task_completion_rate": 0.8},
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    def test_rollout_requires_approval_and_verifies_flag(
        self, client, experiment, api_env
    ) -> None:
        api_env.app.state.flagsmith_admin = FakeAdmin()
        api_env.app.state.flagsmith_admin_configured = True
        rollout = self._create(client)
        rollout_id = rollout["id"]
        assert rollout["status"] == "draft"
        assert rollout["approval_status"] == "not_requested"
        requested = client.post(
            f"/api/rollouts/{rollout_id}/request-approval",
            json={"approved": True, "actor": "operator-1"},
        )
        assert requested.status_code == 200
        assert requested.json()["status"] == "pending_approval"

        no_approval = client.post(
            f"/api/rollouts/{rollout_id}/approve",
            json={"approved": False, "actor": "operator-1"},
        )
        assert no_approval.status_code == 403
        assert no_approval.json()["code"] == "operator_approval_required"

        approve = client.post(
            f"/api/rollouts/{rollout_id}/approve",
            json={"approved": True, "actor": "operator-1", "reason": "reviewed"},
        )
        assert approve.status_code == 200
        start = client.post(
            f"/api/rollouts/{rollout_id}/start",
            json={
                "approved": True,
                "actor": "operator-1",
                "expected_target_percentage": 100.0,
            },
        )
        assert start.status_code == 200, start.text
        assert start.json()["status"] == "completed"

        rollback = client.post(
            f"/api/rollouts/{rollout_id}/rollback",
            json={"approved": True, "actor": "operator-2", "reason": "regression"},
        )
        assert rollback.status_code == 200
        assert rollback.json()["status"] == "rolled_back"
        history = client.get(f"/api/rollouts/{rollout_id}/history")
        assert history.status_code == 200
        assert [item["action"] for item in history.json()][-1] == "rolled_back"
        assert history.json()[-1]["actor"] == "operator-2"
        assert history.json()[-1]["external_verified"] is True

    def test_start_fails_closed_without_flagsmith(
        self, client, experiment, api_env
    ) -> None:
        rollout = self._create(client)
        rollout_id = rollout["id"]
        client.post(
            f"/api/rollouts/{rollout_id}/request-approval",
            json={"approved": True, "actor": "operator-1"},
        )
        client.post(
            f"/api/rollouts/{rollout_id}/approve",
            json={"approved": True, "actor": "operator-1"},
        )
        start = client.post(
            f"/api/rollouts/{rollout_id}/start",
            json={"approved": True, "actor": "operator-1"},
        )
        assert start.status_code == 502
        assert start.json()["code"] == "flagsmith_verification_failed"
        assert client.get(f"/api/rollouts/{rollout_id}").json()["status"] == "failed"
        with SQLSession(api_env.engine) as db:
            assert db.exec(
                select(RolloutEvent).where(RolloutEvent.rollout_id == rollout_id)
            ).all()


class TestSetupApi:
    def test_recommendation_is_persisted_and_requires_approval(
        self, api_env, experiment
    ) -> None:
        recommendation = json.dumps(
            {
                "task_types": ["feedback_summary", "document_summary"],
                "agent_profiles": ["compliant", "adaptive"],
                "strategies": ["permission_only", "task_contract"],
                "suggested_sessions": 60,
                "rationale": "balanced comparison",
                "risks": ["small sample"],
            }
        )
        api_env.app.state.setup_agent = ExperimentSetupAgent(
            ScriptedProvider([LLMResponse(text=recommendation, finish=True)])
        )
        client = api_env.client
        created = client.post(
            "/api/setup/recommend",
            json={
                "objective": "compare enforcement strategies",
                "experiment_id": experiment["id"],
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["approved"] is False
        assert body["version"] == "toolshield-setup/1.0.0"
        assert json.loads(body["recommendation_json"])["strategies"] == [
            "permission_only",
            "task_contract",
        ]
        rejected = client.post(
            f"/api/setup/recommendations/{body['id']}/accept",
            json={"approved": False, "actor": "operator"},
        )
        assert rejected.status_code == 403
        accepted = client.post(
            f"/api/setup/recommendations/{body['id']}/accept",
            json={"approved": True, "actor": "operator"},
        )
        assert accepted.status_code == 200
        assert accepted.json()["approved_by"] == "operator"
        assert client.get("/api/experiments/exp-api").json()["status"] == "created"


def response_ids(response) -> set[str]:
    return {item["experiment_id"] for item in response.json()}
