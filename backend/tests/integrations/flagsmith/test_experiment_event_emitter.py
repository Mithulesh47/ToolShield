"""P3-08: experiment event emitter and outbox delivery tests.

Every Flagsmith submission in this module uses a MOCKED in-memory transport.
No event is sent to a real Flagsmith account and no external ingestion is
claimed. Local persistence is deliberately separated from delivery status.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.integrations.flagsmith.metrics import (
    EventBatchReceipt,
    FlagsmithMetric,
    FlagsmithMetricsSink,
    MetricDeliveryError,
    build_metric,
    validate_experiment_metric,
)
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.models import (
    Event,
    EventDeliveryStatus,
    OutboxEvent,
    OutboxStatus,
    SessionRecord,
)
from backend.app.platform.outbox import OutboxDispatcher
from backend.app.platform.services import (
    EventEmitter,
    PlatformExperimentService,
    SessionService,
)
from backend.app.schemas import EnforcementStrategy, EventName, SourceTag

SECRET = "ser.mocked-environment-key-9876"


class MockedTransport:
    """Records submissions and returns controlled receipts/errors."""

    def __init__(self, *, receipt: EventBatchReceipt | None = None, error: Exception | None = None) -> None:
        self.receipt = receipt or EventBatchReceipt(status=202, accepted=1, rejected=[])
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def post_events(self, events: list[dict[str, Any]]) -> EventBatchReceipt:
        self.calls.extend(events)
        if self.error is not None:
            raise self.error
        return self.receipt


@pytest.fixture()
def engine():
    created = create_platform_engine(":memory:")
    init_database(created)
    yield created
    created.dispose()


def make_session(engine, source: SourceTag = SourceTag.EXPERIMENT) -> str:
    with SQLSession(engine) as db:
        PlatformExperimentService().create(
            db,
            experiment_id=f"exp-{source.value}",
            name="Emitter experiment",
            source=source,
        )
        session = SessionService().create(
            db,
            experiment_id=f"exp-{source.value}",
            identity_id=f"identity-{source.value}",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=source,
        )
        return session.id


def dispatcher_for(transport: MockedTransport) -> OutboxDispatcher:
    return OutboxDispatcher(
        sink_factory=lambda: FlagsmithMetricsSink(transport=transport),
        max_attempts=3,
        backoff_seconds=0,
    )


class TestMockedExperimentDelivery:
    def test_primary_metric_uses_ms_timestamp_and_is_not_delivered_on_write(
        self, engine
    ) -> None:
        session_id = make_session(engine)
        with SQLSession(engine) as db:
            emission = EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
            )
            row = db.exec(select(OutboxEvent)).one()
            metric = FlagsmithMetric.model_validate_json(row.payload_json)
            assert emission.event.delivery_status is EventDeliveryStatus.NOT_SUBMITTED
            assert metric.event == "safe_task_completed"
            assert metric.timestamp > 1_500_000_000_000
            assert metric.traits["source"] == "experiment"
            assert row.source is SourceTag.EXPERIMENT
            assert row.delivery_status is EventDeliveryStatus.NOT_SUBMITTED
            assert row.receipt_status is None

    def test_accepted_receipt_is_recorded_once(self, engine) -> None:
        session_id = make_session(engine)
        transport = MockedTransport()
        with SQLSession(engine) as db:
            EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
            )
        with SQLSession(engine) as db:
            report = dispatcher_for(transport).dispatch_pending(db)
            row = db.exec(select(OutboxEvent)).one()
            event = db.exec(select(Event)).one()
        assert report.sent == 1
        assert row.status is OutboxStatus.SENT
        assert row.delivery_status is EventDeliveryStatus.ACCEPTED
        assert row.receipt_status == 202
        assert row.receipt_accepted == 1
        assert event.delivery_status is EventDeliveryStatus.ACCEPTED
        assert len(transport.calls) == 1
        assert transport.calls[0]["metadata"]["idempotency_key"] == row.idempotency_key

        with SQLSession(engine) as db:
            second = dispatcher_for(transport).dispatch_pending(db)
        assert second.processed == 0
        assert len(transport.calls) == 1

    def test_duplicate_emission_with_another_key_creates_no_second_metric(
        self, engine
    ) -> None:
        session_id = make_session(engine)
        transport = MockedTransport()
        with SQLSession(engine) as db:
            first = EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
                idempotency_key="metric-key-1",
            )
            second = EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
                idempotency_key="metric-key-2",
                payload={"different": True},
            )
            assert first.created is True
            assert second.created is False
            assert second.event.id == first.event.id
            assert len(db.exec(select(Event)).all()) == 1
            assert len(db.exec(select(OutboxEvent)).all()) == 1
        with SQLSession(engine) as db:
            dispatcher_for(transport).dispatch_pending(db)
        assert len(transport.calls) == 1

    def test_different_metrics_in_one_session_are_allowed(self, engine) -> None:
        session_id = make_session(engine)
        with SQLSession(engine) as db:
            emitter = EventEmitter()
            emitter.emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
            )
            emitter.emit(
                db,
                session_id=session_id,
                event_name=EventName.BLOCKED_ACTION,
                source=SourceTag.EXPERIMENT,
            )
            assert len(db.exec(select(Event)).all()) == 2
            assert len(db.exec(select(OutboxEvent)).all()) == 2

    @pytest.mark.parametrize("source", [SourceTag.DEMO, SourceTag.SHADOW])
    def test_demo_and_shadow_events_never_reach_external_delivery(
        self, engine, source: SourceTag
    ) -> None:
        session_id = make_session(engine, source)
        transport = MockedTransport()
        with SQLSession(engine) as db:
            emission = EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=source,
            )
            assert db.exec(select(OutboxEvent)).all() == []
            assert emission.event.delivery_status is EventDeliveryStatus.NOT_SUBMITTED
        with SQLSession(engine) as db:
            report = dispatcher_for(transport).dispatch_pending(db)
        assert report.processed == 0
        assert transport.calls == []

    def test_payload_validation_rejects_unsafe_metrics(self) -> None:
        baseline = FlagsmithMetric(
            event="safe_task_completed",
            feature_name="toolshield_enforcement_strategy",
            identifier="identity",
            timestamp=1_767_225_600_000,
            traits={"source": "experiment"},
            metadata={"event_id": "evt", "idempotency_key": "flagsmith-metric:evt"},
        )
        validate_experiment_metric(baseline)
        invalid_payloads = (
            baseline.model_copy(update={"timestamp": 1_767_225_600}),  # seconds
            baseline.model_copy(update={"traits": {"source": "demo"}}),
            baseline.model_copy(update={"traits": {"source": "experiment", "$bad": 1}}),
            baseline.model_copy(update={"metadata": {"event_id": "evt"}}),
            baseline.model_copy(update={"event": "unknown_metric"}),
            baseline.model_copy(update={"timestamp": 4_102_444_800_000}),  # far future
        )
        for payload in invalid_payloads:
            with pytest.raises(MetricDeliveryError):
                validate_experiment_metric(payload)

    def test_tampered_stored_payload_is_failed_before_submission(self, engine) -> None:
        session_id = make_session(engine)
        transport = MockedTransport()
        with SQLSession(engine) as db:
            EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
            )
            row = db.exec(select(OutboxEvent)).one()
            payload = json.loads(row.payload_json)
            payload["timestamp"] = 1_767_225_600  # seconds, not milliseconds
            row.payload_json = json.dumps(payload)
            db.add(row)
            db.commit()
        with SQLSession(engine) as db:
            report = dispatcher_for(transport).dispatch_pending(db)
            row = db.exec(select(OutboxEvent)).one()
            event = db.exec(select(Event)).one()
        assert report.failed == 1
        assert row.status is OutboxStatus.FAILED
        assert row.delivery_status is EventDeliveryStatus.REJECTED
        assert event.delivery_status is EventDeliveryStatus.REJECTED
        assert transport.calls == []
        assert SECRET not in (row.last_error or "")

    def test_provider_rejection_records_receipt_and_retries_same_event(
        self, engine
    ) -> None:
        session_id = make_session(engine)
        rejected = MockedTransport(
            receipt=EventBatchReceipt(
                status=202, accepted=0, rejected=[{"index": 0, "error": "invalid"}]
            )
        )
        with SQLSession(engine) as db:
            EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
            )
            report = dispatcher_for(rejected).dispatch_pending(db)
            row = db.exec(select(OutboxEvent)).one()
            event = db.exec(select(Event)).one()
        assert report.deferred == 1
        assert row.status is OutboxStatus.PENDING
        assert row.delivery_status is EventDeliveryStatus.REJECTED
        assert row.receipt_status == 202
        assert row.receipt_accepted == 0
        assert row.receipt_rejected_count == 1
        assert event.delivery_status is EventDeliveryStatus.REJECTED

        accepting = MockedTransport()
        with SQLSession(engine) as db:
            dispatcher_for(accepting).dispatch_pending(db)
            rows = db.exec(select(OutboxEvent)).all()
            events = db.exec(select(Event)).all()
        assert len(rows) == len(events) == 1
        assert rows[0].status is OutboxStatus.SENT
        assert rows[0].idempotency_key.startswith("flagsmith-metric:")
        assert len(rejected.calls) == 1
        assert len(accepting.calls) == 1

    def test_transport_failure_is_uncertain_and_never_reported_as_sent(
        self, engine
    ) -> None:
        session_id = make_session(engine)
        failing = MockedTransport(error=RuntimeError(f"timeout {SECRET}"))
        with SQLSession(engine) as db:
            EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
            )
            dispatcher_for(failing).dispatch_pending(db)
            row = db.exec(select(OutboxEvent)).one()
            event = db.exec(select(Event)).one()
        assert row.status is OutboxStatus.PENDING
        assert row.delivery_status is EventDeliveryStatus.UNCERTAIN
        assert row.receipt_status is None
        assert row.sent_at is None
        assert event.delivery_status is EventDeliveryStatus.UNCERTAIN
        assert SECRET not in (row.last_error or "")

        accepting = MockedTransport()
        with SQLSession(engine) as db:
            dispatcher_for(accepting).dispatch_pending(db)
            row = db.exec(select(OutboxEvent)).one()
        assert row.status is OutboxStatus.SENT
        assert len(accepting.calls) == 1

    def test_build_metric_attaches_assignment_fingerprint(self, engine) -> None:
        session_id = make_session(engine)
        with SQLSession(engine) as db:
            session = db.get(SessionRecord, session_id)
            session.assignment_fingerprint = "sha256:assignment"
            db.add(session)
            event = EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
            ).event
            row = db.exec(select(OutboxEvent)).one()
            metric = FlagsmithMetric.model_validate_json(row.payload_json)
            assert metric.traits["assignment_fingerprint"] == "sha256:assignment"
            assert build_metric(event, session, flag_name="f") is not None
