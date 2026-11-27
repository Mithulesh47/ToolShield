"""P3-21 validation tooling: fail-closed preflight and mocked full workflow.

Every provider interaction here uses the labelled in-memory
:class:`MockedValidationAdmin`. No real account is contacted, and these tests
never present a mocked result as external validation. The purpose is to prove
that the validation tooling itself refuses to mutate without credentials,
records the exact before/after diff, keeps approval separate from application,
and reports rejected/uncertain provider results honestly.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.demos import rollout_validation as validation
from backend.app.integrations.flagsmith.admin import (
    ADMIN_API_KEY_VARIABLE,
    ENVIRONMENT_KEY_VARIABLE,
    PROJECT_ID_VARIABLE,
    FlagsmithAPIError,
    FlagsmithAPITimeoutError,
)
from backend.app.integrations.flagsmith.spec import DEFAULT_FLAG_NAME, default_flag_spec
from backend.app.schemas import EnforcementStrategy

CREDENTIALS = {
    ADMIN_API_KEY_VARIABLE: "placeholder-admin-key",
    PROJECT_ID_VARIABLE: "123",
    ENVIRONMENT_KEY_VARIABLE: "placeholder-environment-key",
}


def test_preflight_blocks_before_any_external_call() -> None:
    spec = default_flag_spec()
    admin = validation.MockedValidationAdmin(spec)
    report = validation.run_validation(mode="preflight", environ={}, spec=spec, admin_client=admin)

    assert report["externally_verified"] is False
    assert report["validation_mode"] == "preflight"
    assert report["preflight"]["configured"] is False
    assert report["preflight"]["missing_variables"] == [
        ADMIN_API_KEY_VARIABLE, PROJECT_ID_VARIABLE, ENVIRONMENT_KEY_VARIABLE,
    ]
    assert report["preflight"]["credential_values_exposed"] is False
    assert all(step["status"] == "BLOCKED" for step in report["steps"].values())
    assert admin.reads == [] and admin.writes == []


def test_preflight_treats_blank_credentials_as_missing() -> None:
    report = validation.credential_preflight(
        {
            ADMIN_API_KEY_VARIABLE: "   ",
            PROJECT_ID_VARIABLE: "",
            ENVIRONMENT_KEY_VARIABLE: "value",
        }
    )
    assert report["missing_variables"] == [ADMIN_API_KEY_VARIABLE, PROJECT_ID_VARIABLE]
    assert report["configured"] is False


def test_cli_preflight_returns_blocked_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in CREDENTIALS:
        monkeypatch.delenv(name, raising=False)
    assert validation.main(["preflight"]) == 3


def test_cli_refuses_a_different_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    assert validation.main(["mocked", "--flag-name", "some_other_flag"]) == 2


def test_mocked_full_sequence_records_every_safety_property() -> None:
    spec = default_flag_spec()
    admin = validation.MockedValidationAdmin(spec)
    report = validation.run_validation(
        mode="mocked",
        spec=spec,
        admin_client=admin,
        proposed_strategy=EnforcementStrategy.ADAPTIVE_GUARD,
        target_percentage=60.0,
    )

    assert report["validation_mode"] == "mocked"
    assert report["externally_verified"] is False
    assert report["all_steps_passed"] is True
    assert report["flag_name"] == DEFAULT_FLAG_NAME
    assert all(step["status"] == "PASS" for step in report["steps"].values())

    original = report["original_configuration"]
    proposed = report["proposed_configuration"]
    assert original["enabled"] is True
    assert proposed["variants"]["ts_adaptive_guard_v1"]["percentage"] == pytest.approx(60.0)
    assert abs(sum(item["percentage"] for item in proposed["variants"].values()) - 100) < 1e-9
    assert {c["path"] for c in report["steps"]["proposal"]["evidence"]["diff"]["changes"]} == {
        "variants.ts_adaptive_guard_v1.percentage",
        "variants.ts_permission_only_v1.percentage",
        "variants.ts_task_contract_v1.percentage",
    }

    # Approval is a separate operation with no provider write and no after-state.
    no_mutation = report["steps"]["approval_no_mutation"]["evidence"]
    assert no_mutation["provider_writes_before"] == no_mutation["provider_writes_after"] == 0
    assert no_mutation["applied_at"] is None
    assert no_mutation["provider_status"] == "not_attempted"
    assert report["approval"]["approved_by"] != report["application"]["applied_by"]

    readback = report["steps"]["apply_readback"]["evidence"]
    assert readback["read_back"] == proposed
    assert readback["matches"] is True
    receipt = report["steps"]["provider_receipt"]["evidence"]
    assert receipt["kind"] == "management_api_readback"
    assert receipt["provider_status"] == "verified"
    assert receipt["verification_snapshot"]["weights"] == proposed["variants"] or set(
        receipt["verification_snapshot"]["weights"]
    ) == set(proposed["variants"])

    restored = report["steps"]["rollback_readback"]["evidence"]
    assert restored["matches"] is True
    assert restored["enabled_matches"] is True
    assert restored["allocations_match"] is True
    assert restored["restored_configuration"] == original
    assert [write["operation"] for write in admin.writes] == [
        "set_allocation", "restore_flag_state",
    ]

    events = report["steps"]["audit_history"]["evidence"]["events"]
    assert [event["action"] for event in events] == [
        "proposed", "approved", "apply_started", "applied", "rollback_started", "rolled_back",
    ]
    assert [event["actor"] for event in events] == [
        "p3-21-proposer", "p3-21-approver", "p3-21-applier", "p3-21-applier",
        "p3-21-roller", "p3-21-roller",
    ]
    timestamps = [
        report["approval"]["approved_at"],
        report["application"]["applied_at"],
        report["rollback"]["rolled_back_at"],
    ]
    assert all(timestamps) and timestamps == sorted(timestamps)


def test_mocked_report_cannot_be_presented_as_external(tmp_path: Any) -> None:
    output = tmp_path / "rollout-validation.json"
    monkeypatch_env = {name: CREDENTIALS[name] for name in CREDENTIALS}
    report = validation.run_validation(mode="mocked", environ=monkeypatch_env)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    saved = json.loads(output.read_text(encoding="utf-8"))

    assert saved["validation_mode"] == "mocked"
    assert saved["externally_verified"] is False
    assert "NOT external validation" in " ".join(saved["limitations"])
    assert all(v not in output.read_text(encoding="utf-8") for v in CREDENTIALS.values())


def test_rejected_apply_is_not_success_and_live_state_is_inspected() -> None:
    spec = default_flag_spec()

    class Rejected(validation.MockedValidationAdmin):
        def set_allocation(self, flag_spec: Any, weights: Any) -> Any:
            self.writes.append({"operation": "set_allocation", "weights": dict(weights)})
            raise FlagsmithAPIError("PATCH featurestates", 403)

    admin = Rejected(spec)
    report = validation.run_validation(mode="mocked", spec=spec, admin_client=admin)

    assert report["provider_result"] == "rejected"
    assert report["requires_reconciliation"] is False
    assert report["all_steps_passed"] is False
    assert report["externally_verified"] is False
    assert report["steps"]["apply"]["status"] == "BLOCKED"
    assert report["steps"]["rollback_request"]["status"] == "BLOCKED"
    assert report["steps"]["provider_receipt"]["status"] == "BLOCKED"
    # The live flag was re-read before deciding what to do next and is unchanged.
    assert report["final_live_configuration"] == report["original_configuration"]
    assert [w["operation"] for w in admin.writes] == ["set_allocation"]
    assert admin.reads[-1]["weights"] == spec.allocation()


def test_timeout_is_uncertain_and_requires_reconciliation() -> None:
    spec = default_flag_spec()

    class TimedOut(validation.MockedValidationAdmin):
        def set_allocation(self, flag_spec: Any, weights: Any) -> Any:
            self.writes.append({"operation": "set_allocation", "weights": dict(weights)})
            raise FlagsmithAPITimeoutError("PATCH featurestates")

    report = validation.run_validation(mode="mocked", spec=spec, admin_client=TimedOut(spec))

    assert report["provider_result"] == "uncertain"
    assert report["requires_reconciliation"] is True
    assert report["all_steps_passed"] is False
    assert report["steps"]["apply"]["evidence"]["provider_result"] == "uncertain"
    assert report["steps"]["restore"]["status"] == "BLOCKED"
    assert report["final_live_configuration"] == report["original_configuration"]


def test_readback_mode_performs_reads_only() -> None:
    spec = default_flag_spec()
    admin = validation.MockedValidationAdmin(spec)
    report = validation.run_validation(
        mode="readback", environ=CREDENTIALS, spec=spec, admin_client=admin
    )

    assert report["steps"]["read_live_configuration"]["status"] == "PASS"
    assert report["original_configuration"]["enabled"] is True
    assert report["flag_id"] == 4242
    assert len(admin.reads) == 1
    assert admin.writes == []
    for name in ("proposal", "approval", "apply", "rollback_request", "restore"):
        assert report["steps"][name]["status"] == "BLOCKED"


def test_credentials_are_never_included_in_a_report() -> None:
    secret = CREDENTIALS[ADMIN_API_KEY_VARIABLE]
    spec = default_flag_spec()
    report = validation.run_validation(
        mode="readback", environ=CREDENTIALS, spec=spec,
        admin_client=validation.MockedValidationAdmin(spec),
    )
    payload = json.dumps(report, sort_keys=True, default=str)
    assert secret not in payload
    assert report["preflight"]["credential_values_exposed"] is False
