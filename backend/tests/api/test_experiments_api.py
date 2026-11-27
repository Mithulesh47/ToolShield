"""Experiment metadata endpoints."""

from __future__ import annotations


def test_create_get_and_list(client) -> None:
    created = client.post(
        "/api/experiments",
        json={"experiment_id": "exp-1", "name": "Experiment", "description": "desc"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["description"] == "desc"

    fetched = client.get("/api/experiments/exp-1")
    assert fetched.status_code == 200
    assert fetched.json() == created.json()
    assert [item["id"] for item in client.get("/api/experiments").json()] == ["exp-1"]

    missing = client.get("/api/experiments/missing")
    assert missing.status_code == 404
    assert missing.json()["code"] == "experiment_not_found"


def test_duplicate_experiment_is_rejected(client, experiment) -> None:
    response = client.post(
        "/api/experiments", json={"experiment_id": "exp-api", "name": "Duplicate"}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "experiment_exists"


def test_invalid_payload_is_rejected(client) -> None:
    response = client.post("/api/experiments", json={"experiment_id": "", "name": "x"})
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
