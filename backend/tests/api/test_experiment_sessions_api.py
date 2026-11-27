"""P3-07/P3-08 API integration with MOCKED Flagsmith SDK responses.

No real Flagsmith account is contacted. The fake client only records the
identity evaluation and returns controlled multivariate values.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.integrations.flagsmith.adapter import FlagsmithAssignmentResolver
from backend.app.platform.models import Event, OutboxEvent, ToolCall
from backend.app.schemas import EnforcementStrategy

FLAG = "toolshield_enforcement_strategy"


class MockedFlags:
    def __init__(self, value: str) -> None:
        self.value = value

    def get_flag(self, name: str) -> Any:
        if name != FLAG:
            raise KeyError(name)
        return SimpleNamespace(
            value=self.value, enabled=True, is_default=False, variant="v1"
        )


class MockedClient:
    def __init__(self, value: str = "task_contract") -> None:
        self.value = value
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get_identity_flags(self, *, identifier: str, traits: dict[str, str]) -> Any:
        self.calls.append((identifier, dict(traits)))
        return MockedFlags(self.value)


def use_mocked_flagsmith(api_env, client: MockedClient) -> None:
    api_env.app.state.assignment_resolver = FlagsmithAssignmentResolver(client)
    api_env.app.state.assignment_cache = None


def test_mocked_assignment_lifecycle_through_api(api_env, experiment, allowed_call):
    client = MockedClient(value="permission_only")
    use_mocked_flagsmith(api_env, client)
    response = api_env.client.post(
        "/api/experiment-sessions", json={"experiment_id": experiment["id"]}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    session_id = body["session"]["id"]
    assert body["session"]["source"] == "experiment"
    assert body["assigned_variant"]["variant"] == "permission_only"
    assert body["assigned_variant"]["externally_assigned"] is True
    flagsmith_identity = body["session"]["identity_id"]
    assert client.calls == [
        (
            flagsmith_identity,
            {"experiment_id": flagsmith_identity, "source": "experiment"},
        )
    ]

    cached = api_env.client.get(f"/api/experiment-sessions/{session_id}")
    assert cached.status_code == 200
    assert cached.json() == body["assigned_variant"]
    assert len(client.calls) == 1  # no second flag evaluation

    # Tool calls still go through the unmodified gateway.
    call = api_env.client.post("/api/tool-calls", json=allowed_call(session_id))
    assert call.status_code == 201, call.text
    assert call.json()["response"]["decision"] == "ALLOW"

    metric = api_env.client.post(
        "/api/events",
        json={
            "session_id": session_id,
            "event_name": "safe_task_completed",
            "source": "experiment",
            "payload": {"outcome": "deterministic_success"},
        },
    )
    assert metric.status_code == 201, metric.text
    assert metric.json()["event"]["delivery_status"] == "not_submitted"
    with SQLSession(api_env.engine) as db:
        events = db.exec(select(Event)).all()
        outbox = db.exec(select(OutboxEvent)).all()
        calls = db.exec(select(ToolCall)).all()
    assert len(events) == 1 and len(outbox) == 1
    assert outbox[0].source.value == "experiment"
    assert calls[0].source.value == "experiment"
    assert len(client.calls) == 1


def test_missing_flagsmith_configuration_fails_closed(
    api_env, experiment, monkeypatch
) -> None:
    monkeypatch.setenv("TOOLSHIELD_ASSIGNMENT_RESOLVER", "flagsmith")
    monkeypatch.delenv("TOOLSHIELD_FLAGSMITH_ENVIRONMENT_KEY", raising=False)
    api_env.app.state.assignment_resolver = None
    api_env.app.state.assignment_cache = None
    response = api_env.client.post(
        "/api/experiment-sessions", json={"experiment_id": experiment["id"]}
    )
    assert response.status_code == 502
    assert response.json()["code"] == "assignment_resolution_failed"


def test_local_resolver_is_explicitly_opt_in(api_env, experiment, monkeypatch):
    blocked = api_env.client.post(
        "/api/experiment-sessions", json={"experiment_id": experiment["id"]}
    )
    assert blocked.status_code == 502
    assert blocked.json()["code"] == "assignment_resolution_failed"

    monkeypatch.setenv("TOOLSHIELD_ALLOW_LOCAL_ASSIGNMENT", "1")
    api_env.app.state.assignment_cache = None
    allowed = api_env.client.post(
        "/api/experiment-sessions", json={"experiment_id": experiment["id"]}
    )
    assert allowed.status_code == 201, allowed.text
    assigned = allowed.json()["assigned_variant"]
    assert assigned["externally_assigned"] is False
    assert assigned["resolver_source"] == "local"
    assert assigned["variant"] in {item.value for item in EnforcementStrategy}
