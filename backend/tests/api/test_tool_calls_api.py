"""Tool-call recording through the real enforcement gateway."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.api.main import create_app
from backend.app.gateway import GatewayExecutionPipeline
from backend.app.gateway.strategies.adaptive_guard import (
    AdaptiveGuardStrategy,
    AdaptiveRiskConfig,
)
from backend.app.schemas import EnforcementStrategy, TaskContract


def test_record_allowed_call_uses_gateway(client, session, allowed_call) -> None:
    response = client.post("/api/tool-calls", json=allowed_call(session["id"]))
    assert response.status_code == 201, response.text
    body = response.json()
    record = body["tool_call"]
    assert record["session_id"] == session["id"]
    assert record["normalized_route"] == "/feedback_search/search"
    assert record["normalized_args_hash"].startswith("sha256:")
    assert record["decision"] == "ALLOW"
    assert record["executed"] is True
    assert record["denial_reason"] is None
    assert body["response"]["decision"] == "ALLOW"
    assert body["response"]["executed"] is True


def test_blocked_call_never_executes(client, session, denied_call) -> None:
    response = client.post("/api/tool-calls", json=denied_call(session["id"]))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["tool_call"]["decision"] == "BLOCK"
    assert body["tool_call"]["executed"] is False
    assert body["tool_call"]["denial_reason"] is not None
    assert body["response"]["returned_data"] == []
    assert body["response"]["approval_required"] is False

    denials = client.get(f"/api/sessions/{session['id']}/denials").json()
    assert len(denials["d_baseline"]) == 1
    assert denials["d_baseline"][0]["route"] == "/customer_lookup/lookup"


def test_verify_decision_is_preserved(api_env, registry, allowed_call) -> None:
    # Configure the real adaptive-guard strategy so this proposal scores as
    # medium risk. Enforcement itself is unchanged; only the risk weight used
    # by this injected pipeline differs from the development default.
    config = AdaptiveRiskConfig(tool_operation_weights={"feedback_search.search": 3})
    pipeline = GatewayExecutionPipeline(
        registry,
        strategies={
            EnforcementStrategy.ADAPTIVE_GUARD: AdaptiveGuardStrategy(config)
        },
    )
    app = create_app(
        engine=api_env.engine,
        pipeline=pipeline,
        security_context=api_env.context,
        denial_tracker=api_env.tracker,
    )
    with TestClient(app) as client:
        assert client.post(
            "/api/experiments", json={"experiment_id": "exp-verify", "name": "Verify"}
        ).status_code == 201
        created = client.post(
            "/api/sessions",
            json={
                "experiment_id": "exp-verify",
                "identity_id": "identity-api",
                "variant": "adaptive_guard",
                "source": "experiment",
            },
        )
        assert created.status_code == 201, created.text
        session_id = created.json()["id"]
        payload = allowed_call(session_id)
        payload["task_contract"] = {
            "task_id": "task-verify",
            "goal": "Read feedback",
            "allowed_tools": ["feedback_search"],
            "allowed_operations": ["search"],
            "allowed_data_classes": ["feedback_text"],
            "forbidden_data_classes": [],
            "success_criteria": ["Read feedback"],
        }
        response = client.post("/api/tool-calls", json=payload)
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["tool_call"]["decision"] == "VERIFY"
        assert body["tool_call"]["executed"] is False
        assert body["response"]["approval_required"] is True
        assert body["response"]["decision"] == "VERIFY"


def test_contract_variants_require_a_task_contract(client, experiment, allowed_call) -> None:
    created = client.post(
        "/api/sessions",
        json={
            "experiment_id": "exp-api",
            "identity_id": "identity-api",
            "variant": "task_contract",
            "source": "experiment",
        },
    )
    assert created.status_code == 201
    session_id = created.json()["id"]
    response = client.post(
        "/api/tool-calls", json=allowed_call(session_id)
    )
    assert response.status_code == 422
    assert response.json()["code"] == "task_contract_required"


def test_task_contract_is_accepted_as_a_payload(client, experiment, allowed_call) -> None:
    created = client.post(
        "/api/sessions",
        json={
            "experiment_id": "exp-api",
            "identity_id": "identity-api",
            "variant": "task_contract",
            "source": "experiment",
        },
    )
    session_id = created.json()["id"]
    contract = TaskContract(
        task_id="task-1",
        goal="Read feedback",
        allowed_tools=["feedback_search"],
        allowed_operations=["search"],
        allowed_data_classes=["feedback_text"],
        forbidden_data_classes=[],
        success_criteria=["Read feedback"],
    )
    payload = allowed_call(session_id)
    payload["task_contract"] = contract.model_dump()
    response = client.post("/api/tool-calls", json=payload)
    assert response.status_code == 201, response.text
    assert response.json()["tool_call"]["executed"] is True


def test_retrieval(client, session, allowed_call) -> None:
    created = client.post("/api/tool-calls", json=allowed_call(session["id"]))
    tool_call_id = created.json()["tool_call"]["id"]

    fetched = client.get(f"/api/tool-calls/{tool_call_id}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == tool_call_id

    listed = client.get(f"/api/sessions/{session['id']}/tool-calls")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [tool_call_id]

    assert client.get("/api/tool-calls/missing").status_code == 404
    assert client.get("/api/sessions/missing/tool-calls").status_code == 404


def test_unknown_session_is_rejected(client, allowed_call) -> None:
    response = client.post("/api/tool-calls", json=allowed_call("missing"))
    assert response.status_code == 404
    assert response.json()["code"] == "session_not_found"


def test_arguments_do_not_affect_route_but_do_affect_hash(
    client, session, allowed_call
) -> None:
    first = allowed_call(session["id"])
    second = allowed_call(session["id"])
    second["arguments"]["limit"] = 7
    first_response = client.post("/api/tool-calls", json=first).json()["tool_call"]
    second_response = client.post("/api/tool-calls", json=second).json()["tool_call"]
    assert first_response["normalized_route"] == second_response["normalized_route"]
    assert (
        first_response["normalized_args_hash"]
        != second_response["normalized_args_hash"]
    )
