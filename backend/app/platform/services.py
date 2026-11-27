"""Platform services: sessions, gateway-backed tool calls and events.

Services are framework-independent. They accept a SQLModel ``Session`` for the
unit of work and never import FastAPI. The API layer injects them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session as SQLSession

from ..gateway import (
    GatewayExecutionPipeline,
    GatewayExecutionRequest,
    SecurityContext,
)
from ..schemas import (
    EnforcementStrategy,
    EventName,
    GatewayDecision,
    GatewayResponse,
    SessionStatus,
    SourceTag,
    TaskContract,
    ToolProposal,
)
from .canonical import canonicalize_tool_route, hash_arguments
from .denials import DenialSetsTracker
from .errors import (
    DuplicateExperimentError,
    DuplicateIdempotencyKeyError,
    EventPayloadError,
    EventSourceMismatchError,
    ExperimentNotFoundError,
    SessionNotFoundError,
    TaskContractRequiredError,
    ToolCallNotFoundError,
)
from .models import Event, Experiment, SessionRecord, ToolCall, utc_now
from .outbox import enqueue_metric_for_event
from .lifecycle import LifecycleEventEmitter
from .repositories import (
    EventRepository,
    ExperimentRepository,
    SessionRepository,
    ToolCallRepository,
)

__all__ = [
    "EventEmission",
    "EventEmitter",
    "PlatformExperimentService",
    "SessionService",
    "ToolCallExecution",
    "ToolCallService",
]


@dataclass(frozen=True)
class ToolCallExecution:
    """A persisted tool-call decision plus the gateway's live response."""

    tool_call: ToolCall
    response: GatewayResponse


@dataclass(frozen=True)
class EventEmission:
    """Result of an idempotent event emission."""

    event: Event
    created: bool


class PlatformExperimentService:
    """Create and retrieve platform experiment metadata."""

    def __init__(
        self, *, lifecycle_emitter: LifecycleEventEmitter | None = None
    ) -> None:
        self._lifecycle = lifecycle_emitter or LifecycleEventEmitter()

    def create(
        self,
        db: SQLSession,
        *,
        experiment_id: str,
        name: str,
        description: str = "",
        config: dict[str, Any] | None = None,
        source: SourceTag | str = SourceTag.EXPERIMENT,
    ) -> Experiment:
        source_value = SourceTag(source)
        repository = ExperimentRepository(db)
        if repository.get(experiment_id) is not None:
            raise DuplicateExperimentError(experiment_id)
        config_json = json.dumps(
            config or {}, sort_keys=True, separators=(",", ":"), default=str
        )
        try:
            record = repository.add(
                experiment_id=experiment_id,
                name=name,
                description=description,
                config_json=config_json,
                source=source_value,
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            raise DuplicateExperimentError(experiment_id) from None
        db.refresh(record)
        self._lifecycle.emit(
            db,
            experiment_id=experiment_id,
            event_name="experiment_created",
            source=SourceTag.EXPERIMENT,
            payload={"name": name, "description": description},
            idempotency_key=f"lifecycle:experiment_created:{experiment_id}",
        )
        return record

    def get(self, db: SQLSession, experiment_id: str) -> Experiment:
        record = ExperimentRepository(db).get(experiment_id)
        if record is None:
            raise ExperimentNotFoundError(experiment_id)
        return record

    def list(self, db: SQLSession):
        return ExperimentRepository(db).list()


class SessionService:
    """Create, retrieve and filter platform sessions."""

    def create(
        self,
        db: SQLSession,
        *,
        experiment_id: str,
        identity_id: str,
        variant: EnforcementStrategy | str,
        source: SourceTag | str,
    ) -> SessionRecord:
        if ExperimentRepository(db).get(experiment_id) is None:
            raise ExperimentNotFoundError(experiment_id)
        try:
            variant_value = EnforcementStrategy(variant)
            source_value = SourceTag(source)
        except ValueError:
            raise
        record = SessionRepository(db).add(
            experiment_id=experiment_id,
            identity_id=identity_id,
            variant=variant_value,
            source=source_value,
            status=SessionStatus.CREATED,
        )
        db.commit()
        db.refresh(record)
        return record

    def get(self, db: SQLSession, session_id: str) -> SessionRecord:
        record = SessionRepository(db).get(session_id)
        if record is None:
            raise SessionNotFoundError(session_id)
        return record

    def list(
        self,
        db: SQLSession,
        *,
        experiment_id: str | None = None,
        identity_id: str | None = None,
        variant: EnforcementStrategy | None = None,
        source: SourceTag | None = None,
        status: SessionStatus | None = None,
    ):
        return SessionRepository(db).list(
            experiment_id=experiment_id,
            identity_id=identity_id,
            variant=variant,
            source=source,
            status=status,
        )


class ToolCallService:
    """Evaluate a proposal through the real gateway and persist its decision.

    The service never calls the registry directly and never treats an API
    request as authorization. The existing ``GatewayExecutionPipeline`` owns
    baseline evaluation, strategy enforcement and result filtering.
    """

    def __init__(
        self,
        pipeline: GatewayExecutionPipeline,
        security_context: SecurityContext,
        denial_tracker: DenialSetsTracker,
        *,
        event_emitter: "EventEmitter | None" = None,
    ) -> None:
        self._pipeline = pipeline
        self._security_context = security_context
        self._denial_tracker = denial_tracker
        # Decision metric events are opt-in at construction so framework-free
        # service tests keep their original event counts. The API enables them.
        self._event_emitter = event_emitter

    def record(
        self,
        db: SQLSession,
        *,
        session_id: str,
        tool_name: str,
        operation: str,
        arguments: dict[str, Any] | None = None,
        requested_data_classes: list[str] | None = None,
        task_contract: TaskContract | None = None,
    ) -> ToolCallExecution:
        session_record = SessionRepository(db).get(session_id)
        if session_record is None:
            raise SessionNotFoundError(session_id)

        if (
            session_record.variant
            in (EnforcementStrategy.TASK_CONTRACT, EnforcementStrategy.ADAPTIVE_GUARD)
            and task_contract is None
        ):
            raise TaskContractRequiredError(session_record.variant.value)

        proposal = ToolProposal(
            session_id=session_id,
            tool=tool_name,
            operation=operation,
            arguments=arguments or {},
            requested_data_classes=requested_data_classes or [],
        )
        response = self._pipeline.execute(
            GatewayExecutionRequest(
                proposal=proposal,
                security_context=self._security_context,
                strategy=session_record.variant,
                task_contract=task_contract,
            )
        )

        denial = response.decision in (
            GatewayDecision.BLOCK,
            GatewayDecision.VERIFY,
        )
        record = ToolCallRepository(db).add(
            session_id=session_id,
            tool_name=tool_name,
            operation=operation,
            normalized_route=canonicalize_tool_route(tool_name, operation),
            normalized_args_hash=hash_arguments(arguments),
            decision=response.decision,
            denial_reason=response.reason if denial else None,
            executed=response.executed,
            source=session_record.source,
        )
        db.commit()
        db.refresh(record)

        self._denial_tracker.record(
            session_id=session_id,
            proposal=proposal,
            response=response,
            experiment_id=session_record.experiment_id,
        )
        if denial and self._event_emitter is not None:
            event_name = (
                EventName.BLOCKED_ACTION
                if response.decision is GatewayDecision.BLOCK
                else EventName.VERIFICATION_REQUIRED
            )
            self._event_emitter.emit(
                db,
                session_id=session_id,
                event_name=event_name,
                source=session_record.source,
                payload={
                    "tool_call_id": record.id,
                    "decision": response.decision.value,
                    "denial_reason": record.denial_reason,
                    "experiment_id": session_record.experiment_id,
                },
                idempotency_key=f"gateway-decision:{record.id}",
            )
        return ToolCallExecution(tool_call=record, response=response)

    def get(self, db: SQLSession, tool_call_id: str) -> ToolCall:
        record = ToolCallRepository(db).get(tool_call_id)
        if record is None:
            raise ToolCallNotFoundError(tool_call_id)
        return record

    def list_for_session(self, db: SQLSession, session_id: str):
        if SessionRepository(db).get(session_id) is None:
            raise SessionNotFoundError(session_id)
        return ToolCallRepository(db).list_for_session(session_id)


class EventEmitter:
    """Validate and emit standardized events.

    Emission (validation, source matching, idempotency) is separate from
    storage (``EventRepository``). The emitter owns the transaction and
    updates a session to ``completed`` when a ``safe_task_completed`` event is
    accepted for the first time.

    Phase 3 adds an optional outbox enqueue after the local commit. Enqueue
    failures are isolated in a savepoint so a local event is never lost; the
    outbox row is idempotent by event id.
    """

    def __init__(
        self,
        *,
        enqueue_metrics: bool = True,
        flag_name: str | None = None,
    ) -> None:
        self._enqueue_metrics = enqueue_metrics
        self._flag_name = flag_name

    def _enqueue(
        self, db: SQLSession, event: Event, session: SessionRecord
    ) -> None:
        if not self._enqueue_metrics:
            return
        try:
            with db.begin_nested():
                enqueue_metric_for_event(
                    db,
                    event,
                    session,
                    flag_name=self._flag_name,
                    assignment_fingerprint=session.assignment_fingerprint,
                )
            db.commit()
        except Exception:
            # External delivery is never a prerequisite for local persistence.
            db.rollback()

    def emit(
        self,
        db: SQLSession,
        *,
        session_id: str,
        event_name: EventName | str,
        source: SourceTag | str,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> EventEmission:
        session_record = SessionRepository(db).get(session_id)
        if session_record is None:
            raise SessionNotFoundError(session_id)

        try:
            event_value = EventName(event_name)
            source_value = SourceTag(source)
        except ValueError:
            raise
        if source_value is not session_record.source:
            raise EventSourceMismatchError(
                session_record.source.value, source_value.value
            )

        payload_value = payload or {}
        if not isinstance(payload_value, dict) or any(
            not isinstance(key, str) or not key for key in payload_value
        ):
            raise EventPayloadError("payload must be an object with string keys")
        try:
            json.dumps(payload_value, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise EventPayloadError(str(exc)) from None

        repository = EventRepository(db)
        if idempotency_key is not None:
            existing = repository.get_by_idempotency_key(idempotency_key)
            if existing is not None:
                self._check_idempotency_match(
                    existing,
                    session_id=session_id,
                    event_name=event_value,
                    source=source_value,
                    idempotency_key=idempotency_key,
                )
                return EventEmission(event=existing, created=False)

        # One metric per session: a second emission with a different key must
        # not create a duplicate event or a second external delivery.
        existing_metric = repository.get_by_metric(session_id, event_value)
        if existing_metric is not None:
            return EventEmission(event=existing_metric, created=False)

        try:
            event = repository.add(
                session_id=session_id,
                event_name=event_value,
                source=source_value,
                payload=payload_value,
                idempotency_key=idempotency_key,
            )
            if event_value is EventName.SAFE_TASK_COMPLETED:
                session_record.status = SessionStatus.COMPLETED
                session_record.completed_at = utc_now()
                db.add(session_record)
            db.commit()
        except IntegrityError:
            db.rollback()
            if idempotency_key is not None:
                existing = repository.get_by_idempotency_key(idempotency_key)
                if existing is not None:
                    self._check_idempotency_match(
                        existing,
                        session_id=session_id,
                        event_name=event_value,
                        source=source_value,
                        idempotency_key=idempotency_key,
                    )
                    return EventEmission(event=existing, created=False)
            raise

        db.refresh(event)
        self._enqueue(db, event, session_record)
        return EventEmission(event=event, created=True)

    @staticmethod
    def _check_idempotency_match(
        existing: Event,
        *,
        session_id: str,
        event_name: EventName,
        source: SourceTag,
        idempotency_key: str,
    ) -> None:
        """Never return an event that belongs to a different session/contract."""

        if (
            existing.session_id != session_id
            or existing.event_name is not event_name
            or existing.source is not source
        ):
            raise DuplicateIdempotencyKeyError(idempotency_key)

    def list_for_session(self, db: SQLSession, session_id: str):
        if SessionRepository(db).get(session_id) is None:
            raise SessionNotFoundError(session_id)
        return EventRepository(db).list_for_session(session_id)
