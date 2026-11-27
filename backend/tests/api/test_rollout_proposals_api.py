"""P3-17 HTTP tests for the approval-controlled rollout API.

All Flagsmith interactions use :class:`MockedRolloutAdmin` (mocked responses,
no credentials, no network). Every provider write is recorded to prove that
approval alone never mutates a flag.
"""

from __future__ import annotations

import pytest

from backend.tests.integrations.flagsmith.mocked_rollout_admin import MockedRolloutAdmin

API = "/api/rollout-proposals"


@pytest.fixture()
def admin(api_env):
    mocked = MockedRolloutAdmin()
    api_env.app.state.flagsmith_admin = mocked
    api_env.app.state.flagsmith_admin_configured = True
    return mocked


def _propose(client, experiment_id="exp-api", **overrides):
    payload = {
        "experiment_id": experiment_id,
        "proposed_strategy": "adaptive_guard",
        "target_percentage": 100.0,
        "actor": "proposer-1",
        "rationale": "measured improvement",
    }
    payload.update(overrides)
    return client.post(API, json=payload)


def _action(client, proposal_id, action, **overrides):
    payload = {"actor": "actor-1", "confirm": True, "reason": "reviewed"}
    payload.update(overrides)
    return client.post(f"{API}/{proposal_id}/{action}", json=payload)


class TestRolloutProposalApi:
    def test_full_workflow_separates_approval_from_application(
        self, api_env, experiment, admin
    ):
        client = api_env.client
        created = _propose(client)
        assert created.status_code == 201, created.text
        proposal = created.json()
        assert proposal["flag_name"] == "toolshield_enforcement_strategy"
        assert proposal["workflow"] == "proposal"
        assert proposal["workflow_state"] == "proposed"
        assert proposal["creator"] == "proposer-1"
        assert proposal["approval_status"] == "pending"
        assert proposal["application_status"] == "not_applied"
        assert proposal["rollback_status"] == "not_rolled_back"
        assert proposal["provider_status"] == "not_attempted"
        assert len(proposal["configuration_diff"]["changes"]) == 3

        approved = _action(client, proposal["id"], "approve", actor="approver-1")
        assert approved.status_code == 200, approved.text
        body = approved.json()
        assert body["workflow_state"] == "approved"
        assert body["approved_by"] == "approver-1"
        assert body["approved_at"] is not None
        assert body["provider_status"] == "not_attempted"
        assert body["application_status"] == "not_applied"
        assert admin.writes == []

        applied = _action(client, proposal["id"], "apply", actor="applier-1")
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["workflow_state"] == "applied"
        assert body["application_status"] == "applied"
        assert body["provider_status"] == "verified"
        assert body["applied_by"] == "applier-1"
        assert body["proposed_configuration"]["variants"]["ts_adaptive_guard_v1"]["percentage"] == 100.0
        assert [name for name, _ in admin.writes] == ["set"]

        rolled_back = _action(client, proposal["id"], "rollback", actor="roller-1")
        assert rolled_back.status_code == 200, rolled_back.text
        body = rolled_back.json()
        assert body["workflow_state"] == "rolled_back"
        assert body["rollback_status"] == "rolled_back"
        assert body["rolled_back_by"] == "roller-1"
        assert body["provider_status"] == "verified"
        assert [name for name, _ in admin.writes] == ["set", "restore"]
        assert body["applied_configuration"] == body["original_configuration"]

        history = client.get(f"{API}/{proposal['id']}/history")
        assert history.status_code == 200
        assert [event["action"] for event in history.json()] == [
            "proposed", "approved", "apply_started", "applied",
            "rollback_started", "rolled_back",
        ]
        assert history.json()[-1]["external_verified"] is True

    def test_read_endpoints_return_live_workflow_state(
        self, api_env, experiment, admin
    ):
        client = api_env.client
        proposal_id = _propose(client).json()["id"]
        assert client.get(f"{API}/{proposal_id}").json()["workflow_state"] == "proposed"
        listing = client.get(API, params={"experiment_id": "exp-api"})
        assert listing.status_code == 200
        assert [item["id"] for item in listing.json()] == [proposal_id]

    def test_apply_without_approval_is_rejected(
        self, api_env, experiment, admin
    ):
        client = api_env.client
        proposal_id = _propose(client).json()["id"]
        response = _action(client, proposal_id, "apply")
        assert response.status_code == 409
        assert response.json()["code"] == "rollout_invalid_transition"
        assert admin.writes == []

    def test_invalid_configuration_rejected_before_approval(
        self, api_env, experiment, admin
    ):
        client = api_env.client
        response = _propose(client, flag_name="another_flag")
        assert response.status_code == 422
        assert response.json()["code"] == "rollout_configuration_invalid"
        assert admin.writes == []

    def test_duplicate_application_prevented(self, api_env, experiment, admin):
        client = api_env.client
        proposal_id = _propose(client).json()["id"]
        _action(client, proposal_id, "approve")
        assert _action(client, proposal_id, "apply").status_code == 200
        duplicate = _action(client, proposal_id, "apply", actor="applier-2")
        assert duplicate.status_code == 409
        assert [name for name, _ in admin.writes] == ["set"]

    def test_rollback_without_application_prevented(
        self, api_env, experiment, admin
    ):
        client = api_env.client
        proposal_id = _propose(client).json()["id"]
        _action(client, proposal_id, "approve")
        response = _action(client, proposal_id, "rollback")
        assert response.status_code == 409
        assert admin.writes == []

    def test_duplicate_rollback_prevented(self, api_env, experiment, admin):
        client = api_env.client
        proposal_id = _propose(client).json()["id"]
        _action(client, proposal_id, "approve")
        _action(client, proposal_id, "apply")
        assert _action(client, proposal_id, "rollback").status_code == 200
        duplicate = _action(client, proposal_id, "rollback", actor="roller-2")
        assert duplicate.status_code == 409
        assert [name for name, _ in admin.writes] == ["set", "restore"]

    @pytest.mark.parametrize(
        "failure,status,state",
        [
            ("reject", "flagsmith_write_rejected", "failed"),
            ("timeout", "flagsmith_result_uncertain", "uncertain"),
        ],
    )
    def test_provider_failure_is_never_reported_as_success(
        self, api_env, experiment, admin, failure, status, state
    ):
        client = api_env.client
        admin.failure = None
        proposal_id = _propose(client).json()["id"]
        _action(client, proposal_id, "approve")
        admin.failure = failure
        response = _action(client, proposal_id, "apply")
        assert response.status_code == 502
        assert response.json()["code"] == status
        current = client.get(f"{API}/{proposal_id}").json()
        assert current["workflow_state"] == state
        assert current["provider_status"] in {"rejected", "uncertain"}
        assert current["application_status"] in {"failed", "uncertain"}
        assert current["applied_configuration"] is None
        assert "success" not in response.text.lower()

    def test_confirmation_is_required_for_each_mutation(
        self, api_env, experiment, admin
    ):
        client = api_env.client
        proposal_id = _propose(client).json()["id"]
        approve = _action(client, proposal_id, "approve", confirm=False)
        assert approve.status_code == 403
        assert approve.json()["code"] == "operator_approval_required"
        assert _action(client, proposal_id, "approve").status_code == 200
        apply = _action(client, proposal_id, "apply", confirm=False)
        assert apply.status_code == 403
        assert admin.writes == []

    def test_missing_credentials_fail_closed(self, api_env, experiment):
        client = api_env.client
        response = _propose(client)
        assert response.status_code == 502
        assert response.json()["code"] == "flagsmith_unavailable"
