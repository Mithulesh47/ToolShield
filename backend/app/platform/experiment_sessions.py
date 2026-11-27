"""Experiment session lifecycle with one authoritative Flagsmith assignment.

This service is the bridge between a platform experiment session and the
existing assignment cache. It generates a unique Flagsmith identity per
session, passes the shared ``source`` trait to the resolver, resolves the
strategy at most once, and persists the assignment provenance on the session.
Subsequent gateway operations read the cached variant from the session; they
never re-evaluate the flag.

Real experiment sessions fail closed when the authoritative assignment cannot
be established. A deterministic local resolver is available for tests and
local development, but it is only accepted when explicitly enabled and is
always recorded as ``local`` provenance — it is never presented as a real
Flagsmith assignment.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..integrations.flagsmith.models import AssignmentSource
from ..integrations.flagsmith.spec import default_flag_spec
from ..schemas import EnforcementStrategy, SourceTag
from .assignments import AssignmentCacheService
from .errors import (
    AssignmentConfigurationChangedError,
    AssignmentResolutionFailedError,
    ExperimentNotFoundError,
    SessionNotFoundError,
)
from .models import AssignmentRecord, SessionRecord
from .repositories import ExperimentRepository, SessionRepository

__all__ = ["AssignedSessionVariant", "ExperimentSessionService"]


@dataclass(frozen=True)
class AssignedSessionVariant:
    """Cached assignment metadata read from a persisted session."""

    variant: EnforcementStrategy
    assignment_id: str | None
    assignment_fingerprint: str | None
    config_fingerprint: str | None
    resolver_source: str | None
    flag_name: str | None
    resolved_at: datetime | None

    @property
    def externally_assigned(self) -> bool:
        """True only when a real Flagsmith resolver produced the assignment."""

        return self.resolver_source == AssignmentSource.FLAGSMITH.value


class ExperimentSessionService:
    """Create experiment sessions from cached, write-once assignments."""

    def __init__(
        self,
        cache: AssignmentCacheService,
        *,
        allow_local_assignment: bool = False,
        identity_factory: object | None = None,
    ) -> None:
        self._cache = cache
        self._allow_local_assignment = allow_local_assignment
        self._identity_factory = identity_factory
        spec = default_flag_spec()
        self._flag_name = spec.flag_name
        self._environment_ref = spec.environment_ref

    @staticmethod
    def generate_identity() -> str:
        """Return a fresh, unique and stable Flagsmith identity.

        UUID4 makes accidental reuse across unrelated sessions negligible; the
        value is persisted on the session so it stays stable for its lifetime.
        """

        return f"toolshield-{uuid4().hex}"

    @staticmethod
    def _fingerprint(
        *, experiment_id: str, config_json: str, flag_name: str, environment_ref: str
    ) -> str:
        canonical = json.dumps(
            {
                "experiment_id": experiment_id,
                "config_json": config_json,
                "flag_name": flag_name,
                "environment_ref": environment_ref,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def create(
        self,
        db: SQLSession,
        *,
        experiment_id: str,
        config_fingerprint: str | None = None,
        identity_id: str | None = None,
    ) -> SessionRecord:
        """Resolve one assignment and persist a new experiment session atomically.

        The flag is evaluated only when no cached assignment exists for the
        generated identity. No session row is committed if resolution fails.
        """

        experiment = ExperimentRepository(db).get(experiment_id)
        if experiment is None:
            raise ExperimentNotFoundError(experiment_id)

        identity = identity_id or self._new_identity(db)
        if identity_id and self._identity_in_use(db, identity_id):
            raise AssignmentConfigurationChangedError(experiment_id)
        fingerprint = config_fingerprint or self._fingerprint(
            experiment_id=experiment_id,
            config_json=experiment.config_json,
            flag_name=self._flag_name,
            environment_ref=self._environment_ref,
        )
        was_cached = (
            self._cache.get_cached(
                db, experiment_id=experiment_id, identity_id=identity
            )
            is not None
        )
        # Explicitly pinned to the shared record source: demo/shadow callers
        # must use SessionService instead and are never assigned by a flag.
        assignment = self._cache.resolve(
            db,
            experiment_id=experiment_id,
            identity_id=identity,
            config_fingerprint=fingerprint,
            source=SourceTag.EXPERIMENT,
        )
        if not self._allow_local_assignment and (
            assignment.resolver_source != AssignmentSource.FLAGSMITH.value
        ):
            self._discard_fresh_assignment(db, assignment.id, was_cached)
            raise AssignmentResolutionFailedError(experiment_id)

        try:
            session = SessionRepository(db).add(
                experiment_id=experiment_id,
                identity_id=identity,
                variant=assignment.variant,
                source=SourceTag.EXPERIMENT,
            )
            session.assignment_id = assignment.id
            session.assignment_fingerprint = assignment.assignment_fingerprint
            session.config_fingerprint = assignment.config_fingerprint
            session.resolver_source = assignment.resolver_source
            session.flag_name = assignment.flag_name
            session.assignment_resolved_at = assignment.resolved_at
            db.add(session)
            db.commit()
        except Exception:
            db.rollback()
            self._discard_fresh_assignment(db, assignment.id, was_cached)
            raise
        db.refresh(session)
        return session

    @staticmethod
    def _discard_fresh_assignment(
        db: SQLSession, assignment_id: str, was_cached: bool
    ) -> None:
        """Remove a rejected, just-created assignment; keep cached history."""

        if was_cached:
            return
        record = db.get(AssignmentRecord, assignment_id)
        if record is not None:
            db.delete(record)
            db.commit()

    def _new_identity(self, db: SQLSession) -> str:
        if self._identity_factory is not None:
            generated = str(self._identity_factory())
        else:
            generated = self.generate_identity()
        while self._identity_in_use(db, generated):
            generated = self.generate_identity()
        return generated

    @staticmethod
    def _identity_in_use(db: SQLSession, identity: str) -> bool:
        in_sessions = db.exec(
            select(SessionRecord.id).where(SessionRecord.identity_id == identity)
        ).first()
        if in_sessions is not None:
            return True
        in_assignments = db.exec(
            select(AssignmentRecord.id).where(AssignmentRecord.identity_id == identity)
        ).first()
        return in_assignments is not None

    def assigned_variant(
        self, db: SQLSession, session_id: str
    ) -> AssignedSessionVariant:
        """Return the cached variant for a session without calling a resolver."""

        session = SessionRepository(db).get(session_id)
        if session is None:
            raise SessionNotFoundError(session_id)
        if session.assignment_id is None:
            raise AssignmentResolutionFailedError(session.experiment_id)
        return AssignedSessionVariant(
            variant=EnforcementStrategy(session.variant),
            assignment_id=session.assignment_id,
            assignment_fingerprint=session.assignment_fingerprint,
            config_fingerprint=session.config_fingerprint,
            resolver_source=session.resolver_source,
            flag_name=session.flag_name,
            resolved_at=session.assignment_resolved_at,
        )
