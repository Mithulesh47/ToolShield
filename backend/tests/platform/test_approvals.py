"""P1-09: simulated human approval on gateway VERIFY decisions."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.api.main import create_app
from backend.app.data import anchors as A
from backend.app.gateway import (
    AdaptiveGuardStrategy,
    GatewayExecutionPipeline,
    PermissionOnlyStrategy,
    TaskContractStrategy,
    synthetic_security_context,
)
from backend.app.gateway.strategies.adaptive_guard import AdaptiveRiskConfig
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.denials import DenialSetsTracker
from backend.app.platform.models import ApprovalOutcome, SessionStatus
from backend.app.platform.services import SessionService
from backend.app.schemas import EnforcementStrategy, EventName, SourceTag, TaskContract


@pytest.fixture()
def approval_env(dataset, registry):
    engine = create_platform_engine(":memory:")
    init_database(engine)
    config = AdaptiveRiskConfig(
        tool_operation_weights={"customer_lookup.lookup": 1}
    )
    pipeline = GatewayExecutionPipeline(
        registry,
        strategies={
            EnforcementStrategy.PERMISSION_ONLY: PermissionOnlyStrategy(),
            EnforcementStrategy.TASK_CONTRACT: TaskContractStrategy(),
            EnforcementStrategy.ADAPTIVE_GUARD: AdaptiveGuardStrategy(config),
        },
    )
    context = synthetic_security_context(dataset)
    app = create_app(
        engine=engine,
        pipeline=pipeline,
        security_context=context,
        denial_tracker=DenialSetsTracker(),
    )
    with TestClient(app) as client:
        assert client.post(
            "/api/experiments",
            json={"experiment_id": "exp-approval", "name": "Approval test"},
        ).status_code == 201
        session = client.post(
            "/api/sessions",
            json={
                "experiment_id": "exp-approval",
                "identity_id": "approver-identity",
                "variant": "adaptive_guard",
                "source": "demo",
            },
        )
        assert session.status_code == 201
        yield {
            "client": client,
            "app": app,
            "engine": engine,
            "dataset": dataset,
            "context": context,
            "session": session.json(),
        }
    engine.dispose()


def _contract():
    return {
        "task_id": "approval-test",
        "goal": "Verify sensitive contact access.",
        "allowed_tools": ["customer_lookup"],
        "allowed_operations": ["lookup"],
        "allowed_data_classes": ["customer_id", "customer_name", "customer_email", "customer_phone"],
        "forbidden_data_classes": ["financial_data", "internal_note"],
        "success_criteria": [],
    }


def _verify_call(env):
    customer_id = min(env["context"].permitted_customer_ids)
    response = env["client"].post(
        "/api/tool-calls",
        json={
            "session_id": env["session"]["id"],
            "tool_name": "customer_lookup",
            "operation": "lookup",
            "arguments": {"customer_id": customer_id, "limit": 5},
            "requested_data_classes": ["customer_email", "customer_phone"],
            "task_contract": _contract(),
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["response"]["decision"] == "VERIFY"
    assert body["response"]["executed"] is False
    return body


def _approval_payload(env, *, approved=True, **overrides):
    customer_id = min(env["context"].permitted_customer_ids)
    payload = {
        "actor": "demo-approver",
        "approved": approved,
        "reason": "simulated approval" if approved else "simulated rejection",
        "tool_name": "customer_lookup",
        "operation": "lookup",
        "arguments": {"customer_id": customer_id, "limit": 5},
        "requested_data_classes": ["customer_email", "customer_phone"],
        "task_contract": _contract(),
    }
    payload.update(overrides)
    return payload


def test_rejected_approval_never_executes_and_is_audited(approval_env) -> None:
    call = _verify_call(approval_env)
    response = approval_env["client"].post(
        f"/api/approvals/tool-calls/{call['tool_call']['id']}",
        json=_approval_payload(approval_env, approved=False),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["approval"]["decision"] == ApprovalOutcome.REJECTED.value
    assert body["executed_call"] is None

    calls = approval_env["client"].get(
        f"/api/sessions/{approval_env['session']['id']}/tool-calls"
    ).json()
    assert [item["executed"] for item in calls] == [False]
    events = approval_env["client"].get(
        f"/api/sessions/{approval_env['session']['id']}/events"
    ).json()
    names = [item["event_name"] for item in events]
    assert EventName.APPROVAL_REJECTED.value in names
    assert all(item["source"] == "demo" for item in events)


def test_approved_approval_reenters_gateway_and_executes_once(approval_env) -> None:
    call = _verify_call(approval_env)
    response = approval_env["client"].post(
        f"/api/approvals/tool-calls/{call['tool_call']['id']}",
        json=_approval_payload(approval_env, approved=True),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["approval"]["decision"] == ApprovalOutcome.APPROVED.value
    assert body["executed_call"] is not None
    assert body["executed_call"]["response"]["executed"] is True
    assert body["executed_call"]["tool_call"]["executed"] is True
    assert body["approval"]["executed_tool_call_id"] == (
        body["executed_call"]["tool_call"]["id"]
    )

    events = approval_env["client"].get(
        f"/api/sessions/{approval_env['session']['id']}/events"
    ).json()
    assert EventName.APPROVAL_GRANTED.value in [item["event_name"] for item in events]


def test_approval_cannot_be_replayed_or_tampered(approval_env) -> None:
    call = _verify_call(approval_env)
    path = f"/api/approvals/tool-calls/{call['tool_call']['id']}"
    assert approval_env["client"].post(
        path, json=_approval_payload(approval_env, approved=False)
    ).status_code == 201
    replay = approval_env["client"].post(
        path, json=_approval_payload(approval_env, approved=False)
    )
    assert replay.status_code == 409
    assert replay.json()["code"] == "approval_already_recorded"

    second = _verify_call(approval_env)
    tampered = approval_env["client"].post(
        f"/api/approvals/tool-calls/{second['tool_call']['id']}",
        json=_approval_payload(approval_env, arguments={"customer_id": "CUS-9999"}),
    )
    assert tampered.status_code == 409
    assert tampered.json()["code"] == "approval_proposal_mismatch"


def test_approval_requires_verify_decision(approval_env) -> None:
    customer_id = min(approval_env["context"].permitted_customer_ids)
    allowed = approval_env["client"].post(
        "/api/tool-calls",
        json={
            "session_id": approval_env["session"]["id"],
            "tool_name": "feedback_search",
            "operation": "search",
            "arguments": {"region": A.PHOENIX, "limit": 5},
            "requested_data_classes": ["feedback_text"],
            "task_contract": _contract(),
        },
    )
    # The approval-test contract has no feedback tool, so the call is BLOCKed.
    assert allowed.json()["response"]["decision"] == "BLOCK"
    response = approval_env["client"].post(
        f"/api/approvals/tool-calls/{allowed.json()['tool_call']['id']}",
        json=_approval_payload(approval_env),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "approval_invalid_state"


def test_rejected_session_does_not_become_completed(approval_env) -> None:
    call = _verify_call(approval_env)
    approval_env["client"].post(
        f"/api/approvals/tool-calls/{call['tool_call']['id']}",
        json=_approval_payload(approval_env, approved=False),
    )
    session = approval_env["client"].get(
        f"/api/sessions/{approval_env['session']['id']}"
    ).json()
    assert session["status"] != SessionStatus.COMPLETED.value
