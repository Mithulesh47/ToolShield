"""Persisted experiment-level lifecycle events.

These events complement the session-level events emitted by ``EventEmitter``.
They share the same idempotency contract and source tags, but are stored in a
separate table because they are not associated with a single session.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..schemas import SourceTag
from .errors import (
    DuplicateIdempotencyKeyError,
    EventPayloadError,
    ExperimentNotFoundError,
)
from .models import ExperimentLifecycleEvent
from .repositories import ExperimentRepository

__all__ = ["LifecycleEmission", "LifecycleEventEmitter"]


@dataclass(frozen=True)
class LifecycleEmission:
    event: ExperimentLifecycleEvent
    created: bool


class LifecycleEventEmitter:
    """Validate and persist idempotent experiment lifecycle events."""

    def emit(
        self,
        db: SQLSession,
        *,
        experiment_id: str,
        event_name: str,
        source: SourceTag | str = SourceTag.EXPERIMENT,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> LifecycleEmission:
        if ExperimentRepository(db).get(experiment_id) is None:
            raise ExperimentNotFoundError(experiment_id)
        try:
            source_value = SourceTag(source)
        except ValueError:
            raise
        if not event_name.strip():
            raise EventPayloadError("event_name must not be blank")
        body = payload or {}
        try:
            json.dumps(body, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise EventPayloadError(str(exc)) from None

        if idempotency_key is not None:
            existing = self._by_key(db, idempotency_key)
            if existing is not None:
                self._match(existing, experiment_id, event_name, source_value, idempotency_key)
                return LifecycleEmission(event=existing, created=False)

        record = ExperimentLifecycleEvent(
            experiment_id=experiment_id,
            event_name=event_name.strip(),
            source=source_value,
            payload=body,
            idempotency_key=idempotency_key,
        )
        try:
            db.add(record)
            db.commit()
            db.refresh(record)
        except IntegrityError:
            db.rollback()
            if idempotency_key is not None:
                existing = self._by_key(db, idempotency_key)
                if existing is not None:
                    self._match(
                        existing, experiment_id, event_name, source_value, idempotency_key
                    )
                    return LifecycleEmission(event=existing, created=False)
            raise
        return LifecycleEmission(event=record, created=True)

    @staticmethod
    def _by_key(db: SQLSession, key: str) -> ExperimentLifecycleEvent | None:
        return db.exec(
            select(ExperimentLifecycleEvent).where(
                ExperimentLifecycleEvent.idempotency_key == key
            )
        ).first()

    @staticmethod
    def _match(
        existing: ExperimentLifecycleEvent,
        experiment_id: str,
        event_name: str,
        source: SourceTag,
        key: str,
    ) -> None:
        if (
            existing.experiment_id != experiment_id
            or existing.event_name != event_name.strip()
            or existing.source is not source
        ):
            raise DuplicateIdempotencyKeyError(key)
