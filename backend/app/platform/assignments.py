"""Cached, write-once experiment identity assignments.

The resolver is called at most once per ``(experiment_id, identity_id)``. The
cached row records the configuration fingerprint that was active at resolution
time; a later configuration change never silently reassigns an identity. Flag
failures are surfaced and never replaced by a local fallback in flagsmith mode.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..schemas import SourceTag
from ..integrations.flagsmith.models import AssignmentRequest, FlagAssignment
from ..integrations.flagsmith.resolver import AssignmentResolver
from ..integrations.flagsmith.spec import default_flag_spec
from .errors import (
    AssignmentConfigurationChangedError,
    AssignmentResolutionFailedError,
    ExperimentNotFoundError,
)
from .models import AssignmentRecord
from .repositories import ExperimentRepository

__all__ = ["AssignmentCacheService"]


class AssignmentCacheService:
    """Resolve and persist one authoritative assignment per identity."""

    def __init__(
        self,
        resolver: AssignmentResolver,
        *,
        flag_name: str | None = None,
        environment_ref: str | None = None,
    ) -> None:
        self._resolver = resolver
        spec = default_flag_spec()
        self._flag_name = flag_name or spec.flag_name
        self._environment_ref = environment_ref or spec.environment_ref
        self._variants = tuple(item.value for item in spec.variants)

    def get_cached(
        self,
        db: SQLSession,
        *,
        experiment_id: str,
        identity_id: str,
    ) -> AssignmentRecord | None:
        return db.exec(
            select(AssignmentRecord).where(
                AssignmentRecord.experiment_id == experiment_id,
                AssignmentRecord.identity_id == identity_id,
            )
        ).first()

    def resolve(
        self,
        db: SQLSession,
        *,
        experiment_id: str,
        identity_id: str,
        config_fingerprint: str,
        source: SourceTag | str = SourceTag.EXPERIMENT,
    ) -> AssignmentRecord:
        """Return the cached assignment or resolve and persist it once.

        ``source`` is sent as a Flagsmith identity trait and is part of the
        persisted record. A cached assignment from another source is never
        reused for an unrelated session.
        """

        source_value = SourceTag(source)
        if ExperimentRepository(db).get(experiment_id) is None:
            raise ExperimentNotFoundError(experiment_id)

        cached = self.get_cached(
            db, experiment_id=experiment_id, identity_id=identity_id
        )
        if cached is not None:
            self._check_fingerprint(cached, config_fingerprint, experiment_id)
            if cached.source is not source_value:
                raise AssignmentConfigurationChangedError(experiment_id)
            return cached

        request = AssignmentRequest(
            experiment_id=identity_id,
            flag_name=self._flag_name,
            environment_ref=self._environment_ref,
            source=source_value,
            supported_variants=self._variants,
        )
        try:
            assignment: FlagAssignment = self._resolver.resolve(request)
        except Exception:
            # Never expose SDK exceptions, credentials or raw responses.
            raise AssignmentResolutionFailedError(experiment_id) from None
        if assignment.variant.value not in self._variants:
            # A stub/broken resolver returning a supported-but-not-allowed
            # variant must not silently become a session assignment.
            raise AssignmentResolutionFailedError(experiment_id)

        record = AssignmentRecord(
            experiment_id=experiment_id,
            identity_id=identity_id,
            flag_name=assignment.flag_name,
            variant=assignment.variant,
            source=source_value,
            resolver_source=assignment.source.value,
            environment_fingerprint=assignment.environment_fingerprint,
            assignment_fingerprint=assignment.fingerprint,
            config_fingerprint=config_fingerprint,
            resolver_version=assignment.resolver_version,
            resolved_at=datetime.fromisoformat(assignment.resolved_at),
        )
        try:
            db.add(record)
            db.commit()
            db.refresh(record)
        except IntegrityError:
            db.rollback()
            winner = self.get_cached(
                db, experiment_id=experiment_id, identity_id=identity_id
            )
            if winner is None:
                raise AssignmentResolutionFailedError(experiment_id) from None
            self._check_fingerprint(winner, config_fingerprint, experiment_id)
            if winner.source is not source_value:
                raise AssignmentConfigurationChangedError(experiment_id)
            return winner
        return record

    @staticmethod
    def _check_fingerprint(
        cached: AssignmentRecord, config_fingerprint: str, experiment_id: str
    ) -> None:
        if cached.config_fingerprint != config_fingerprint:
            raise AssignmentConfigurationChangedError(experiment_id)
