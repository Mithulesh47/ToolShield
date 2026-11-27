"""P3-20: event ingestion verification tests (all Flagsmith calls MOCKED).

Receipts, warehouse counters and event names below come from an in-memory fake
transport/admin. No event is sent to a real Flagsmith account and no test here
claims external validation. Fake-derived snapshots are labelled
``validation_mode='mocked'``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session as SQLSession

from backend.app.integrations.flagsmith.ingestion import (
    EventIngestionStatus,
    EventIngestionVerifier,
    ProviderDashboardState,
)
from backend.app.integrations.flagsmith.metrics import (
    EventBatchReceipt,
    FlagsmithMetric,
    FlagsmithMetricsSink,
)
from backend.app.integrations.flagsmith.results import (
    ProviderResultStatus,
    ProviderResults,
)
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.models import (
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

FINGERPRINT = "sha256:" + "a" * 64
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


class MockedMetricTransport:
    def __init__(self, *, accepted: int = 1, rejected: list[dict[str, Any]] | None = None):
        self.calls: list[dict[str, Any]] = []
        self.receipt = EventBatchReceipt(status=202, accepted=accepted, rejected=rejected or [])

    def post_events(self, events: list[dict[str, Any]]) -> EventBatchReceipt:
        self.calls.extend(events)
        return self.receipt


class MockedWarehouseAdmin:
    """Read-only fake for the audited warehouse endpoints."""

    def __init__(self, *, event_names: list[str] | None = None, events: int = 5):
        self.names = (
            ["safe_task_completed"] if event_names is None else event_names
        )
        self.events = events

    def list_warehouse_connections(self) -> list[dict[str, Any]]:
        return [
            {
                "id": 1,
                "status": "CONNECTED",
                "total_events_received": self.events,
                "unique_events_count": 1,
                "last_event_received_at": "2026-11-27T11:00:00Z",
            }
        ]

    def list_warehouse_event_names(self, connection_id: int) -> list[str]:
        return list(self.names)


@pytest.fixture()
def engine():
    created = create_platform_engine(":memory:")
    init_database(created)
    yield created
    created.dispose()


def _session(engine, source: SourceTag = SourceTag.EXPERIMENT) -> SessionRecord:
    with SQLSession(engine) as db:
        experiment_id = f"exp-{source.value}"
        PlatformExperimentService().create(
            db, experiment_id=experiment_id, name="Ingestion experiment", source=source
        )
        session = SessionService().create(
            db,
            experiment_id=experiment_id,
            identity_id=f"identity-{source.value}",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=source,
        )
        session.assignment_fingerprint = FINGERPRINT
        db.add(session)
        db.commit()
        db.refresh(session)
        return session


def _emit(session_id: str, source: SourceTag, engine) -> None:
    with SQLSession(engine) as db:
        EventEmitter().emit(
            db,
            session_id=session_id,
            event_name=EventName.SAFE_TASK_COMPLETED,
            source=source,
        )


def _dispatch(engine, transport: MockedMetricTransport) -> None:
    with SQLSession(engine) as db:
        OutboxDispatcher(
            sink_factory=lambda: FlagsmithMetricsSink(transport=transport),
            max_attempts=2,
            backoff_seconds=0,
        ).dispatch_pending(db)


def _verifier(admin: Any, **kwargs: Any) -> EventIngestionVerifier:
    return EventIngestionVerifier(
        admin, clock=lambda: NOW, validation_mode="mocked", **kwargs
    )


class TestMockedIngestionVerification:
    def test_accepted_receipt_plus_provider_event_names_is_verified(self, engine) -> None:
        session = _session(engine)
        transport = MockedMetricTransport()
        _emit(session.id, SourceTag.EXPERIMENT, engine)
        _dispatch(engine, transport)

        evidence = _verifier(MockedWarehouseAdmin()).verify(SQLSession(engine))

        assert evidence.status is EventIngestionStatus.VERIFIED
        assert evidence.verified_receipts == 1
        assert evidence.experiment_events == 1
        assert evidence.identity_fingerprint_matches == 1
        assert evidence.identity_fingerprint_mismatches == 0
        assert evidence.identity_matches == 1
        assert evidence.identity_mismatches == 0
        assert evidence.non_experiment_deliveries == 0
        assert evidence.primary_metric_seen is True
        assert evidence.validation_mode == "mocked"
        assert evidence.source == "flagsmith_management_api"
        assert evidence.retrieved_at == "2026-11-27T12:00:00Z"
        assert evidence.manual_dashboard_verification_required is True
        assert transport.calls[0]["identifier"] == session.identity_id
        assert transport.calls[0]["traits"]["assignment_fingerprint"] == FINGERPRINT
        assert transport.calls[0]["traits"]["source"] == "experiment"

    def test_local_event_without_receipt_is_not_delivered(self, engine) -> None:
        session = _session(engine)
        _emit(session.id, SourceTag.EXPERIMENT, engine)

        evidence = _verifier(MockedWarehouseAdmin()).verify(SQLSession(engine))

        assert evidence.status is EventIngestionStatus.NOT_DELIVERED
        assert evidence.experiment_events == 1
        assert evidence.verified_receipts == 0

    def test_zero_accepted_receipt_is_not_delivered(self, engine) -> None:
        session = _session(engine)
        _emit(session.id, SourceTag.EXPERIMENT, engine)
        _dispatch(engine, MockedMetricTransport(accepted=0, rejected=[{"index": 0}]))

        evidence = _verifier(MockedWarehouseAdmin()).verify(SQLSession(engine))

        assert evidence.status is EventIngestionStatus.NOT_DELIVERED
        assert evidence.verified_receipts == 0

    def test_missing_credentials_keeps_local_counts_but_is_unavailable(self, engine) -> None:
        session = _session(engine)
        _emit(session.id, SourceTag.EXPERIMENT, engine)
        _dispatch(engine, MockedMetricTransport())

        evidence = _verifier(None).verify(SQLSession(engine))

        assert evidence.status is EventIngestionStatus.UNAVAILABLE
        assert evidence.reason == "credentials_not_configured"
        assert evidence.verified_receipts == 1
        assert evidence.primary_metric_seen is False

    def test_warehouse_not_updated_is_pending_not_zero(self, engine) -> None:
        session = _session(engine)
        _emit(session.id, SourceTag.EXPERIMENT, engine)
        _dispatch(engine, MockedMetricTransport())

        evidence = _verifier(
            MockedWarehouseAdmin(event_names=["blocked_action"], events=0)
        ).verify(SQLSession(engine))

        assert evidence.status is EventIngestionStatus.PENDING
        assert evidence.reason == "provider_warehouse_not_updated"
        assert evidence.primary_metric_seen is False

    def test_fingerprint_mismatch_is_detected(self, engine) -> None:
        session = _session(engine)
        _emit(session.id, SourceTag.EXPERIMENT, engine)
        _dispatch(engine, MockedMetricTransport())
        with SQLSession(engine) as db:
            row = db.get(SessionRecord, session.id)
            row.assignment_fingerprint = "sha256:" + "b" * 64
            db.add(row)
            db.commit()

        evidence = _verifier(MockedWarehouseAdmin()).verify(SQLSession(engine))

        assert evidence.status is EventIngestionStatus.MISMATCH
        assert evidence.identity_fingerprint_mismatches == 1

    def test_event_identity_mismatch_is_detected(self, engine) -> None:
        session = _session(engine)
        _emit(session.id, SourceTag.EXPERIMENT, engine)
        _dispatch(engine, MockedMetricTransport())
        with SQLSession(engine) as db:
            row = db.get(SessionRecord, session.id)
            row.identity_id = "different-identity"
            db.add(row)
            db.commit()

        evidence = _verifier(MockedWarehouseAdmin()).verify(SQLSession(engine))

        assert evidence.status is EventIngestionStatus.MISMATCH
        assert evidence.reason == "event_identity_mismatch"
        assert evidence.identity_mismatches == 1

    def test_demo_and_shadow_sessions_never_produce_external_evidence(self, engine) -> None:
        for source in (SourceTag.DEMO, SourceTag.SHADOW):
            session = _session(engine, source)
            _emit(session.id, source, engine)
            _dispatch(engine, MockedMetricTransport())

        evidence = _verifier(MockedWarehouseAdmin()).verify(SQLSession(engine))

        assert evidence.status is EventIngestionStatus.NOT_DELIVERED
        assert evidence.non_experiment_deliveries == 0
        assert evidence.experiment_events == 0

    def test_tampered_non_experiment_outbox_row_violates_isolation(self, engine) -> None:
        session = _session(engine)
        _emit(session.id, SourceTag.EXPERIMENT, engine)
        _dispatch(engine, MockedMetricTransport())
        metric = FlagsmithMetric(
            event="safe_task_completed",
            feature_name="toolshield_enforcement_strategy",
            identifier="shadow-identity",
            timestamp=1_800_000_000_000,
            traits={"source": "shadow"},
            metadata={"event_id": "shadow-event"},
        )
        with SQLSession(engine) as db:
            db.add(
                OutboxEvent(
                    event_id=None,
                    payload_json=metric.model_dump_json(),
                    idempotency_key="flagsmith-metric:shadow-tamper",
                    source=SourceTag.SHADOW,
                    status=OutboxStatus.SENT,
                    delivery_status=EventDeliveryStatus.ACCEPTED,
                    receipt_status=202,
                    receipt_accepted=1,
                    receipt_rejected_count=0,
                )
            )
            db.commit()

        evidence = _verifier(MockedWarehouseAdmin()).verify(SQLSession(engine))

        assert evidence.status is EventIngestionStatus.ISOLATION_VIOLATION
        assert evidence.non_experiment_deliveries == 1

    def test_dashboard_state_has_no_fake_probability_when_results_missing(self, engine) -> None:
        results = ProviderResults(
            retrieved_at="2026-11-27T12:00:00Z",
            validation_mode="mocked",
            status=ProviderResultStatus.UNAVAILABLE,
            reason="credentials_not_configured",
        )
        state = ProviderDashboardState(
            retrieved_at=results.retrieved_at,
            validation_mode="mocked",
            results=results,
            ingestion=_verifier(None).verify(SQLSession(engine)),
        )

        payload = state.model_dump(mode="json")
        assert payload["results"]["win_probability"] is None
        assert payload["results"]["status"] == "unavailable"
        assert payload["ingestion"]["status"] == "unavailable"
        assert "probability_candidate_better" not in payload
        assert payload["validation_mode"] == "mocked"
