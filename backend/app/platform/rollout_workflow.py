"""Human-approved rollout workflow for ``toolshield_enforcement_strategy``.

States are ``PROPOSED -> APPROVED -> APPLIED -> ROLLED_BACK``. Proposal and
approval only read the provider: the single explicit apply operation is the
only path that writes a flag. Every transition is written to the append-only
audit table, and every write is preceded by an atomic conditional claim so two
concurrent workers cannot mutate the same rollout.

Provider outcomes are explicit. A rejected write is ``failed``; a timeout or
any result that cannot be confirmed is ``uncertain``. Success is persisted only
after the provider's read-back matches the exact proposed configuration.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from sqlalchemy import update
from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..integrations.flagsmith.admin import (
    FlagsmithAdminClient,
    FlagsmithAPIError,
    FlagsmithAPITimeoutError,
    FlagStateSnapshot,
)
from ..integrations.flagsmith.spec import FlagSpecification, default_flag_spec
from ..schemas import EnforcementStrategy
from .errors import (
    ExperimentNotFoundError,
    PlatformError,
    RolloutApprovalRequiredError,
    RolloutConfigurationChangedError,
    RolloutConfigurationError,
    RolloutInvalidTransitionError,
    RolloutNotFoundError,
    RolloutProviderRejectedError,
    RolloutProviderUnavailableError,
    RolloutUncertainError,
    RolloutVerificationError,
)
from .models import (
    Rollout,
    RolloutEvent,
    RolloutStatus,
    RolloutWorkflowState,
    utc_now,
)
from .repositories import ExperimentRepository
from .rollout_config import (
    FlagConfig,
    allocation_for,
    config_from_json,
    diff_configurations,
    validate_live_config,
    validate_target,
)

__all__ = ["RolloutWorkflowService"]

_STATE = RolloutWorkflowState


def _snapshot_json(snapshot: FlagStateSnapshot) -> str:
    return json.dumps(snapshot.to_dict(), sort_keys=True, separators=(",", ":"))


def _evidence(record: Rollout) -> dict[str, Any]:
    try:
        payload = json.loads(record.evidence_json)
        return payload if isinstance(payload, dict) else {}
    except (ValueError, TypeError):
        return {}


class RolloutWorkflowService:
    """Approval-controlled, audited and idempotently guarded rollout lifecycle."""

    def __init__(
        self,
        *,
        admin_client: FlagsmithAdminClient | None,
        spec: FlagSpecification | None = None,
    ) -> None:
        self._admin = admin_client
        self._spec = spec or default_flag_spec()

    # -- reads -------------------------------------------------------------

    def get(self, db: SQLSession, rollout_id: str) -> Rollout:
        record = db.get(Rollout, rollout_id)
        if record is None or record.workflow != "proposal":
            raise RolloutNotFoundError(rollout_id)
        return record

    def list(
        self, db: SQLSession, *, experiment_id: str | None = None
    ) -> list[Rollout]:
        statement = select(Rollout).where(Rollout.workflow == "proposal")
        if experiment_id:
            statement = statement.where(Rollout.experiment_id == experiment_id)
        return list(db.exec(statement.order_by(Rollout.created_at, Rollout.id)).all())

    def history(self, db: SQLSession, rollout_id: str) -> list[RolloutEvent]:
        self.get(db, rollout_id)
        return list(
            db.exec(
                select(RolloutEvent)
                .where(RolloutEvent.rollout_id == rollout_id)
                .order_by(RolloutEvent.created_at, RolloutEvent.id)
            ).all()
        )

    # -- writes ------------------------------------------------------------

    def propose(
        self,
        db: SQLSession,
        *,
        experiment_id: str,
        proposed_strategy: EnforcementStrategy,
        target_percentage: float,
        actor: str,
        flag_name: str | None = None,
        rationale: str = "",
        evidence: Mapping[str, Any] | None = None,
    ) -> Rollout:
        """Validate the live flag, persist an exact diff, and write nothing."""

        if ExperimentRepository(db).get(experiment_id) is None:
            raise ExperimentNotFoundError(experiment_id)
        creator = actor.strip()
        if not creator:
            raise RolloutConfigurationError("proposal creator is required")
        if flag_name is not None and flag_name.strip() != self._spec.flag_name:
            raise RolloutConfigurationError("only the configured enforcement flag may be modified")
        validate_target(self._spec, proposed_strategy, target_percentage)

        snapshot = self._read_live()
        before = validate_live_config(snapshot, self._spec)
        weights = allocation_for(proposed_strategy, target_percentage, self._spec, snapshot)
        after = FlagConfig.from_weights(self._spec, weights, enabled=before.enabled)
        diff = diff_configurations(before, after)
        if not diff.changed:
            raise RolloutConfigurationError("proposal does not change the flag configuration")

        current_key = max(sorted(before.weights()), key=lambda key: before.weights()[key])
        record = Rollout(
            experiment_id=experiment_id,
            flag_name=self._spec.flag_name,
            current_strategy=self._spec.value_by_key(current_key),
            proposed_strategy=proposed_strategy,
            current_percentage=before.weights()[current_key],
            target_percentage=target_percentage,
            status=RolloutStatus.DRAFT,
            workflow="proposal",
            workflow_state=_STATE.PROPOSED.value,
            approval_status="pending",
            creator=creator,
            operator=creator,
            rationale=rationale,
            evidence_json=json.dumps(
                {
                    **dict(evidence or {}),
                    "proposed_configuration": after.to_dict(),
                    "configuration_diff": diff.to_dict(),
                },
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ),
            flag_state_before_json=_snapshot_json(snapshot),
            proposed_config_json=after.to_json(),
            config_diff_json=diff.to_json(),
            provider_status="not_attempted",
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        self._append_event(
            db,
            record,
            action="proposed",
            actor=creator,
            reason=rationale,
            from_state=None,
            to_state=_STATE.PROPOSED.value,
            before=before.to_json(),
            after=after.to_json(),  # proposed only; no flag write occurred
        )
        return record

    def approve(
        self,
        db: SQLSession,
        rollout_id: str,
        *,
        actor: str,
        confirm: bool,
        reason: str = "",
    ) -> Rollout:
        """Approve a proposal. This never writes to Flagsmith."""

        record = self.get(db, rollout_id)
        approver = actor.strip()
        if not confirm or not approver:
            raise RolloutApprovalRequiredError(rollout_id)
        state = record.workflow_state
        if state == _STATE.APPROVED.value:
            # Idempotent repeat by the same approver: no new write or audit row.
            if record.approved_by == approver:
                return record
            raise RolloutInvalidTransitionError(str(state), "approve")
        if state != _STATE.PROPOSED.value:
            raise RolloutInvalidTransitionError(str(state), "approve")

        # Re-validate against the live provider, but only read it.
        snapshot = self._read_live()
        original = config_from_json(record.flag_state_before_json)
        if validate_live_config(snapshot, self._spec).to_dict() != original.to_dict():
            self._audit_without_transition(
                db, record, action="approval_rejected", actor=approver,
                reason="live flag configuration changed", verified=False
            )
            raise RolloutConfigurationChangedError(rollout_id)
        proposed = config_from_json(record.proposed_config_json)
        if not diff_configurations(original, proposed).changed:
            raise RolloutConfigurationError("proposal no longer changes the flag configuration")

        statement = (
            update(Rollout)
            .where(
                Rollout.id == rollout_id,
                Rollout.workflow == "proposal",
                Rollout.workflow_state == _STATE.PROPOSED.value,
                Rollout.operation_lock.is_(None),
            )
            .values(
                workflow_state=_STATE.APPROVED.value,
                approval_status="approved",
                approved_by=approver,
                approved_at=utc_now(),
                status=RolloutStatus.APPROVED,
                updated_at=utc_now(),
            )
        )
        event = self._event(
            record,
            action="approved",
            actor=approver,
            reason=reason or "approval only; no flag change applied",
            from_state=_STATE.PROPOSED.value,
            to_state=_STATE.APPROVED.value,
            before=original.to_json(),
            after=proposed.to_json(),
            verified=False,
        )
        self._commit_transition(db, statement, event, rollout_id, "approve")
        db.refresh(record)
        return record

    def apply(
        self,
        db: SQLSession,
        rollout_id: str,
        *,
        actor: str,
        confirm: bool,
        reason: str = "",
        expected_target_percentage: float | None = None,
    ) -> Rollout:
        """Apply an approved proposal: the only operation that writes the flag."""

        record = self.get(db, rollout_id)
        applier = actor.strip()
        if not applier or not confirm:
            raise RolloutApprovalRequiredError(rollout_id)
        state = record.workflow_state
        if state != _STATE.APPROVED.value:
            raise RolloutInvalidTransitionError(str(state), "apply")
        if record.approval_status != "approved" or not record.approved_by:
            raise RolloutApprovalRequiredError(rollout_id)
        if (
            expected_target_percentage is not None
            and expected_target_percentage != record.target_percentage
        ):
            raise RolloutConfigurationError("expected target percentage does not match the proposal")

        original = config_from_json(record.flag_state_before_json)
        proposed = config_from_json(record.proposed_config_json)
        snapshot = self._read_live()
        if validate_live_config(snapshot, self._spec).to_dict() != original.to_dict():
            self._fail_before_write(
                db, record, applier, reason, "live flag configuration changed",
                "precondition_failed", RolloutConfigurationChangedError(rollout_id)
            )

        statement = (
            update(Rollout)
            .where(
                Rollout.id == rollout_id,
                Rollout.workflow == "proposal",
                Rollout.workflow_state == _STATE.APPROVED.value,
                Rollout.operation_lock.is_(None),
            )
            .values(
                workflow_state=_STATE.APPLYING.value,
                operation_lock="applying",
                provider_status="in_progress",
                applied_by=applier,
                updated_at=utc_now(),
            )
        )
        event = self._event(
            record,
            action="apply_started",
            actor=applier,
            reason=reason,
            from_state=_STATE.APPROVED.value,
            to_state=_STATE.APPLYING.value,
            before=original.to_json(),
            after=proposed.to_json(),
        )
        self._commit_transition(db, statement, event, rollout_id, "apply")
        db.refresh(record)

        try:
            confirmed_snapshot = self._admin.set_allocation(self._spec, proposed.weights())
        except FlagsmithAPITimeoutError:
            self._finalize_failure(
                db, record, _STATE.APPLYING, _STATE.UNCERTAIN, "apply_uncertain",
                applier, reason, "provider timeout; result not confirmed", "uncertain",
            )
            raise RolloutUncertainError(rollout_id) from None
        except FlagsmithAPIError as exc:
            self._finalize_failure(
                db, record, _STATE.APPLYING, _STATE.FAILED, "apply_rejected",
                applier, reason, str(exc), "rejected",
            )
            raise RolloutProviderRejectedError(rollout_id) from None
        except Exception as exc:
            self._finalize_failure(
                db, record, _STATE.APPLYING, _STATE.FAILED, "apply_failed",
                applier, reason, type(exc).__name__, "failed",
            )
            raise RolloutVerificationError(rollout_id) from None

        confirmed = self._confirmed_config(confirmed_snapshot)
        if confirmed.to_dict() != proposed.to_dict():
            self._finalize_failure(
                db, record, _STATE.APPLYING, _STATE.FAILED, "apply_unverified",
                applier, reason, "provider read-back differs from the proposal",
                "verification_failed",
            )
            raise RolloutVerificationError(rollout_id)

        mirror = (
            RolloutStatus.COMPLETED
            if record.target_percentage >= 100.0
            else RolloutStatus.ACTIVE
        )
        statement = (
            update(Rollout)
            .where(
                Rollout.id == rollout_id,
                Rollout.workflow_state == _STATE.APPLYING.value,
                Rollout.operation_lock == "applying",
            )
            .values(
                workflow_state=_STATE.APPLIED.value,
                operation_lock=None,
                provider_status="verified",
                provider_detail=None,
                status=mirror,
                flag_state_after_json=_snapshot_json(confirmed_snapshot),
                current_percentage=record.target_percentage,
                applied_at=utc_now(),
                started_at=utc_now(),
                updated_at=utc_now(),
            )
        )
        event = self._event(
            record,
            action="applied",
            actor=applier,
            reason=reason,
            from_state=_STATE.APPLYING.value,
            to_state=_STATE.APPLIED.value,
            before=original.to_json(),
            after=proposed.to_json(),
            verified=True,
        )
        self._commit_transition(db, statement, event, rollout_id, "apply")
        db.refresh(record)
        return record

    def rollback(
        self,
        db: SQLSession,
        rollout_id: str,
        *,
        actor: str,
        confirm: bool,
        reason: str = "",
    ) -> Rollout:
        """Restore the saved original configuration of an applied rollout."""

        record = self.get(db, rollout_id)
        operator = actor.strip()
        if not operator or not confirm:
            raise RolloutApprovalRequiredError(rollout_id)
        state = record.workflow_state
        if state != _STATE.APPLIED.value:
            raise RolloutInvalidTransitionError(str(state), "rollback")

        original_snapshot = self._saved_snapshot(record)
        original = config_from_json(record.flag_state_before_json)
        applied = config_from_json(record.flag_state_after_json)
        snapshot = self._read_live()
        if validate_live_config(snapshot, self._spec).to_dict() != applied.to_dict():
            self._fail_before_write(
                db, record, operator, reason, "live flag configuration changed",
                "precondition_failed", RolloutConfigurationChangedError(rollout_id)
            )

        statement = (
            update(Rollout)
            .where(
                Rollout.id == rollout_id,
                Rollout.workflow == "proposal",
                Rollout.workflow_state == _STATE.APPLIED.value,
                Rollout.operation_lock.is_(None),
            )
            .values(
                workflow_state=_STATE.ROLLING_BACK.value,
                operation_lock="rolling_back",
                provider_status="in_progress",
                rolled_back_by=operator,
                updated_at=utc_now(),
            )
        )
        event = self._event(
            record,
            action="rollback_started",
            actor=operator,
            reason=reason,
            from_state=_STATE.APPLIED.value,
            to_state=_STATE.ROLLING_BACK.value,
            before=applied.to_json(),
            after=original.to_json(),
        )
        self._commit_transition(db, statement, event, rollout_id, "rollback")
        db.refresh(record)

        try:
            confirmed_snapshot = self._admin.restore_flag_state(self._spec, original_snapshot)
        except FlagsmithAPITimeoutError:
            self._finalize_failure(
                db, record, _STATE.ROLLING_BACK, _STATE.UNCERTAIN, "rollback_uncertain",
                operator, reason, "provider timeout; result not confirmed", "uncertain",
            )
            raise RolloutUncertainError(rollout_id) from None
        except FlagsmithAPIError as exc:
            self._finalize_failure(
                db, record, _STATE.ROLLING_BACK, _STATE.FAILED, "rollback_rejected",
                operator, reason, str(exc), "rejected",
            )
            raise RolloutProviderRejectedError(rollout_id) from None
        except Exception as exc:
            self._finalize_failure(
                db, record, _STATE.ROLLING_BACK, _STATE.FAILED, "rollback_failed",
                operator, reason, type(exc).__name__, "failed",
            )
            raise RolloutVerificationError(rollout_id) from None

        confirmed = self._confirmed_config(confirmed_snapshot)
        if confirmed.to_dict() != original.to_dict():
            self._finalize_failure(
                db, record, _STATE.ROLLING_BACK, _STATE.FAILED, "rollback_unverified",
                operator, reason, "provider read-back differs from the saved configuration",
                "verification_failed",
            )
            raise RolloutVerificationError(rollout_id)

        statement = (
            update(Rollout)
            .where(
                Rollout.id == rollout_id,
                Rollout.workflow_state == _STATE.ROLLING_BACK.value,
                Rollout.operation_lock == "rolling_back",
            )
            .values(
                workflow_state=_STATE.ROLLED_BACK.value,
                operation_lock=None,
                provider_status="verified",
                provider_detail=None,
                status=RolloutStatus.ROLLED_BACK,
                flag_state_after_json=_snapshot_json(confirmed_snapshot),
                current_percentage=original.weights().get(
                    next(
                        key for key, weight in original.weights().items()
                        if self._spec.value_by_key(key) is record.current_strategy
                    ),
                    0.0,
                ),
                rolled_back_at=utc_now(),
                completed_at=utc_now(),
                updated_at=utc_now(),
            )
        )
        event = self._event(
            record,
            action="rolled_back",
            actor=operator,
            reason=reason,
            from_state=_STATE.ROLLING_BACK.value,
            to_state=_STATE.ROLLED_BACK.value,
            before=applied.to_json(),
            after=original.to_json(),
            verified=True,
        )
        self._commit_transition(db, statement, event, rollout_id, "rollback")
        db.refresh(record)
        return record

    # -- internals ---------------------------------------------------------

    def _read_live(self) -> FlagStateSnapshot:
        if self._admin is None:
            raise RolloutProviderUnavailableError("proposal")
        try:
            return self._admin.read_flag_state(self._spec)
        except Exception:
            raise RolloutProviderUnavailableError("proposal") from None

    def _confirmed_config(self, snapshot: FlagStateSnapshot) -> FlagConfig:
        return validate_live_config(snapshot, self._spec)

    def _saved_snapshot(self, record: Rollout) -> FlagStateSnapshot:
        try:
            return FlagStateSnapshot(**json.loads(record.flag_state_before_json))
        except (ValueError, TypeError):
            raise RolloutConfigurationError("stored original flag state is malformed") from None

    @staticmethod
    def _event(
        record: Rollout,
        *,
        action: str,
        actor: str,
        reason: str,
        from_state: str | None = None,
        to_state: str | None = None,
        before: str = "{}",
        after: str | None = None,
        verified: bool = False,
    ) -> RolloutEvent:
        return RolloutEvent(
            rollout_id=record.id,
            action=action,
            actor=actor,
            reason=reason,
            from_state=from_state,
            to_state=to_state,
            flag_state_before_json=before,
            flag_state_after_json=after or "{}",
            external_verified=verified,
        )

    @staticmethod
    def _append_event(
        db: SQLSession, record: Rollout, **kwargs: Any
    ) -> RolloutEvent:
        event = RolloutWorkflowService._event(record, **kwargs)
        db.add(event)
        db.commit()
        return event

    @staticmethod
    def _audit_without_transition(
        db: SQLSession, record: Rollout, **kwargs: Any
    ) -> None:
        RolloutWorkflowService._append_event(db, record, **kwargs)

    @staticmethod
    def _commit_transition(
        db: SQLSession,
        statement: Any,
        event: RolloutEvent,
        rollout_id: str,
        operation: str,
    ) -> None:
        result = db.exec(statement)
        if result.rowcount != 1:
            db.rollback()
            raise RolloutInvalidTransitionError(
                str(event.from_state or "unknown"), operation
            )
        db.add(event)
        db.commit()

    def _fail_before_write(
        self,
        db: SQLSession,
        record: Rollout,
        actor: str,
        reason: str,
        detail: str,
        provider_status: str,
        error: PlatformError,
    ) -> None:
        """Record a refused operation without ever calling the provider write."""

        from_state = str(record.workflow_state)
        statement = (
            update(Rollout)
            .where(
                Rollout.id == record.id,
                Rollout.workflow_state == from_state,
                Rollout.operation_lock.is_(None),
            )
            .values(
                workflow_state=_STATE.FAILED.value,
                provider_status=provider_status,
                provider_detail=detail,
                status=RolloutStatus.FAILED,
                updated_at=utc_now(),
            )
        )
        event = self._event(
            record,
            action="precondition_failed",
            actor=actor,
            reason=f"{reason}; {detail}" if reason else detail,
            from_state=from_state,
            to_state=_STATE.FAILED.value,
            before=record.flag_state_before_json,
        )
        try:
            self._commit_transition(db, statement, event, record.id, "operation")
        except RolloutInvalidTransitionError:
            pass
        db.refresh(record)
        raise error

    def _finalize_failure(
        self,
        db: SQLSession,
        record: Rollout,
        from_state: RolloutWorkflowState,
        target: RolloutWorkflowState,
        action: str,
        actor: str,
        reason: str,
        detail: str,
        provider_status: str,
    ) -> None:
        statement = (
            update(Rollout)
            .where(
                Rollout.id == record.id,
                Rollout.workflow_state == from_state.value,
                Rollout.operation_lock == from_state_claim(from_state),
            )
            .values(
                workflow_state=target.value,
                operation_lock=None,
                provider_status=provider_status,
                provider_detail=detail,
                status=RolloutStatus.FAILED,
                updated_at=utc_now(),
            )
        )
        event = self._event(
            record,
            action=action,
            actor=actor,
            reason=f"{reason}; {detail}" if reason else detail,
            from_state=from_state.value,
            to_state=target.value,
            before=record.flag_state_before_json,
            verified=False,
        )
        try:
            self._commit_transition(db, statement, event, record.id, action)
        except RolloutInvalidTransitionError:
            pass
        db.refresh(record)


def from_state_claim(state: RolloutWorkflowState) -> str:
    """Map a transient state to the operation lock used to claim it."""

    return {
        _STATE.APPLYING: "applying",
        _STATE.ROLLING_BACK: "rolling_back",
    }[state]
