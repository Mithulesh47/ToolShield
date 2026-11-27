"""Transactional outbox for Flagsmith metric delivery.

Local events are authoritative and are committed by ``EventEmitter`` before an
outbox row is created. If Flagsmith is unavailable the outbox row stays pending
and is retried with bounded exponential backoff. Delivery is idempotent: the
stable key is derived from the persisted event id, so replaying an emission
cannot produce a second external metric.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from pydantic import ValidationError
from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..integrations.flagsmith.metrics import (
    EventBatchReceipt,
    FlagsmithMetric,
    FlagsmithMetricsSink,
    MetricDeliveryError,
    build_metric,
    validate_experiment_metric,
)
from ..integrations.flagsmith.spec import default_flag_spec
from ..schemas import SourceTag
from .models import (
    Event,
    EventDeliveryStatus,
    OutboxEvent,
    OutboxStatus,
    SessionRecord,
    utc_now,
)

__all__ = [
    "DispatchReport",
    "OutboxDispatcher",
    "OutboxRepository",
    "enqueue_metric_for_event",
]


class OutboxRepository:
    def __init__(self, db: SQLSession) -> None:
        self._db = db

    def get_by_key(self, key: str) -> OutboxEvent | None:
        return self._db.exec(
            select(OutboxEvent).where(OutboxEvent.idempotency_key == key)
        ).first()

    def add(
        self,
        *,
        event_id: str,
        payload: FlagsmithMetric,
        idempotency_key: str,
        source: SourceTag = SourceTag.EXPERIMENT,
    ) -> OutboxEvent:
        record = OutboxEvent(
            event_id=event_id,
            target="flagsmith",
            operation="metric",
            payload_json=payload.model_dump_json(),
            idempotency_key=idempotency_key,
            status=OutboxStatus.PENDING,
            attempts=0,
            next_attempt_at=None,
            source=SourceTag(source),
        )
        self._db.add(record)
        self._db.flush()
        return record

    def list_pending(self, limit: int) -> list[OutboxEvent]:
        now = datetime.now(timezone.utc)
        statement = (
            select(OutboxEvent)
            .where(OutboxEvent.status == OutboxStatus.PENDING)
            .where(
                (OutboxEvent.next_attempt_at.is_(None))
                | (OutboxEvent.next_attempt_at <= now)
            )
            .order_by(OutboxEvent.created_at, OutboxEvent.id)
            .limit(limit)
        )
        return list(self._db.exec(statement).all())


def enqueue_metric_for_event(
    db: SQLSession,
    event: Event,
    session: SessionRecord,
    *,
    flag_name: str | None = None,
    experiment_id: str | None = None,
    variant: str | None = None,
    assignment_fingerprint: str | None = None,
) -> OutboxEvent | None:
    """Enqueue one external metric. Returns ``None`` when not eligible.

    This function only writes to the outbox table; it never raises on duplicate
    keys and never mutates the local event.
    """

    metric = build_metric(
        event,
        session,
        flag_name=flag_name or default_flag_spec().flag_name,
        experiment_id=experiment_id,
        variant=variant,
        assignment_fingerprint=assignment_fingerprint,
    )
    if metric is None:
        return None
    repository = OutboxRepository(db)
    key = f"flagsmith-metric:{event.id}"
    if repository.get_by_key(key) is not None:
        return None
    return repository.add(
        event_id=event.id,
        payload=metric,
        idempotency_key=key,
        source=SourceTag.EXPERIMENT,
    )


@dataclass(frozen=True)
class DispatchReport:
    processed: int
    sent: int
    failed: int
    deferred: int


class OutboxDispatcher:
    """Deliver pending rows, recording bounded retries without data loss."""

    def __init__(
        self,
        *,
        sink_factory: Callable[[], FlagsmithMetricsSink] | None = None,
        max_attempts: int = 5,
        backoff_seconds: int = 30,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        self._sink_factory = sink_factory or (lambda: FlagsmithMetricsSink())
        self._max_attempts = max_attempts
        self._backoff_seconds = backoff_seconds
        self._sink: FlagsmithMetricsSink | None = None

    def _sink_once(self) -> FlagsmithMetricsSink:
        if self._sink is None:
            self._sink = self._sink_factory()
        return self._sink

    @staticmethod
    def _record_receipt(row: OutboxEvent, receipt: EventBatchReceipt | None) -> None:
        """Store only bounded, non-secret receipt evidence."""

        if receipt is None:
            return
        row.receipt_status = receipt.status
        row.receipt_accepted = receipt.accepted
        row.receipt_rejected_count = len(receipt.rejected)

    def _set_event_status(
        self, db: SQLSession, row: OutboxEvent, status: EventDeliveryStatus
    ) -> None:
        """Mirror external status onto the local event, never the reverse."""

        if row.event_id is None:
            return
        event = db.get(Event, row.event_id)
        if event is not None:
            event.delivery_status = status
            db.add(event)

    def dispatch_pending(self, db: SQLSession, *, limit: int = 100) -> DispatchReport:
        if limit < 1:
            raise ValueError("limit must be positive")
        rows = OutboxRepository(db).list_pending(limit)
        sent = failed = deferred = 0
        for row in rows:
            try:
                metric = FlagsmithMetric.model_validate_json(row.payload_json)
                validate_experiment_metric(metric)
            except (ValidationError, MetricDeliveryError) as exc:
                row.attempts += 1
                row.status = OutboxStatus.FAILED
                row.last_error = type(exc).__name__
                row.delivery_status = EventDeliveryStatus.REJECTED
                self._set_event_status(db, row, EventDeliveryStatus.REJECTED)
                db.add(row)
                failed += 1
                continue
            try:
                receipt = self._sink_once().submit(metric)
            except MetricDeliveryError as exc:
                row.attempts += 1
                # Only exception type and bounded receipt counts are stored;
                # tokens, headers and response bodies are never persisted.
                row.last_error = type(exc).__name__
                self._record_receipt(row, exc.receipt)
                if exc.receipt is not None:
                    row.delivery_status = EventDeliveryStatus.REJECTED
                    self._set_event_status(db, row, EventDeliveryStatus.REJECTED)
                else:
                    row.delivery_status = EventDeliveryStatus.UNCERTAIN
                    self._set_event_status(db, row, EventDeliveryStatus.UNCERTAIN)
                if row.attempts >= self._max_attempts:
                    row.status = OutboxStatus.FAILED
                    failed += 1
                else:
                    row.status = OutboxStatus.PENDING
                    delay = self._backoff_seconds * (2 ** (row.attempts - 1))
                    row.next_attempt_at = utc_now() + timedelta(seconds=delay)
                    deferred += 1
                db.add(row)
            except Exception as exc:
                # An unexpected local failure is also uncertain: no receipt was
                # observed, so no external delivery may be claimed.
                row.attempts += 1
                row.last_error = type(exc).__name__
                row.delivery_status = EventDeliveryStatus.UNCERTAIN
                self._set_event_status(db, row, EventDeliveryStatus.UNCERTAIN)
                if row.attempts >= self._max_attempts:
                    row.status = OutboxStatus.FAILED
                    failed += 1
                else:
                    row.status = OutboxStatus.PENDING
                    delay = self._backoff_seconds * (2 ** (row.attempts - 1))
                    row.next_attempt_at = utc_now() + timedelta(seconds=delay)
                    deferred += 1
                db.add(row)
            else:
                row.status = OutboxStatus.SENT
                row.sent_at = utc_now()
                row.last_error = None
                self._record_receipt(row, receipt)
                row.delivery_status = EventDeliveryStatus.ACCEPTED
                self._set_event_status(db, row, EventDeliveryStatus.ACCEPTED)
                db.add(row)
                sent += 1
        db.commit()
        return DispatchReport(
            processed=len(rows), sent=sent, failed=failed, deferred=deferred
        )
