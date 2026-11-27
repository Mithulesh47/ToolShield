"""Operator-controlled rollout and rollback of enforcement strategies.

No strategy is promoted automatically. Every state-changing action requires an
explicit approval confirmation and an actor string; the resulting flag change is
verified externally before success is persisted. Rollback restores the snapshot
captured before the rollout and is always written to the append-only audit log.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..integrations.flagsmith.admin import (
    FlagsmithAdminClient,
    FlagStateSnapshot,
)
from ..integrations.flagsmith.spec import FlagSpecification, default_flag_spec
from ..schemas import EnforcementStrategy
from .errors import (
    ExperimentNotFoundError,
    RolloutApprovalRequiredError,
    RolloutInvalidTransitionError,
    RolloutNotFoundError,
    RolloutVerificationError,
)
from .models import Rollout, RolloutEvent, RolloutStatus, utc_now
from .repositories import ExperimentRepository

__all__ = ["RolloutService"]


class RolloutService:
    """Manage rollout lifecycle with auditable, verified flag changes."""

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
        if record is None:
            raise RolloutNotFoundError(rollout_id)
        return record

    def list(
        self, db: SQLSession, *, experiment_id: str | None = None
    ) -> list[Rollout]:
        statement = select(Rollout)
        if experiment_id:
            statement = statement.where(Rollout.experiment_id == experiment_id)
        return list(
            db.exec(statement.order_by(Rollout.created_at, Rollout.id)).all()
        )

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

    def create(
        self,
        db: SQLSession,
        *,
        experiment_id: str,
        current_strategy: EnforcementStrategy,
        proposed_strategy: EnforcementStrategy,
        flag_name: str | None = None,
        current_percentage: float = 0.0,
        target_percentage: float = 100.0,
        rationale: str = "",
        operator: str = "",
        evidence: Mapping[str, Any] | None = None,
    ) -> Rollout:
        if ExperimentRepository(db).get(experiment_id) is None:
            raise ExperimentNotFoundError(experiment_id)
        if current_strategy is proposed_strategy:
            raise RolloutInvalidTransitionError(
                current_strategy.value, "propose identical strategy"
            )
        if not 0 <= current_percentage <= 100 or not 0 <= target_percentage <= 100:
            raise RolloutInvalidTransitionError("invalid", "create")
        before = self._read_snapshot()
        record = Rollout(
            experiment_id=experiment_id,
            flag_name=flag_name or self._spec.flag_name,
            current_strategy=current_strategy,
            proposed_strategy=proposed_strategy,
            current_percentage=current_percentage,
            target_percentage=target_percentage,
            status=RolloutStatus.DRAFT,
            approval_status="not_requested",
            operator=operator,
            rationale=rationale,
            evidence_json=json.dumps(
                dict(evidence or {}), sort_keys=True, separators=(",", ":"), default=str
            ),
            flag_state_before_json=json.dumps(
                before.to_dict(), sort_keys=True, separators=(",", ":")
            )
            if before is not None
            else "{}",
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        self._event(
            db,
            record,
            action="created",
            actor=operator,
            reason=rationale,
            to_state=RolloutStatus.DRAFT.value,
            before=record.flag_state_before_json,
        )
        return record

    def update(
        self,
        db: SQLSession,
        rollout_id: str,
        *,
        current_percentage: float | None = None,
        target_percentage: float | None = None,
        rationale: str | None = None,
        operator: str | None = None,
    ) -> Rollout:
        record = self.get(db, rollout_id)
        if record.status not in (
            RolloutStatus.DRAFT,
            RolloutStatus.PENDING_APPROVAL,
        ):
            raise RolloutInvalidTransitionError(record.status.value, "update")
        if current_percentage is not None:
            if not 0 <= current_percentage <= 100:
                raise RolloutInvalidTransitionError("invalid", "update")
            record.current_percentage = current_percentage
        if target_percentage is not None:
            if not 0 <= target_percentage <= 100:
                raise RolloutInvalidTransitionError("invalid", "update")
            record.target_percentage = target_percentage
        if rationale is not None:
            record.rationale = rationale
        if operator is not None:
            record.operator = operator
        record.updated_at = utc_now()
        db.add(record)
        db.commit()
        db.refresh(record)
        self._event(
            db,
            record,
            action="updated",
            actor=operator or record.operator,
            reason="configuration updated",
            from_state=record.status.value,
            to_state=record.status.value,
        )
        return record

    def request_approval(
        self, db: SQLSession, rollout_id: str, *, actor: str, reason: str = ""
    ) -> Rollout:
        record = self.get(db, rollout_id)
        if record.status is not RolloutStatus.DRAFT:
            raise RolloutInvalidTransitionError(record.status.value, "request_approval")
        record.status = RolloutStatus.PENDING_APPROVAL
        record.approval_status = "pending"
        record.updated_at = utc_now()
        db.add(record)
        db.commit()
        db.refresh(record)
        self._event(
            db,
            record,
            action="approval_requested",
            actor=actor,
            reason=reason,
            from_state=RolloutStatus.DRAFT.value,
            to_state=RolloutStatus.PENDING_APPROVAL.value,
        )
        return record

    def approve(
        self,
        db: SQLSession,
        rollout_id: str,
        *,
        actor: str,
        reason: str = "",
        explicit_approval: bool = False,
    ) -> Rollout:
        record = self.get(db, rollout_id)
        if record.status not in (
            RolloutStatus.PENDING_APPROVAL,
            RolloutStatus.APPROVED,
        ):
            raise RolloutInvalidTransitionError(record.status.value, "approve")
        if not explicit_approval or not actor.strip():
            raise RolloutApprovalRequiredError(rollout_id)
        record.status = RolloutStatus.APPROVED
        record.approval_status = "approved"
        record.approved_by = actor.strip()
        record.approved_at = utc_now()
        record.operator = actor.strip() or record.operator
        record.updated_at = utc_now()
        db.add(record)
        db.commit()
        db.refresh(record)
        self._event(
            db,
            record,
            action="approved",
            actor=actor,
            reason=reason,
            from_state=RolloutStatus.PENDING_APPROVAL.value,
            to_state=RolloutStatus.APPROVED.value,
        )
        return record

    def start(
        self,
        db: SQLSession,
        rollout_id: str,
        *,
        actor: str,
        reason: str = "",
        explicit_approval: bool = False,
        expected_target_percentage: float | None = None,
    ) -> Rollout:
        record = self.get(db, rollout_id)
        if record.status is not RolloutStatus.APPROVED:
            raise RolloutInvalidTransitionError(record.status.value, "start")
        if not explicit_approval or record.approval_status != "approved":
            raise RolloutApprovalRequiredError(rollout_id)
        if (
            expected_target_percentage is not None
            and expected_target_percentage != record.target_percentage
        ):
            raise RolloutInvalidTransitionError("percentage mismatch", "start")
        if self._admin is None:
            self._fail(db, record, actor, reason or "flagsmith is not configured")
            raise RolloutVerificationError(rollout_id)
        try:
            before = self._admin.read_flag_state(self._spec)
            weights = self._allocation_for(
                record.proposed_strategy, record.target_percentage, before
            )
            confirmed = self._admin.set_allocation(self._spec, weights)
        except Exception:
            self._fail(db, record, actor, reason or "external flag update failed")
            raise RolloutVerificationError(rollout_id) from None
        record.status = (
            RolloutStatus.COMPLETED
            if record.target_percentage >= 100.0
            else RolloutStatus.ACTIVE
        )
        record.current_percentage = record.target_percentage
        record.flag_state_before_json = json.dumps(
            before.to_dict(), sort_keys=True, separators=(",", ":")
        )
        record.flag_state_after_json = json.dumps(
            confirmed.to_dict(), sort_keys=True, separators=(",", ":")
        )
        record.started_at = utc_now()
        if record.status is RolloutStatus.COMPLETED:
            record.completed_at = utc_now()
        record.updated_at = utc_now()
        db.add(record)
        db.commit()
        db.refresh(record)
        self._event(
            db,
            record,
            action="started",
            actor=actor,
            reason=reason,
            from_state=RolloutStatus.APPROVED.value,
            to_state=record.status.value,
            after=record.flag_state_after_json,
            verified=True,
        )
        return record

    def pause(
        self, db: SQLSession, rollout_id: str, *, actor: str, reason: str = ""
    ) -> Rollout:
        record = self.get(db, rollout_id)
        if record.status is not RolloutStatus.ACTIVE:
            raise RolloutInvalidTransitionError(record.status.value, "pause")
        self._restore(db, record, actor, reason, RolloutStatus.PAUSED, "paused")
        return record

    def rollback(
        self, db: SQLSession, rollout_id: str, *, actor: str, reason: str = ""
    ) -> Rollout:
        record = self.get(db, rollout_id)
        if record.status not in (
            RolloutStatus.ACTIVE,
            RolloutStatus.PAUSED,
            RolloutStatus.COMPLETED,
            RolloutStatus.FAILED,
            RolloutStatus.ROLLED_BACK,
        ):
            raise RolloutInvalidTransitionError(record.status.value, "rollback")
        self._restore(
            db, record, actor, reason, RolloutStatus.ROLLED_BACK, "rolled_back"
        )
        return record

    # -- internals ---------------------------------------------------------

    def _read_snapshot(self) -> FlagStateSnapshot | None:
        if self._admin is None:
            return None
        try:
            return self._admin.read_flag_state(self._spec)
        except Exception:
            return None

    def _allocation_for(
        self,
        proposed: EnforcementStrategy,
        percentage: float,
        snapshot: FlagStateSnapshot,
    ) -> dict[str, float]:
        previous = snapshot.weights()
        others = {
            key: value
            for key, value in previous.items()
            if key != self._key_for(proposed)
        }
        total_others = sum(others.values()) or float(len(others))
        remaining = 100.0 - percentage
        weights = {key: value / total_others * remaining for key, value in others.items()}
        weights[self._key_for(proposed)] = percentage
        return weights

    def _key_for(self, strategy: EnforcementStrategy) -> str:
        for variant in self._spec.variants:
            if variant.value is strategy:
                return variant.key
        raise RolloutVerificationError("unknown strategy")

    def _restore(
        self,
        db: SQLSession,
        record: Rollout,
        actor: str,
        reason: str,
        target: RolloutStatus,
        action: str,
    ) -> None:
        if self._admin is None:
            self._fail(db, record, actor, reason or "flagsmith is not configured")
            raise RolloutVerificationError(record.id)
        try:
            snapshot = FlagStateSnapshot(**json.loads(record.flag_state_before_json))
            if not snapshot.weights():
                raise ValueError("no verified previous flag state available")
            confirmed = self._admin.set_allocation(self._spec, snapshot.weights())
        except Exception:
            self._fail(db, record, actor, reason or "rollback verification failed")
            raise RolloutVerificationError(record.id) from None
        from_state = record.status.value
        record.status = target
        record.current_percentage = snapshot.weights().get(
            self._key_for(record.current_strategy), 0.0
        )
        record.flag_state_after_json = json.dumps(
            confirmed.to_dict(), sort_keys=True, separators=(",", ":")
        )
        record.completed_at = utc_now()
        record.updated_at = utc_now()
        db.add(record)
        db.commit()
        db.refresh(record)
        self._event(
            db,
            record,
            action=action,
            actor=actor,
            reason=reason,
            from_state=from_state,
            to_state=target.value,
            after=record.flag_state_after_json,
            verified=True,
        )

    def _fail(
        self, db: SQLSession, record: Rollout, actor: str, reason: str
    ) -> None:
        from_state = record.status.value
        record.status = RolloutStatus.FAILED
        record.updated_at = utc_now()
        db.add(record)
        db.commit()
        self._event(
            db,
            record,
            action="external_verification_failed",
            actor=actor,
            reason=reason,
            from_state=from_state,
            to_state=RolloutStatus.FAILED.value,
            verified=False,
        )

    @staticmethod
    def _event(
        db: SQLSession,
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
        event = RolloutEvent(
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
        db.add(event)
        db.commit()
        return event
