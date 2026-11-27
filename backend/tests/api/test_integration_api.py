"""End-to-end platform lifecycle using the real gateway and real SQLite."""

from __future__ import annotations

from sqlmodel import select

from backend.app.platform.database import get_session
from backend.app.platform.models import Event, SessionRecord, ToolCall


def test_session_to_persistence_lifecycle(client, api_env, allowed_call, denied_call) -> None:
    # 1. Experiment creation
    experiment = client.post(
        "/api/experiments", json={"experiment_id": "exp-e2e", "name": "E2E"}
    )
    assert experiment.status_code == 201, experiment.text

    # 2. Session creation with an explicit source
    created = client.post(
        "/api/sessions",
        json={
            "experiment_id": "exp-e2e",
            "identity_id": "identity-e2e",
            "variant": "permission_only",
            "source": "experiment",
        },
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]

    # 3. Tool calls evaluated by the real, unmodified enforcement gateway
    allowed = client.post("/api/tool-calls", json=allowed_call(session_id))
    blocked = client.post("/api/tool-calls", json=denied_call(session_id))
    assert allowed.status_code == 201, allowed.text
    assert blocked.status_code == 201, blocked.text
    assert allowed.json()["response"]["decision"] == "ALLOW"
    assert allowed.json()["response"]["executed"] is True
    assert blocked.json()["response"]["decision"] == "BLOCK"
    assert blocked.json()["response"]["executed"] is False
    assert blocked.json()["response"]["returned_data"] == []

    # 4. Event emission
    emitted = client.post(
        "/api/events",
        json={
            "session_id": session_id,
            "event_name": "safe_task_completed",
            "source": "experiment",
            "payload": {"task_id": "task-e2e"},
            "idempotency_key": "e2e-key",
        },
    )
    assert emitted.status_code == 201, emitted.text
    assert emitted.json()["created"] is True

    # 5. Retrieval through the API
    session_response = client.get(f"/api/sessions/{session_id}")
    calls_response = client.get(f"/api/sessions/{session_id}/tool-calls")
    events_response = client.get(f"/api/sessions/{session_id}/events")
    assert session_response.json()["status"] == "completed"
    assert len(calls_response.json()) == 2
    assert [item["event_name"] for item in events_response.json()] == [
        "safe_task_completed"
    ]

    # 6. Direct persistence verification
    with get_session(api_env.engine) as db:
        stored_session = db.get(SessionRecord, session_id)
        assert stored_session is not None
        assert stored_session.experiment_id == "exp-e2e"
        assert stored_session.source.value == "experiment"
        assert stored_session.status.value == "completed"

        stored_calls = db.exec(
            select(ToolCall).where(ToolCall.session_id == session_id)
        ).all()
        assert {item.decision.value for item in stored_calls} == {"ALLOW", "BLOCK"}
        assert all(item.normalized_args_hash.startswith("sha256:") for item in stored_calls)
        assert sum(item.executed for item in stored_calls) == 1

        stored_events = db.exec(
            select(Event).where(Event.session_id == session_id)
        ).all()
        assert len(stored_events) == 1
        assert stored_events[0].event_name.value == "safe_task_completed"
        assert stored_events[0].source.value == "experiment"

    # 7. Denial aggregation from actual gateway decisions
    session_denials = client.get(f"/api/sessions/{session_id}/denials").json()
    experiment_denials = client.get(
        "/api/experiments/exp-e2e/denials"
    ).json()
    assert len(session_denials["d_baseline"]) == 1
    assert len(experiment_denials["d_baseline"]) == 1
    assert session_denials["denied_routes"] == experiment_denials["denied_routes"]
