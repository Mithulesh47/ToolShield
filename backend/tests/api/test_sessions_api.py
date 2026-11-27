"""Session creation, retrieval and filtering through the API."""

from __future__ import annotations

from datetime import datetime


def _create_session(client, *, experiment_id="exp-api", identity_id="id", variant="permission_only", source="experiment"):
    return client.post(
        "/api/sessions",
        json={
            "experiment_id": experiment_id,
            "identity_id": identity_id,
            "variant": variant,
            "source": source,
        },
    )


def test_create_and_get_session(client, experiment) -> None:
    created = _create_session(client)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["experiment_id"] == "exp-api"
    assert body["identity_id"] == "id"
    assert body["variant"] == "permission_only"
    assert body["source"] == "experiment"
    assert body["status"] == "created"
    assert body["completed_at"] is None
    assert datetime.fromisoformat(body["started_at"]).tzinfo is not None

    fetched = client.get(f"/api/sessions/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == body


def test_create_session_requires_existing_experiment(client) -> None:
    response = _create_session(client, experiment_id="missing")
    assert response.status_code == 404
    assert response.json()["code"] == "experiment_not_found"


def test_invalid_source_is_rejected(client, experiment) -> None:
    response = _create_session(client, source="bogus")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert any(item["loc"] == ["body", "source"] for item in body["errors"])


def test_invalid_variant_is_rejected(client, experiment) -> None:
    response = _create_session(client, variant="bogus")
    assert response.status_code == 422


def test_extra_field_is_rejected(client, experiment) -> None:
    response = client.post(
        "/api/sessions",
        json={
            "experiment_id": "exp-api",
            "identity_id": "id",
            "variant": "permission_only",
            "source": "experiment",
            "unexpected": True,
        },
    )
    assert response.status_code == 422


def test_missing_session_returns_consistent_error(client) -> None:
    response = client.get("/api/sessions/missing")
    assert response.status_code == 404
    assert response.json() == {
        "detail": "session not found: missing",
        "code": "session_not_found",
    }


def test_list_filters(client, experiment) -> None:
    first = _create_session(client).json()
    second = _create_session(
        client, identity_id="other", variant="adaptive_guard", source="demo"
    ).json()

    assert {item["id"] for item in client.get("/api/sessions").json()} == {
        first["id"],
        second["id"],
    }
    assert [
        item["id"]
        for item in client.get("/api/sessions", params={"source": "demo"}).json()
    ] == [second["id"]]
    assert [
        item["id"]
        for item in client.get(
            "/api/sessions", params={"identity_id": "other"}
        ).json()
    ] == [second["id"]]
    assert [
        item["id"]
        for item in client.get(
            "/api/sessions", params={"variant": "adaptive_guard"}
        ).json()
    ] == [second["id"]]
    assert client.get(
        "/api/sessions", params={"experiment_id": "missing"}
    ).json() == []


def test_status_filter(client, session) -> None:
    emitted = client.post(
        "/api/events",
        json={
            "session_id": session["id"],
            "event_name": "safe_task_completed",
            "source": "experiment",
            "payload": {},
        },
    )
    assert emitted.status_code == 201, emitted.text
    response = client.get("/api/sessions", params={"status": "completed"})
    assert [item["id"] for item in response.json()] == [session["id"]]


def test_invalid_filter_value_is_rejected(client) -> None:
    response = client.get("/api/sessions", params={"source": "unknown"})
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
