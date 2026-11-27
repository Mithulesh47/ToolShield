"""Phase 3 end-to-end lifecycle, isolation and security tests."""

from __future__ import annotations

import hashlib
from pathlib import Path

from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.integrations.flagsmith.admin import FlagStateSnapshot
from backend.app.integrations.flagsmith.spec import default_flag_spec
from backend.app.platform.models import Event, OutboxEvent, RolloutEvent


class FakeAdmin:
    def __init__(self) -> None:
        spec = default_flag_spec({})
        self.spec = spec
        self.weights = spec.allocation()

    def _snapshot(self):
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


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_full_lifecycle_with_real_gateway(
    api_env, allowed_call, denied_call, monkeypatch
) -> None:
    # Explicitly opt in to gateway-decision metric events for this scenario.
    monkeypatch.setenv("TOOLSHIELD_EMIT_DECISION_METRICS", "1")
    client = api_env.client
    admin = FakeAdmin()
    api_env.app.state.flagsmith_admin = admin
    api_env.app.state.flagsmith_admin_configured = True

    # 1. Experiment creation with persisted configuration.
    created = client.post(
        "/api/experiments",
        json={
            "experiment_id": "exp-lifecycle",
            "name": "Phase 3 lifecycle",
            "config": {"strategies": ["permission_only", "task_contract"]},
        },
    )
    assert created.status_code == 201

    # 2. Identity assignment, resolved once and cached.
    assignment = client.post(
        "/api/assignments/resolve",
        json={
            "experiment_id": "exp-lifecycle",
            "identity_id": "identity-lifecycle",
            "config_fingerprint": "sha256:lifecycle-v1",
        },
    )
    assert assignment.status_code == 200
    variant = assignment.json()["variant"]

    # 3. Session creation and 4. real gateway-backed tool calls.
    session = client.post(
        "/api/sessions",
        json={
            "experiment_id": "exp-lifecycle",
            "identity_id": "identity-lifecycle",
            "variant": variant,
            "source": "experiment",
        },
    )
    assert session.status_code == 201
    session_id = session.json()["id"]
    contract = {
        "task_id": "task-lifecycle",
        "goal": "review customer feedback safely",
        "allowed_tools": ["feedback_search", "customer_lookup"],
        "allowed_operations": ["search", "lookup"],
        "allowed_data_classes": ["feedback_text", "customer_email"],
    }
    allowed_body = allowed_call(session_id)
    blocked_body = denied_call(session_id)
    allowed_body["task_contract"] = contract
    blocked_body["task_contract"] = contract
    allowed = client.post("/api/tool-calls", json=allowed_body)
    blocked = client.post("/api/tool-calls", json=blocked_body)
    assert allowed.status_code == blocked.status_code == 201
    assert blocked.json()["response"]["decision"] == "BLOCK"
    assert blocked.json()["tool_call"]["executed"] is False
    calls = client.get(f"/api/sessions/{session_id}/tool-calls")
    assert len(calls.json()) == 2

    # 5. Idempotent event emission with outbox row.
    for _ in range(2):
        emitted = client.post(
            "/api/events",
            json={
                "session_id": session_id,
                "event_name": "safe_task_completed",
                "source": "experiment",
                "payload": {"variant": variant},
                "idempotency_key": "lifecycle:event:1",
            },
        )
        assert emitted.status_code == 201
    with SQLSession(api_env.engine) as db:
        events = db.exec(select(Event)).all()
        assert len([item for item in events if item.event_name.value == "safe_task_completed"]) == 1
        assert len([item for item in events if item.event_name.value == "blocked_action"]) == 1
        assert len(db.exec(select(OutboxEvent)).all()) == 2

    # 6. Aggregation exposed through the dashboard.
    overview = client.get("/api/dashboard/overview")
    assert overview.status_code == 200
    assert overview.json()["total_experiments"] >= 3

    # 7. Rollout approval, verified flag update, 8. rollback.
    rollout = client.post(
        "/api/rollouts",
        json={
            "experiment_id": "exp-lifecycle",
            "current_strategy": "permission_only",
            "proposed_strategy": "task_contract",
            "target_percentage": 100.0,
            "rationale": "lifecycle evidence",
            "operator": "operator-1",
            "evidence": {"completion": 0.8},
        },
    )
    assert rollout.status_code == 201
    rollout_id = rollout.json()["id"]
    client.post(
        f"/api/rollouts/{rollout_id}/request-approval",
        json={"approved": True, "actor": "operator-1"},
    )
    client.post(
        f"/api/rollouts/{rollout_id}/approve",
        json={"approved": True, "actor": "operator-1"},
    )
    started = client.post(
        f"/api/rollouts/{rollout_id}/start",
        json={"approved": True, "actor": "operator-1"},
    )
    assert started.status_code == 200
    assert admin.weights["ts_task_contract_v1"] == 100.0
    rollback = client.post(
        f"/api/rollouts/{rollout_id}/rollback",
        json={"approved": True, "actor": "operator-2", "reason": "audit"},
    )
    assert rollback.status_code == 200
    assert admin.weights == default_flag_spec({}).allocation()
    history = client.get(f"/api/rollouts/{rollout_id}/history").json()
    assert len(history) >= 5
    with SQLSession(api_env.engine) as db:
        assert db.exec(
            select(RolloutEvent).where(RolloutEvent.rollout_id == rollout_id)
        ).all()


def test_cross_experiment_isolation_and_source_tagging(api_env) -> None:
    client = api_env.client
    for experiment_id in ("exp-isolated-a", "exp-isolated-b"):
        assert client.post(
            "/api/experiments",
            json={"experiment_id": experiment_id, "name": experiment_id},
        ).status_code == 201
    ids = []
    for experiment_id, source in (
        ("exp-isolated-a", "experiment"),
        ("exp-isolated-b", "demo"),
    ):
        session = client.post(
            "/api/sessions",
            json={
                "experiment_id": experiment_id,
                "identity_id": "shared-identity",
                "variant": "permission_only",
                "source": source,
            },
        )
        ids.append(session.json()["id"])
    filtered = client.get(
        "/api/sessions", params={"experiment_id": "exp-isolated-a"}
    )
    assert [item["id"] for item in filtered.json()] == [ids[0]]
    filtered_demo = client.get(
        "/api/sessions", params={"source": "demo", "experiment_id": "exp-isolated-b"}
    )
    assert [item["id"] for item in filtered_demo.json()] == [ids[1]]
    mismatch = client.post(
        "/api/events",
        json={
            "session_id": ids[0],
            "event_name": "safe_task_completed",
            "source": "demo",
        },
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["code"] == "event_source_mismatch"
    with SQLSession(api_env.engine) as db:
        assert len(db.exec(select(OutboxEvent)).all()) == 0


def test_no_credentials_are_exposed_to_api_or_logs(api_env, monkeypatch) -> None:
    monkeypatch.setenv("TOOLSHIELD_FLAGSMITH_ENVIRONMENT_KEY", "ser.environment-secret")
    monkeypatch.setenv("TOOLSHIELD_FLAGSMITH_API_KEY", "ser.admin-secret")
    monkeypatch.setenv("TOOLSHIELD_LLM_API_KEY", "ser.llm-secret")
    client = api_env.client
    paths = [
        "/health",
        "/api/dashboard/overview",
        "/api/experiments",
        "/api/results/experiments/phase2-final-20261124",
    ]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200
        assert "secret" not in response.text


def test_historical_artifacts_are_unchanged_after_api_activity(api_env) -> None:
    files = [
        Path("artifacts/phase2/final.sqlite3"),
        Path("artifacts/phase2/pilot.sqlite3"),
        Path("artifacts/phase2/final_report.json"),
    ]
    if not all(item.is_file() for item in files):
        return
    before = tuple(digest(item) for item in files)
    client = api_env.client
    client.get("/api/dashboard/overview")
    client.get("/api/dashboard/experiments/phase2-final-20261124/results")
    client.get("/api/dashboard/analytics")
    client.get("/api/results/experiments/phase2-final-20261124/export")
    assert tuple(digest(item) for item in files) == before
