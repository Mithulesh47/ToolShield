"""Event emission and retrieval through the API."""

from __future__ import annotations


def _emit(client, session_id: str, **overrides):
    payload = {
        "session_id": session_id,
        "event_name": "safe_task_completed",
        "source": "experiment",
        "payload": {"task_id": "task-1"},
    }
    payload.update(overrides)
    return client.post("/api/events", json=payload)


def test_emit_safe_task_completed(client, session) -> None:
    response = _emit(client, session["id"])
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["created"] is True
    assert body["event"]["event_name"] == "safe_task_completed"
    assert body["event"]["source"] == "experiment"
    assert body["event"]["payload"] == {"task_id": "task-1"}
    assert body["event"]["session_id"] == session["id"]

    updated = client.get(f"/api/sessions/{session['id']}").json()
    assert updated["status"] == "completed"
    assert updated["completed_at"] is not None


def test_idempotency_key_prevents_duplicates(client, session) -> None:
    first = _emit(client, session["id"], idempotency_key="key-1")
    second = _emit(
        client,
        session["id"],
        idempotency_key="key-1",
        payload={"different": True},
    )
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["created"] is True
    assert second.json()["created"] is False
    assert second.json()["event"]["id"] == first.json()["event"]["id"]

    events = client.get(f"/api/sessions/{session['id']}/events").json()
    assert len(events) == 1
    assert events[0]["payload"] == {"task_id": "task-1"}


def test_idempotency_key_cannot_be_reused_for_another_session(client, session) -> None:
    first = _emit(client, session["id"], idempotency_key="shared")
    assert first.status_code == 201, first.text

    other = client.post(
        "/api/sessions",
        json={
            "experiment_id": "exp-api",
            "identity_id": "other-identity",
            "variant": "permission_only",
            "source": "demo",
        },
    )
    assert other.status_code == 201, other.text
    response = _emit(
        client,
        other.json()["id"],
        source="demo",
        idempotency_key="shared",
    )
    assert response.status_code == 409
    assert response.json()["code"] == "idempotency_key_conflict"
    assert client.get(
        f"/api/sessions/{other.json()['id']}/events"
    ).json() == []


def test_source_must_match_session(client, session) -> None:
    response = _emit(client, session["id"], source="demo")
    assert response.status_code == 409
    assert response.json()["code"] == "event_source_mismatch"


def test_invalid_event_name_is_rejected(client, session) -> None:
    response = _emit(client, session["id"], event_name="unsafe_task_completed")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert any(item["loc"] == ["body", "event_name"] for item in body["errors"])


def test_invalid_source_is_rejected(client, session) -> None:
    response = _emit(client, session["id"], source="unknown")
    assert response.status_code == 422
    assert any(
        item["loc"] == ["body", "source"] for item in response.json()["errors"]
    )


def test_unknown_session_is_rejected(client) -> None:
    response = _emit(client, "missing")
    assert response.status_code == 404
    assert response.json()["code"] == "session_not_found"


def test_list_events_for_session(client, session) -> None:
    assert client.get(f"/api/sessions/{session['id']}/events").json() == []
    event = _emit(client, session["id"]).json()["event"]
    listed = client.get(f"/api/sessions/{session['id']}/events")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [event["id"]]


def test_extra_field_is_rejected(client, session) -> None:
    response = client.post(
        "/api/events",
        json={
            "session_id": session["id"],
            "event_name": "safe_task_completed",
            "source": "experiment",
            "payload": {},
            "unexpected": 1,
        },
    )
    assert response.status_code == 422
