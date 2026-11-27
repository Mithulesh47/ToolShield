"""Read-only verification that experiment events reached Flagsmith (P3-20).

A persisted local event or outbox row is **not** ingestion evidence. This
service combines the provider receipt recorded at dispatch time with
read-only warehouse counters/exposure names from the audited Management API.
Where the provider cannot certify individual events, the result stays
``pending`` and manual dashboard inspection is always required.

Demo and shadow rows are counted separately and can never contribute to a
verified experiment delivery.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError
from sqlmodel import Session as SQLSession
from sqlmodel import select

from ...schemas import SourceTag
from ...platform.models import Event, OutboxEvent, SessionRecord
from .admin import FlagsmithAPIError, FlagsmithAPITimeoutError
from .errors import AssignmentConfigurationError
from .metrics import (
    EVENT_BATCH_ACCEPTED_STATUSES,
    FlagsmithMetric,
)
from .results import RESULTS_SOURCE, PRIMARY_METRIC_NAME, ProviderResults
from .spec import default_flag_spec

__all__ = [
    "EventIngestionEvidence",
    "EventIngestionStatus",
    "EventIngestionVerifier",
    "ProviderDashboardState",
]


class EventIngestionStatus(str, Enum):
    VERIFIED = "verified"
    PENDING = "pending"
    NOT_DELIVERED = "not_delivered"
    MISMATCH = "mismatch"
    ISOLATION_VIOLATION = "isolation_violation"
    UNAVAILABLE = "unavailable"


class _ProviderModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EventIngestionEvidence(_ProviderModel):
    source: Literal["flagsmith_management_api"] = RESULTS_SOURCE
    retrieved_at: str
    validation_mode: Literal["live", "mocked"] = "live"
    status: EventIngestionStatus
    reason: str | None = None
    primary_metric: str = PRIMARY_METRIC_NAME
    experiment_events: int = 0
    verified_receipts: int = 0
    identity_matches: int = 0
    identity_mismatches: int = 0
    identity_fingerprint_matches: int = 0
    identity_fingerprint_mismatches: int = 0
    fingerprint_missing: int = 0
    non_experiment_deliveries: int = 0
    warehouse_connections: tuple[dict[str, Any], ...] = ()
    event_names: tuple[str, ...] = ()
    primary_metric_seen: bool = False
    manual_dashboard_verification_required: bool = True
    warnings: tuple[str, ...] = ()


class ProviderDashboardState(_ProviderModel):
    """Dashboard contract combining provider results with delivery evidence."""

    source: Literal["flagsmith_management_api"] = RESULTS_SOURCE
    retrieved_at: str
    validation_mode: Literal["live", "mocked"] = "live"
    results: ProviderResults
    ingestion: EventIngestionEvidence | None = None


class IngestionAdmin(Protocol):
    """Audited read operations used to inspect provider-side ingestion."""

    def list_warehouse_connections(self) -> list[dict[str, Any]]: ...

    def list_warehouse_event_names(self, connection_id: int) -> list[str]: ...


def _timestamp(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (
        moment.astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


class EventIngestionVerifier:
    """Correlate local receipts with provider-side evidence, read-only."""

    def __init__(
        self,
        admin: IngestionAdmin | None = None,
        *,
        flag_name: str | None = None,
        metric_name: str = PRIMARY_METRIC_NAME,
        clock: Callable[[], datetime] | None = None,
        validation_mode: Literal["live", "mocked"] = "live",
    ) -> None:
        self._admin = admin
        self._flag_name = flag_name or default_flag_spec().flag_name
        self._metric_name = metric_name
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._validation_mode = validation_mode

    def verify(self, db: SQLSession) -> EventIngestionEvidence:
        now = self._clock()
        rows = list(db.exec(select(OutboxEvent)).all())
        events = {
            item.id: item for item in db.exec(select(Event)).all()
        }
        sessions = {
            item.id: item for item in db.exec(select(SessionRecord)).all()
        }
        experiment_events = verified_receipts = 0
        matches = mismatches = missing = 0
        identity_matches = identity_mismatches = 0
        non_experiment = 0

        for row in rows:
            source_ok = row.source is SourceTag.EXPERIMENT
            if not source_ok:
                non_experiment += 1
                continue
            try:
                metric = FlagsmithMetric.model_validate_json(row.payload_json)
            except (ValidationError, ValueError, TypeError):
                # A malformed row cannot be evidence and cannot be attributed
                # to the experiment.
                non_experiment += 1
                continue
            payload_ok = (
                metric.event == self._metric_name
                and metric.feature_name == self._flag_name
                and metric.traits.get("source") == SourceTag.EXPERIMENT.value
            )
            if not payload_ok:
                non_experiment += 1
                continue
            experiment_events += 1
            receipt_ok = (
                row.status.value == "sent"
                and row.delivery_status.value == "accepted"
                and row.receipt_status in EVENT_BATCH_ACCEPTED_STATUSES
                and (row.receipt_accepted or 0) >= 1
                and (row.receipt_rejected_count or 0) == 0
            )
            if not receipt_ok:
                continue
            verified_receipts += 1
            event = events.get(row.event_id or "")
            session = sessions.get(event.session_id) if event is not None else None
            if session is None or metric.identifier != session.identity_id:
                identity_mismatches += 1
            else:
                identity_matches += 1
            expected = session.assignment_fingerprint if session is not None else None
            observed = metric.traits.get("assignment_fingerprint")
            if not isinstance(expected, str) or not expected:
                missing += 1
            elif observed == expected:
                matches += 1
            else:
                mismatches += 1

        common: dict[str, Any] = {
            "retrieved_at": _timestamp(now),
            "validation_mode": self._validation_mode,
            "primary_metric": self._metric_name,
            "experiment_events": experiment_events,
            "verified_receipts": verified_receipts,
            "identity_matches": identity_matches,
            "identity_mismatches": identity_mismatches,
            "identity_fingerprint_matches": matches,
            "identity_fingerprint_mismatches": mismatches,
            "fingerprint_missing": missing,
            "non_experiment_deliveries": non_experiment,
        }

        if non_experiment:
            return EventIngestionEvidence(
                status=EventIngestionStatus.ISOLATION_VIOLATION,
                reason="non_experiment_delivery_present",
                warnings=(
                    "demo/shadow rows were detected in the external outbox; "
                    "experiment results must not be trusted until removed",
                ),
                **common,
            )
        if self._admin is None:
            return EventIngestionEvidence(
                status=EventIngestionStatus.UNAVAILABLE,
                reason="credentials_not_configured",
                warnings=(self._manual_warning(),),
                **common,
            )
        try:
            connections = [
                item
                for item in self._admin.list_warehouse_connections()
                if isinstance(item, dict)
            ]
            event_names: list[str] = []
            for connection in connections:
                identifier = connection.get("id")
                if isinstance(identifier, int):
                    event_names.extend(
                        name
                        for name in self._admin.list_warehouse_event_names(identifier)
                        if isinstance(name, str)
                    )
        except FlagsmithAPITimeoutError:
            return EventIngestionEvidence(
                status=EventIngestionStatus.UNAVAILABLE,
                reason="provider_timeout",
                warnings=(self._manual_warning(),),
                **common,
            )
        except (FlagsmithAPIError, AssignmentConfigurationError):
            return EventIngestionEvidence(
                status=EventIngestionStatus.UNAVAILABLE,
                reason="provider_error",
                warnings=(self._manual_warning(),),
                **common,
            )
        except Exception:
            return EventIngestionEvidence(
                status=EventIngestionStatus.UNAVAILABLE,
                reason="provider_error",
                warnings=(self._manual_warning(),),
                **common,
            )

        primary_seen = self._metric_name in event_names
        provider_counts = sum(
            int(item.get("total_events_received") or 0)
            for item in connections
            if isinstance(item.get("total_events_received"), (int, float))
        )
        provider_fields: dict[str, Any] = {
            "warehouse_connections": tuple(connections),
            "event_names": tuple(sorted(set(event_names))),
            "primary_metric_seen": primary_seen,
            "warnings": (self._manual_warning(),),
        }
        if verified_receipts == 0:
            return EventIngestionEvidence(
                status=EventIngestionStatus.NOT_DELIVERED,
                reason="no_verified_provider_receipt",
                **common,
                **provider_fields,
            )
        if mismatches or identity_mismatches:
            return EventIngestionEvidence(
                status=EventIngestionStatus.MISMATCH,
                reason=(
                    "assignment_fingerprint_mismatch"
                    if mismatches
                    else "event_identity_mismatch"
                ),
                **common,
                **provider_fields,
            )
        if not primary_seen or provider_counts == 0:
            return EventIngestionEvidence(
                status=EventIngestionStatus.PENDING,
                reason="provider_warehouse_not_updated",
                **common,
                **provider_fields,
            )
        return EventIngestionEvidence(
            status=EventIngestionStatus.VERIFIED,
            **common,
            **provider_fields,
        )

    @staticmethod
    def _manual_warning() -> str:
        return (
            "No Flagsmith API certifies individual event visibility; "
            "inspect the experiment's Exposures/Results panels in the dashboard"
        )
