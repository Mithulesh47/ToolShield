"""Health and application wiring tests."""

from __future__ import annotations

from backend.app.platform.database import SCHEMA_VERSION


def test_health_returns_ok(client) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["schema_version"] == SCHEMA_VERSION


def test_unknown_route_uses_consistent_error_shape(client) -> None:
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_routes_are_registered(client) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    for path in (
        "/api/experiments",
        "/api/sessions",
        "/api/sessions/{session_id}",
        "/api/tool-calls",
        "/api/tool-calls/{tool_call_id}",
        "/api/sessions/{session_id}/tool-calls",
        "/api/events",
        "/api/sessions/{session_id}/events",
        "/health",
    ):
        assert path in paths
