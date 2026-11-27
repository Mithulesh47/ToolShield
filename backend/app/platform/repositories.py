"""SQLModel repositories for platform records.

Repositories own SQL/query construction and never commit. Services own the
unit of work, which keeps session creation, tool-call recording and event
emission transactional.
"""

from __future__ import annotations

from typing import Sequence

from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..schemas import EnforcementStrategy, SessionStatus, SourceTag
from .models import (
    Event,
    Experiment,
    ExperimentStatus,
    SessionRecord,
    ToolCall,
    utc_now,
)

__all__ = [
    "EventRepository",
    "ExperimentRepository",
    "SessionRepository",
    "ToolCallRepository",
]


class ExperimentRepository:
    def __init__(self, session: SQLSession) -> None:
        self._session = session

    def get(self, experiment_id: str) -> Experiment | None:
        return self._session.get(Experiment, experiment_id)

    def list(self) -> Sequence[Experiment]:
        return self._session.exec(
            select(Experiment).order_by(Experiment.created_at, Experiment.id)
        ).all()

    def add(
        self,
        *,
        experiment_id: str,
        name: str,
        description: str = "",
        status: ExperimentStatus = ExperimentStatus.CREATED,
        config_json: str = "{}",
        source: SourceTag = SourceTag.EXPERIMENT,
    ) -> Experiment:
        record = Experiment(
            id=experiment_id,
            name=name,
            description=description,
            status=status,
            config_json=config_json,
            source=SourceTag(source),
        )
        self._session.add(record)
        self._session.flush()
        return record


class SessionRepository:
    def __init__(self, session: SQLSession) -> None:
        self._session = session

    def get(self, session_id: str) -> SessionRecord | None:
        return self._session.get(SessionRecord, session_id)

    def list(
        self,
        *,
        experiment_id: str | None = None,
        identity_id: str | None = None,
        variant: EnforcementStrategy | None = None,
        source: SourceTag | None = None,
        status: SessionStatus | None = None,
    ) -> Sequence[SessionRecord]:
        statement = select(SessionRecord)
        if experiment_id is not None:
            statement = statement.where(
                SessionRecord.experiment_id == experiment_id
            )
        if identity_id is not None:
            statement = statement.where(SessionRecord.identity_id == identity_id)
        if variant is not None:
            statement = statement.where(SessionRecord.variant == variant)
        if source is not None:
            statement = statement.where(SessionRecord.source == source)
        if status is not None:
            statement = statement.where(SessionRecord.status == status)
        statement = statement.order_by(
            SessionRecord.started_at, SessionRecord.id
        )
        return self._session.exec(statement).all()

    def add(
        self,
        *,
        experiment_id: str,
        identity_id: str,
        variant: EnforcementStrategy,
        source: SourceTag,
        status: SessionStatus = SessionStatus.CREATED,
    ) -> SessionRecord:
        record = SessionRecord(
            experiment_id=experiment_id,
            identity_id=identity_id,
            variant=variant,
            source=source,
            status=status,
        )
        self._session.add(record)
        self._session.flush()
        return record

    def set_status(
        self, session_id: str, status: SessionStatus
    ) -> SessionRecord | None:
        """Set a session's lifecycle status (used by batch execution)."""

        record = self.get(session_id)
        if record is None:
            return None
        record.status = status
        if status is SessionStatus.COMPLETED:
            record.completed_at = utc_now()
        self._session.add(record)
        self._session.flush()
        return record


class ToolCallRepository:
    def __init__(self, session: SQLSession) -> None:
        self._session = session

    def get(self, tool_call_id: str) -> ToolCall | None:
        return self._session.get(ToolCall, tool_call_id)

    def list_for_session(self, session_id: str) -> Sequence[ToolCall]:
        return self._session.exec(
            select(ToolCall)
            .where(ToolCall.session_id == session_id)
            .order_by(ToolCall.created_at, ToolCall.id)
        ).all()

    def add(
        self,
        *,
        session_id: str,
        tool_name: str,
        operation: str,
        normalized_route: str,
        normalized_args_hash: str,
        decision,
        denial_reason: str | None,
        executed: bool,
        source: SourceTag = SourceTag.EXPERIMENT,
    ) -> ToolCall:
        record = ToolCall(
            session_id=session_id,
            tool_name=tool_name,
            operation=operation,
            normalized_route=normalized_route,
            normalized_args_hash=normalized_args_hash,
            decision=decision,
            denial_reason=denial_reason,
            executed=executed,
            source=SourceTag(source),
        )
        self._session.add(record)
        self._session.flush()
        return record


class EventRepository:
    def __init__(self, session: SQLSession) -> None:
        self._session = session

    def get(self, event_id: str) -> Event | None:
        return self._session.get(Event, event_id)

    def get_by_idempotency_key(self, key: str) -> Event | None:
        return self._session.exec(
            select(Event).where(Event.idempotency_key == key)
        ).first()

    def get_by_metric(self, session_id: str, event_name) -> Event | None:
        """Return the single event for one metric in one session, if any."""

        return self._session.exec(
            select(Event).where(
                Event.session_id == session_id,
                Event.event_name == event_name,
            )
        ).first()

    def list_for_session(self, session_id: str) -> Sequence[Event]:
        return self._session.exec(
            select(Event)
            .where(Event.session_id == session_id)
            .order_by(Event.created_at, Event.id)
        ).all()

    def add(
        self,
        *,
        session_id: str,
        event_name,
        source: SourceTag,
        payload: dict,
        idempotency_key: str | None,
    ) -> Event:
        record = Event(
            session_id=session_id,
            event_name=event_name,
            source=source,
            payload=payload,
            idempotency_key=idempotency_key,
        )
        self._session.add(record)
        self._session.flush()
        return record
