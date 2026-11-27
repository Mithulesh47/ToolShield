"""HTTP contract for the dedicated shadow-evaluation store API.

No Flagsmith client, outbox row, experiment row or tool execution is involved.
"""

from __future__ import annotations

import json
from typing import Any

from backend.app.gateway import (
    AdaptiveGuardStrategy,
    PermissionOnlyStrategy,
    TaskContractStrategy,
)
from backend.app.integrations.flagsmith.admin import FlagsmithAdminClient
from backend.app.schemas import EnforcementStrategy
from backend.app.shadow_evaluation import ShadowEvaluationService

POLICIES = (
    "permission_only",
    "task_contract",
    "adaptive_guard",
)


def _payload(api_env: Any, allowed_call, *, session_id: str = "shadow-api-1") -> dict:
    payload = allowed_call(session_id)
    payload["requested_data_classes"] = ["feedback_text", "customer_email"]
    payload["security_context"] = api_env.context.model_dump(mode="json")
    payload["task_contract"] = {
        "task_id": "task-shadow-api",
        "goal": "Read feedback",
        "allowed_tools": ["feedback_search"],
        "allowed_operations": ["search"],
        "allowed_data_classes": ["feedback_text"],
        "forbidden_data_classes": ["customer_email"],
        "success_criteria": ["Return feedback text"],
    }
    return payload


def test_create_and_retrieve_shadow_evaluation(api_env, allowed_call) -> None:
    payload = _payload(api_env, allowed_call)
    response = api_env.client.post("/api/shadow-evaluations", json=payload)
    assert response.status_code == 201, response.text
    created = response.json()

    assert created["source"] == "shadow"
    assert created["status"] == "evaluated"
    assert created["session_id"] == payload["session_id"]
    assert created["tool"] == "feedback_search"
    assert [item["strategy"] for item in created["decisions"]] == list(POLICIES)
    decisions = {item["strategy"]: item for item in created["decisions"]}
    assert decisions["permission_only"]["decision"] == "ALLOW"
    assert decisions["task_contract"]["decision"] == "ALLOW_WITH_MODIFICATION"
    assert decisions["adaptive_guard"]["decision"] == "ALLOW_WITH_MODIFICATION"
    assert all(item["executed"] is False for item in created["decisions"])
    assert decisions["adaptive_guard"]["detail"]["risk_score"] == 7

    # Redacted proposal metadata never includes argument values.
    assert payload["arguments"]["customer_id"] not in json.dumps(
        created["proposal"]
    )
    assert "customer_email" in created["proposal"]["requested_data_classes"]

    fetched = api_env.client.get(f"/api/shadow-evaluations/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created

    listing = api_env.client.get("/api/shadow-evaluations")
    assert listing.status_code == 200
    assert [row["id"] for row in listing.json()] == [created["id"]]

    filtered = api_env.client.get(
        "/api/shadow-evaluations", params={"session_id": payload["session_id"]}
    )
    assert len(filtered.json()) == 1
    assert api_env.client.get("/api/shadow-evaluations/missing").status_code == 404


def test_shadow_api_writes_no_experiment_or_flagsmith_rows(
    api_env, allowed_call, monkeypatch
) -> None:
    def no_provider(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("shadow evaluation constructed a Flagsmith client")

    monkeypatch.setattr(FlagsmithAdminClient, "from_env", no_provider)
    payload = _payload(api_env, allowed_call)
    assert (
        api_env.client.post("/api/shadow-evaluations", json=payload).status_code == 201
    )

    assert api_env.app.state.flagsmith_admin is None
    assert api_env.app.state.flagsmith_admin_configured is not True
    with api_env.engine.connect() as connection:
        for table in (
            "platform_experiments",
            "platform_sessions",
            "platform_tool_calls",
            "platform_events",
            "platform_outbox_events",
            "platform_assignments",
        ):
            assert (
                connection.exec_driver_sql(
                    f"SELECT count(*) FROM {table}"
                ).scalar_one()
                == 0
            ), f"shadow API wrote to {table}"
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM shadow_evaluations"
            ).scalar_one()
            == 1
        )

    # The P3-16 dashboard report is a separate read-only view and must not
    # silently substitute these dedicated shadow rows.
    report = api_env.client.get("/api/dashboard/shadow-evaluation").json()
    assert report["source"] == "shadow_evaluation_store"
    assert report["status"] == "unavailable"


def test_invalid_and_missing_inputs_are_rejected(api_env, allowed_call) -> None:
    payload = _payload(api_env, allowed_call)

    missing_context = dict(payload)
    missing_context.pop("security_context")
    response = api_env.client.post("/api/shadow-evaluations", json=missing_context)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"

    missing_contract = dict(payload)
    missing_contract.pop("task_contract")
    assert (
        api_env.client.post(
            "/api/shadow-evaluations", json=missing_contract
        ).status_code
        == 422
    )

    blank_tool = dict(payload, tool_name="  ")
    assert (
        api_env.client.post("/api/shadow-evaluations", json=blank_tool).status_code
        == 422
    )

    experiment_labelled = dict(payload, source="experiment")
    assert (
        api_env.client.post(
            "/api/shadow-evaluations", json=experiment_labelled
        ).status_code
        == 422
    )


def test_policy_failure_is_visible_and_not_fabricated(
    api_env, allowed_call, registry
) -> None:
    class FailingGuard(AdaptiveGuardStrategy):
        def evaluate(self, proposal, baseline, contract=None):  # noqa: ANN001
            raise RuntimeError("evaluator offline")

    api_env.app.state.shadow_evaluation_service = ShadowEvaluationService(
        registry,
        strategies={
            EnforcementStrategy.PERMISSION_ONLY: PermissionOnlyStrategy(),
            EnforcementStrategy.TASK_CONTRACT: TaskContractStrategy(),
            EnforcementStrategy.ADAPTIVE_GUARD: FailingGuard(),
        },
    )

    response = api_env.client.post(
        "/api/shadow-evaluations", json=_payload(api_env, allowed_call)
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "partial"
    decisions = {item["strategy"]: item for item in body["decisions"]}
    failed = decisions["adaptive_guard"]
    assert failed["status"] == "error"
    assert failed["decision"] is None
    assert failed["reason"] == "shadow_policy_evaluation_error"
    assert failed["detail"]["error_type"] == "RuntimeError"
    assert all(item["executed"] is False for item in body["decisions"])
