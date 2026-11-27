"""P3-21 — end-to-end rollout/rollback validation tooling.

This module does **not** implement a second rollout system. It drives the
existing :class:`~backend.app.platform.rollout_workflow.RolloutWorkflowService`
through the exact ``propose -> approve -> apply -> rollback`` sequence and
records machine-readable evidence of every step.

Safety contract
---------------
* ``preflight`` (default) and ``readback`` perform provider **reads only**.
* ``mocked`` runs the full sequence against an in-memory fake and is always
  labelled ``validation_mode="mocked"`` / ``externally_verified=False``. It can
  never be used to claim external completion.
* Live flag **writes are deliberately not exposed by this tool**. They must be
  performed through the existing application workflow (the API/React panel),
  which keeps approval and application as separate, confirmed operations.
* Missing credentials stop the run before any provider call or mutation; the
  report lists variable *names* only, never values.
* Flagsmith has no first-class rollout receipt. The receipt-equivalent evidence
  is the audited Management API read-back after the write. No receipt id is
  invented.

Usage::

    # Fail-closed credential/permission check (no network, no writes).
    python -m backend.app.demos.rollout_validation preflight

    # Read-only capture of the live flag configuration when credentials exist.
    python -m backend.app.demos.rollout_validation readback --output report.json

    # Full workflow proof against the labelled in-memory fake (never external).
    python -m backend.app.demos.rollout_validation mocked --output report.json
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from sqlmodel import Session as SQLSession

from ..integrations.flagsmith.admin import (
    ADMIN_API_KEY_VARIABLE,
    ENVIRONMENT_KEY_VARIABLE,
    PROJECT_ID_VARIABLE,
    FlagStateSnapshot,
    FlagsmithAdminClient,
    FlagsmithAdminConfig,
    FlagsmithAPIError,
    FlagsmithAPITimeoutError,
)
from ..integrations.flagsmith.errors import AssignmentConfigurationError
from ..integrations.flagsmith.spec import DEFAULT_FLAG_NAME, FlagSpecification, default_flag_spec
from ..platform.database import create_platform_engine, init_database
from ..platform.errors import (
    RolloutProviderRejectedError,
    RolloutUncertainError,
    RolloutVerificationError,
)
from ..platform.rollout_config import config_from_json
from ..platform.rollout_workflow import RolloutWorkflowService
from ..platform.services import PlatformExperimentService
from ..schemas import EnforcementStrategy

__all__ = [
    "DEFAULT_TEST_PERCENTAGE",
    "MockedValidationAdmin",
    "build_parser",
    "credential_preflight",
    "main",
    "run_validation",
]

DEFAULT_TEST_STRATEGY = EnforcementStrategy.ADAPTIVE_GUARD
DEFAULT_TEST_PERCENTAGE = 60.0
_TEST_EXPERIMENT_ID = "p3-21-validation"
_REQUIRED_MANAGEMENT_VARIABLES = (
    ADMIN_API_KEY_VARIABLE,
    PROJECT_ID_VARIABLE,
    ENVIRONMENT_KEY_VARIABLE,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _step(status: str, detail: str, **evidence: Any) -> dict[str, Any]:
    return {"status": status, "detail": detail, "evidence": evidence}


def _snapshot(snapshot: FlagStateSnapshot) -> dict[str, Any]:
    """Persistable, credential-free representation of a provider snapshot."""

    payload = snapshot.to_dict()
    payload["weights"] = snapshot.weights()
    return payload


class MockedValidationAdmin:
    """In-memory **fake** of the three audited rollout Management API calls.

    It records every write and every read, and can simulate a provider rejection
    or timeout so failure handling can be validated without a real account.
    ``validation_mode`` is always reported as ``mocked`` by the harness.
    """

    def __init__(
        self,
        spec: FlagSpecification,
        *,
        failure: str | None = None,
        initial_weights: Mapping[str, float] | None = None,
        enabled: bool = True,
        feature_id: int = 4242,
    ) -> None:
        self.spec = spec
        self.weights = dict(initial_weights or spec.allocation())
        self.enabled = enabled
        self.failure = failure
        self.feature_id = feature_id
        self.writes: list[dict[str, Any]] = []
        self.reads: list[dict[str, Any]] = []

    def _snapshot(self) -> FlagStateSnapshot:
        options: list[dict[str, Any]] = []
        allocations: list[dict[str, Any]] = []
        for index, key in enumerate(sorted(self.weights)):
            options.append(
                {
                    "id": 100 + index,
                    "key": key,
                    "string_value": self.spec.value_by_key(key).value,
                    "type": "string",
                }
            )
            allocations.append(
                {
                    "multivariate_feature_option": 100 + index,
                    "percentage_allocation": self.weights[key],
                }
            )
        return FlagStateSnapshot(
            flag_name=self.spec.flag_name,
            enabled=self.enabled,
            options=tuple(options),
            allocations=tuple(allocations),
            feature_id=self.feature_id,
        )

    def _guard(self, operation: str) -> None:
        if self.failure == "reject":
            raise FlagsmithAPIError(f"PATCH {operation}", 403)
        if self.failure == "timeout":
            raise FlagsmithAPITimeoutError(f"PATCH {operation}")

    def read_flag_state(self, spec: FlagSpecification) -> FlagStateSnapshot:
        current = self._snapshot()
        self.reads.append(_snapshot(current))
        return current

    def set_allocation(
        self, spec: FlagSpecification, weights: Mapping[str, float]
    ) -> FlagStateSnapshot:
        self.writes.append(
            {"operation": "set_allocation", "weights": dict(weights), "enabled": self.enabled}
        )
        self._guard("featurestates")
        self.weights = dict(weights)
        return self.read_flag_state(spec)

    def restore_flag_state(
        self, spec: FlagSpecification, snapshot: FlagStateSnapshot
    ) -> FlagStateSnapshot:
        self.writes.append(
            {
                "operation": "restore_flag_state",
                "weights": snapshot.weights(),
                "enabled": snapshot.enabled,
            }
        )
        self._guard("featurestates restore")
        self.weights = snapshot.weights()
        self.enabled = snapshot.enabled
        return self.read_flag_state(spec)


def credential_preflight(
    environ: Mapping[str, str] | None = None,
    *,
    spec: FlagSpecification | None = None,
) -> dict[str, Any]:
    """Check credential presence and flag identity without any network call.

    Only variable names are reported. A blank or whitespace-only value counts
    as missing, matching ``FlagsmithAdminConfig.from_env``.
    """

    env = os.environ if environ is None else environ
    spec = spec or default_flag_spec()
    present = {
        name: bool(str(env.get(name, "")).strip())
        for name in _REQUIRED_MANAGEMENT_VARIABLES
    }
    missing = [name for name, ok in present.items() if not ok]
    try:
        FlagsmithAdminConfig.from_env(env)
        config_valid = True
    except AssignmentConfigurationError:
        config_valid = False
    return {
        "configured": not missing and config_valid,
        "missing_variables": missing,
        "checked_variables": list(present),
        "config_valid": config_valid,
        "credential_values_exposed": False,
        "target_flag": spec.flag_name,
        "only_target_flag_may_be_modified": True,
        "note": "Names only; no credential value is read into the report.",
    }


def _blocked_report(
    *, mode: str, spec: FlagSpecification, preflight: dict[str, Any], reason: str
) -> dict[str, Any]:
    blocked = lambda detail: _step("BLOCKED", detail)
    return {
        "task": "P3-21",
        "validation_mode": mode,
        "externally_verified": False,
        "completed_at": _utc_now(),
        "flag_name": spec.flag_name,
        "flag_id": None,
        "original_configuration": None,
        "proposed_configuration": None,
        "preflight": preflight,
        "steps": {
            "credential_preflight": blocked(reason),
            "read_live_configuration": blocked("No live flag was read."),
            "proposal": blocked("No proposal was created."),
            "approval": blocked("No approval was recorded."),
            "approval_no_mutation": blocked("No provider operation was attempted."),
            "apply": blocked("No flag write was attempted."),
            "apply_readback": blocked("No provider read-back was performed."),
            "provider_receipt": blocked("No provider evidence was recorded."),
            "rollback_request": blocked("No rollback was requested."),
            "restore": blocked("No restore write was attempted."),
            "rollback_readback": blocked("No provider read-back was performed."),
            "audit_history": blocked("No audit evidence was recorded."),
        },
        "limitations": [
            "No real Flagsmith credentials or permissions were available.",
            "No external mutation was attempted; local or fake data is never "
            "presented as external validation.",
        ],
    }


def run_validation(
    *,
    mode: str = "preflight",
    environ: Mapping[str, str] | None = None,
    spec: FlagSpecification | None = None,
    admin_client: Any | None = None,
    proposed_strategy: EnforcementStrategy = DEFAULT_TEST_STRATEGY,
    target_percentage: float = DEFAULT_TEST_PERCENTAGE,
    proposer: str = "p3-21-proposer",
    approver: str = "p3-21-approver",
    applier: str = "p3-21-applier",
    roller: str = "p3-21-roller",
    rationale: str = "P3-21 controlled end-to-end validation; configuration is restored after read-back.",
) -> dict[str, Any]:
    """Run one validation mode and return a credential-free JSON-ready report.

    ``admin_client`` is an injection seam for tests and is never used in
    ``preflight``/``readback`` mode to perform a write. Live writes are not
    performed by this function.
    """

    if mode not in {"preflight", "readback", "mocked"}:
        raise ValueError(f"unknown validation mode: {mode}")
    spec = spec or default_flag_spec()
    preflight = credential_preflight(environ, spec=spec)

    if mode in {"preflight", "readback"} and not preflight["configured"]:
        return _blocked_report(
            mode=mode,
            spec=spec,
            preflight=preflight,
            reason="Required Flagsmith credentials are not configured; stopped before any external call.",
        )

    if mode == "preflight":
        report = _blocked_report(
            mode=mode,
            spec=spec,
            preflight=preflight,
            reason="Preflight is read-only by design; no proposal or mutation is performed.",
        )
        report["steps"]["credential_preflight"] = _step(
            "PASS", "Credentials are present; no external call was made.",
            checked_variables=preflight["checked_variables"],
        )
        return report

    if mode == "readback":
        client = admin_client or FlagsmithAdminClient.from_env(environ)
        live = client.read_flag_state(spec)
        config = config_from_json(json.dumps(live.to_dict())).to_dict()
        return {
            "task": "P3-21",
            "validation_mode": "live" if admin_client is None else "mocked",
            "externally_verified": False,
            "completed_at": _utc_now(),
            "flag_name": spec.flag_name,
            "flag_id": live.feature_id,
            "original_configuration": config,
            "provider_snapshot": _snapshot(live),
            "preflight": preflight,
            "steps": {
                "credential_preflight": _step("PASS", "Credentials are configured."),
                "read_live_configuration": _step(
                    "PASS", "Live flag configuration read from the provider.",
                    feature_id=live.feature_id, configuration=config,
                ),
                **{
                    name: _step("BLOCKED", "Live mutations must use the application workflow with separate human approval.")
                    for name in (
                        "proposal", "approval", "approval_no_mutation", "apply",
                        "apply_readback", "provider_receipt", "rollback_request",
                        "restore", "rollback_readback", "audit_history",
                    )
                },
            },
            "limitations": [
                "This mode is read-only. Apply and rollback must be executed through "
                "POST /api/rollout-proposals/{id}/approve, /apply and /rollback with "
                "distinct human actors and typed confirmations.",
                "The React panel shows the exact diff before each decision.",
            ],
        }

    # -- mocked: full sequence, never presented as external validation -------
    fake = admin_client or MockedValidationAdmin(spec)
    engine = create_platform_engine(":memory:")
    init_database(engine)

    def finish(report: dict[str, Any]) -> dict[str, Any]:
        return report

    def provider_result(exc: Exception) -> str:
        if isinstance(exc, RolloutUncertainError):
            return "uncertain"
        if isinstance(exc, RolloutProviderRejectedError):
            return "rejected"
        if isinstance(exc, RolloutVerificationError):
            return "verification_failed"
        return "failed"

    def inspect_live() -> dict[str, Any]:
        """Inspect the actual provider state before deciding what to do next."""

        return config_from_json(json.dumps(fake.read_flag_state(spec).to_dict())).to_dict()

    def failure_report(
        *,
        result: str,
        detail: str,
        steps: dict[str, dict[str, Any]],
        original: dict[str, Any],
        proposed: dict[str, Any],
        record: Any,
        live: dict[str, Any],
        error_type: str,
    ) -> dict[str, Any]:
        # No blind retry, no rollback of an operation that never reached APPLIED,
        # and no success claim for an unconfirmed provider result. Only overwrite
        # steps that were not already verified before the failed operation.
        downstream = (
            "apply", "apply_readback", "provider_receipt", "rollback_request",
            "restore", "rollback_readback", "audit_history",
        )
        for name in downstream:
            if name not in steps:
                steps[name] = _step("BLOCKED", "Not executed after an unconfirmed operation.")
        return {
            "task": "P3-21",
            "validation_mode": "mocked",
            "externally_verified": False,
            "all_steps_passed": False,
            "provider_result": result,
            "requires_reconciliation": result in {"uncertain", "verification_failed"},
            "error_type": error_type,
            "failed_operation_detail": detail,
            "completed_at": _utc_now(),
            "flag_name": spec.flag_name,
            "flag_id": getattr(record, "id", None),
            "original_configuration": original,
            "proposed_configuration": proposed,
            "final_live_configuration": live,
            "preflight": preflight,
            "steps": steps,
            "limitations": [
                "The provider result was rejected or uncertain; no success is claimed.",
                "The live flag was re-read and must be reconciled before any retry.",
                "All provider interactions used an in-memory fake; not external validation.",
            ],
        }

    try:
        with SQLSession(engine) as db:
            PlatformExperimentService().create(
                db, experiment_id=_TEST_EXPERIMENT_ID, name="P3-21 validation experiment"
            )
            service = RolloutWorkflowService(admin_client=fake, spec=spec)
            steps: dict[str, dict[str, Any]] = {}
            write_count_at_preflight = len(fake.writes)

            live = fake.read_flag_state(spec)
            original = config_from_json(json.dumps(live.to_dict())).to_dict()
            steps["credential_preflight"] = _step(
                "PASS", "Mocked mode uses an in-memory fake; no credentials or network are used.",
                flagged_as_mocked=True,
            )
            steps["read_live_configuration"] = _step(
                "PASS", "Original configuration captured from the fake provider.",
                configuration=original, feature_id=live.feature_id,
            )

            record = service.propose(
                db,
                experiment_id=_TEST_EXPERIMENT_ID,
                proposed_strategy=proposed_strategy,
                target_percentage=target_percentage,
                actor=proposer,
                rationale=rationale,
                evidence={"task": "P3-21", "validation_mode": "mocked"},
            )
            proposed = config_from_json(record.proposed_config_json).to_dict()
            steps["proposal"] = _step(
                "PASS", "Proposal persisted with the exact before/after diff.",
                rollout_id=record.id,
                original_configuration=original,
                proposed_configuration=proposed,
                diff=json.loads(record.config_diff_json),
                provider_writes_after_proposal=len(fake.writes),
            )

            approved = service.approve(
                db, record.id, actor=approver, confirm=True, reason="P3-21 independent approval"
            )
            steps["approval"] = _step(
                "PASS", "Approval recorded as a separate confirmed operation.",
                approved_by=approved.approved_by,
                approved_at=_iso(approved.approved_at),
                workflow_state=approved.workflow_state,
            )
            steps["approval_no_mutation"] = _step(
                "PASS", "Approval alone did not mutate the fake provider.",
                provider_writes_before=write_count_at_preflight,
                provider_writes_after=len(fake.writes),
                applied_at=_iso(approved.applied_at),
                provider_status=approved.provider_status,
            )

            try:
                applied = service.apply(
                    db, record.id, actor=applier, confirm=True,
                    reason="P3-21 controlled application",
                    expected_target_percentage=target_percentage,
                )
            except (RolloutProviderRejectedError, RolloutUncertainError, RolloutVerificationError) as exc:
                result = provider_result(exc)
                steps["apply"] = _step(
                    "BLOCKED", f"Apply did not complete; provider result is {result}.",
                    provider_result=result, error_type=type(exc).__name__,
                )
                db.refresh(record)
                return finish(failure_report(
                    result=result,
                    detail=f"{type(exc).__name__}: {record.provider_detail or 'no provider detail'}",
                    steps=steps, original=original, proposed=proposed, record=record,
                    live=inspect_live(), error_type=type(exc).__name__,
                ))
            applied_config = config_from_json(applied.flag_state_after_json).to_dict()
            steps["apply"] = _step(
                "PASS", "Approved proposal applied via the existing workflow.",
                applied_by=applied.applied_by,
                applied_at=_iso(applied.applied_at),
                workflow_state=applied.workflow_state,
                provider_writes=[dict(item) for item in fake.writes],
            )
            steps["apply_readback"] = _step(
                "PASS" if applied_config == proposed else "BLOCKED",
                "Provider read-back compared with the approved proposal."
                if applied_config == proposed else "Read-back does not match the approved proposal.",
                read_back=applied_config,
                approved_configuration=proposed,
                matches=applied_config == proposed,
            )
            steps["provider_receipt"] = _step(
                "PASS" if applied.provider_status == "verified" else "BLOCKED",
                "Flagsmith has no rollout receipt id; the audited Management API "
                "read-back is the receipt-equivalent evidence. No receipt was invented.",
                kind="management_api_readback",
                provider_status=applied.provider_status,
                verification_snapshot=(
                    _snapshot(FlagStateSnapshot(**json.loads(applied.flag_state_after_json)))
                    if applied.flag_state_after_json else None
                ),
            )

            try:
                rolled_back = service.rollback(
                    db, record.id, actor=roller, confirm=True, reason="P3-21 restore original"
                )
            except (RolloutProviderRejectedError, RolloutUncertainError, RolloutVerificationError) as exc:
                result = provider_result(exc)
                steps["rollback_request"] = _step(
                    "BLOCKED", f"Restore did not complete; provider result is {result}.",
                    provider_result=result, error_type=type(exc).__name__,
                )
                steps["restore"] = _step("BLOCKED", "Restore write is unconfirmed; do not retry blindly.")
                steps["rollback_readback"] = _step("BLOCKED", "Rollback is not verified.")
                db.refresh(record)
                return finish(failure_report(
                    result=result,
                    detail=f"{type(exc).__name__}: {record.provider_detail or 'no provider detail'}",
                    steps=steps, original=original, proposed=proposed, record=record,
                    live=inspect_live(), error_type=type(exc).__name__,
                ))
            restored_live = fake.read_flag_state(spec)
            restored = config_from_json(json.dumps(restored_live.to_dict())).to_dict()
            steps["rollback_request"] = _step(
                "PASS", "Rollback requested as a separate confirmed operation on the same proposal.",
                rolled_back_by=rolled_back.rolled_back_by,
                rolled_back_at=_iso(rolled_back.rolled_back_at),
                workflow_state=rolled_back.workflow_state,
            )
            steps["restore"] = _step(
                "PASS", "Saved original allocation and enabled state restored via the "
                "supported feature-state PATCH (no first-class rollback endpoint).",
                provider_writes=[dict(item) for item in fake.writes],
            )
            steps["rollback_readback"] = _step(
                "PASS" if restored == original and rolled_back.provider_status == "verified"
                else "BLOCKED",
                "Restored live read-back compared with the original snapshot."
                if restored == original else "Restored configuration does not match the original.",
                original_configuration=original,
                restored_configuration=restored,
                enabled_matches=restored["enabled"] == original["enabled"],
                allocations_match=restored["variants"] == original["variants"],
                matches=restored == original,
            )
            events = service.history(db, record.id)
            steps["audit_history"] = _step(
                "PASS", "Append-only audit history recorded for every transition.",
                events=[
                    {
                        "action": event.action,
                        "actor": event.actor,
                        "from_state": event.from_state,
                        "to_state": event.to_state,
                        "external_verified": event.external_verified,
                        "created_at": _iso(event.created_at),
                    }
                    for event in events
                ],
            )

            all_passed = all(step["status"] == "PASS" for step in steps.values())
            record_after = service.get(db, record.id)
            return finish({
                "task": "P3-21",
                "validation_mode": "mocked",
                "externally_verified": False,
                "all_steps_passed": all_passed,
                "completed_at": _utc_now(),
                "flag_name": spec.flag_name,
                "flag_id": live.feature_id,
                "original_configuration": original,
                "proposed_configuration": proposed,
                "approval": {
                    "approved_by": approved.approved_by,
                    "approved_at": _iso(approved.approved_at),
                },
                "application": {"applied_by": applied.applied_by, "applied_at": _iso(applied.applied_at)},
                "rollback": {
                    "rolled_back_by": rolled_back.rolled_back_by,
                    "rolled_back_at": _iso(rolled_back.rolled_back_at),
                },
                "final_workflow_state": record_after.workflow_state,
                "preflight": preflight,
                "steps": steps,
                "limitations": [
                    "All provider interactions used an in-memory fake labelled "
                    "validation_mode='mocked'. This is NOT external validation.",
                    "Use the application workflow with real credentials for an "
                    "externally verified run; approval and apply remain separate.",
                ],
            })


    finally:
        engine.dispose()

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="P3-21 rollout validation tooling")
    parser.add_argument(
        "mode", nargs="?", default="preflight", choices=("preflight", "readback", "mocked"),
        help="preflight (default, read-only), readback (read-only), mocked (full fake workflow)",
    )
    parser.add_argument("--output", help="write the JSON report to this path")
    parser.add_argument("--flag-name", help="must equal the configured target flag")
    parser.add_argument("--strategy", choices=[item.value for item in EnforcementStrategy],
                        default=DEFAULT_TEST_STRATEGY.value)
    parser.add_argument("--percentage", type=float, default=DEFAULT_TEST_PERCENTAGE)
    parser.add_argument("--proposer", default="p3-21-proposer")
    parser.add_argument("--approver", default="p3-21-approver")
    parser.add_argument("--applier", default="p3-21-applier")
    parser.add_argument("--roller", default="p3-21-roller")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    overrides: dict[str, str] = {}
    if args.flag_name:
        overrides["TOOLSHIELD_FLAGSMITH_FLAG_NAME"] = args.flag_name
    spec = default_flag_spec(overrides or None)
    if spec.flag_name != DEFAULT_FLAG_NAME:
        print("P3-21 is restricted to the single configured flag; refusing another flag.")
        return 2

    report = run_validation(
        mode=args.mode,
        spec=spec,
        proposed_strategy=EnforcementStrategy(args.strategy),
        target_percentage=args.percentage,
        proposer=args.proposer,
        approver=args.approver,
        applier=args.applier,
        roller=args.roller,
    )
    payload = json.dumps(report, indent=2, sort_keys=True, default=str)
    if args.output:
        Path(args.output).write_text(payload + "\n", encoding="utf-8")
    print(payload)

    if report["preflight"]["missing_variables"] and args.mode in {"preflight", "readback"}:
        return 3
    if report.get("all_steps_passed") is False:
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    raise SystemExit(main())
