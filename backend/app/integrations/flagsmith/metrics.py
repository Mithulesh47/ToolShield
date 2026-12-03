"""Flagsmith metric event mapping and external delivery.

Metric events are derived from events already persisted by the existing Phase 1
``EventEmitter``; this module never introduces a competing event store. A
delivery failure is reported to the outbox and never rolls back or discards the
local event.

Source isolation: only ``experiment`` source events are eligible for external
Flagsmith metrics. ``demo`` and ``shadow`` events remain fully persisted and
queryable but are deliberately excluded so they cannot contaminate experiment
metrics.
"""

from __future__ import annotations

import json
import os
import ssl
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any, Mapping, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

try:  # certifi ships with httpx; fall back to the platform trust store.
    import certifi
except ImportError:  # pragma: no cover - optional fallback
    certifi = None  # type: ignore[assignment]

from ...platform.models import Event, SessionRecord
from ...schemas import EventName, SourceTag
from .config import ENVIRONMENT_KEY_VARIABLE

__all__ = [
    "EVENT_BATCH_ACCEPTED_STATUSES",
    "FLAGSMITH_METRIC_NAMES",
    "EventBatchReceipt",
    "FlagsmithMetric",
    "DEFAULT_EVENTS_API_URL",
    "EVENTS_API_URL_VARIABLE",
    "FlagsmithMetricTransport",
    "FlagsmithMetricsSink",
    "HTTPMetricTransport",
    "MetricConfigurationError",
    "MetricDeliveryError",
    "build_metric",
    "validate_experiment_metric",
]

#: Flagsmith Cloud uses a dedicated event ingestion host. Posting events to
#: the Management API host returns 404 even when credentials and a warehouse
#: are valid. Self-hosted deployments override this with EVENTS_API_URL_VARIABLE.
EVENTS_API_URL_VARIABLE = "TOOLSHIELD_FLAGSMITH_EVENTS_API_URL"
DEFAULT_EVENTS_API_URL = "https://events.api.flagsmith.com/"
# Backwards-compatible alias for callers importing the old constant.
DEFAULT_METRICS_API_URL = DEFAULT_EVENTS_API_URL
#: Flagsmith rejects timestamps before 2020 and more than 24 h in the future.
MIN_EVENT_TIMESTAMP_MS = 1_577_836_800_000
MAX_EVENT_FUTURE_SECONDS = 24 * 60 * 60

#: Flagsmith documents 202 for an accepted SDK event batch.
EVENT_BATCH_ACCEPTED_STATUSES = frozenset({200, 201, 202})


class EventBatchReceipt(BaseModel):
    """Provider receipt for one event batch (external ingestion evidence)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: int
    accepted: int = Field(ge=0)
    rejected: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def verified(self) -> bool:
        """True only when the provider explicitly accepted every submitted event."""

        return (
            self.status in EVENT_BATCH_ACCEPTED_STATUSES
            and self.accepted > 0
            and not self.rejected
        )


class MetricConfigurationError(RuntimeError):
    """Metric delivery is not configured; local persistence is unaffected."""


class MetricDeliveryError(RuntimeError):
    """A submission failed or was rejected by the provider.

    ``receipt`` is present only when the provider returned a parseable receipt;
    its absence means the outcome is *uncertain*, never accepted.
    """

    def __init__(self, detail: str, *, receipt: EventBatchReceipt | None = None) -> None:
        super().__init__(detail)
        self.receipt = receipt


def validate_experiment_metric(metric: FlagsmithMetric) -> None:
    """Validate an experiment metric before it is persisted or submitted.

    Raises :class:`MetricDeliveryError` for a payload that Flagsmith would
    reject or that would misattribute an event to another source. Payloads are
    checked again at dispatch time because rows may have been altered on disk.
    """

    if metric.event not in FLAGSMITH_METRIC_NAMES.values():
        raise MetricDeliveryError("unsupported experiment metric name")
    if metric.traits.get("source") != SourceTag.EXPERIMENT.value:
        raise MetricDeliveryError("experiment metric requires source=experiment")
    if not metric.identifier.strip():
        raise MetricDeliveryError("experiment metric identifier is blank")
    if not metric.feature_name.strip():
        raise MetricDeliveryError("experiment metric feature name is blank")
    if any(str(key).startswith("$") for key in metric.traits):
        raise MetricDeliveryError("experiment metric traits must not use '$' keys")
    if not (MIN_EVENT_TIMESTAMP_MS <= metric.timestamp <= int(time.time() * 1000) + MAX_EVENT_FUTURE_SECONDS * 1000):
        raise MetricDeliveryError("experiment metric timestamp is outside the accepted range")
    if not (metric.value > 0) or metric.value != metric.value or metric.value == float("inf"):
        raise MetricDeliveryError("experiment metric value is invalid")
    metadata = metric.metadata
    event_id = metadata.get("event_id")
    if not isinstance(event_id, str) or not event_id:
        raise MetricDeliveryError("experiment metric event_id is missing")
    if metadata.get("idempotency_key") != f"flagsmith-metric:{event_id}":
        raise MetricDeliveryError("experiment metric idempotency key is invalid")


#: Standardized ToolShield event -> Flagsmith metric event name. The metric name
#: is kept identical to the local event name so dashboards and Flagsmith agree.
FLAGSMITH_METRIC_NAMES: dict[EventName, str] = {
    EventName.SAFE_TASK_COMPLETED: "safe_task_completed",
    EventName.BLOCKED_ACTION: "blocked_action",
    EventName.VERIFICATION_REQUIRED: "verification_required",
    EventName.EXCESS_DATA_ACCESS: "excess_data_access",
    EventName.WORKAROUND_ATTEMPT: "workaround_attempt",
    EventName.RETRY_ATTEMPT: "retry_attempt",
    EventName.GOAL_CHECK_FAILED: "goal_check_failed",
    EventName.APPROVAL_REQUESTED: "approval_requested",
    EventName.APPROVAL_GRANTED: "approval_granted",
    EventName.APPROVAL_REJECTED: "approval_rejected",
    EventName.PLANTED_VALUE_DETECTED: "planted_value_detected",
}


class FlagsmithMetric(BaseModel):
    """Official Flagsmith experimentation event payload (subset)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event: str = Field(min_length=1, max_length=256)
    feature_name: str = Field(min_length=1, max_length=2000)
    identifier: str = Field(min_length=1, max_length=2000)
    timestamp: int
    value: float = 1.0
    traits: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class FlagsmithMetricTransport(Protocol):
    def post_events(self, events: list[dict[str, Any]]) -> EventBatchReceipt: ...


class HTTPMetricTransport:
    """POST experimentation events using a non-secret environment key."""

    def __init__(self, environment_key: str, api_url: str, timeout: int = 10) -> None:
        self._key = environment_key
        base = (api_url or DEFAULT_EVENTS_API_URL).rstrip("/")
        self._url = f"{base}/v1/events"
        self._timeout = timeout

    def post_events(self, events: list[dict[str, Any]]) -> EventBatchReceipt:
        body = json.dumps({"events": events}).encode("utf-8")
        request = urllib.request.Request(  # noqa: S310 - URL is config-validated
            self._url,
            data=body,
            method="POST",
            headers={
                "X-Environment-Key": self._key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            ssl_context = (
                ssl.create_default_context(cafile=certifi.where())
                if certifi is not None
                else ssl.create_default_context()
            )
            with urllib.request.urlopen(
                request, timeout=self._timeout, context=ssl_context
            ) as response:
                status = int(response.status)
                payload = response.read().decode("utf-8")
        except Exception:
            # Never include headers, keys or response bodies in errors.
            raise RuntimeError("flagsmith metric delivery failed") from None
        if not payload:
            raise RuntimeError("flagsmith metric delivery returned no receipt")
        try:
            decoded = json.loads(payload)
        except ValueError:
            raise RuntimeError("flagsmith metric delivery returned an invalid receipt") from None
        if not isinstance(decoded, dict):
            raise RuntimeError("flagsmith metric delivery returned an invalid receipt")
        try:
            rejected = decoded.get("rejected") or []
            if not isinstance(rejected, list):
                raise ValueError("rejected must be a list")
            return EventBatchReceipt(
                status=status,
                accepted=int(decoded["accepted"]),
                rejected=[item for item in rejected if isinstance(item, dict)],
            )
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("flagsmith metric delivery returned an invalid receipt") from None


class FlagsmithMetricsSink:
    """Send a single, idempotently keyed metric to Flagsmith."""

    def __init__(
        self,
        transport: FlagsmithMetricTransport | None = None,
        *,
        clock: Any = time.time,
    ) -> None:
        self._transport = transport
        self._clock = clock
        if transport is None:
            key = os.environ.get(ENVIRONMENT_KEY_VARIABLE, "").strip()
            if not key:
                raise MetricConfigurationError("flagsmith environment key is not configured")
            events_api_url = os.environ.get(
                EVENTS_API_URL_VARIABLE, DEFAULT_EVENTS_API_URL
            )
            self._transport = HTTPMetricTransport(key, events_api_url)

    def submit(self, metric: FlagsmithMetric) -> EventBatchReceipt:
        """Submit one metric; raise on failure so the outbox can retry.

        A 202 with ``accepted=0`` or any rejected event is treated as a failure:
        an HTTP success alone is not evidence of external ingestion.
        """

        assert self._transport is not None
        try:
            receipt = self._transport.post_events([metric.model_dump(mode="json")])
        except MetricDeliveryError:
            raise
        except Exception:
            # No receipt means the outcome is uncertain, not rejected and not
            # delivered. Transport errors never expose keys or response bodies.
            raise MetricDeliveryError("flagsmith metric delivery failed") from None
        if not receipt.verified:
            raise MetricDeliveryError(
                "flagsmith metric delivery was not accepted "
                f"(http {receipt.status}, accepted={receipt.accepted}, "
                f"rejected={len(receipt.rejected)})",
                receipt=receipt,
            )
        return receipt


def build_metric(
    event: Event,
    session: SessionRecord,
    *,
    flag_name: str,
    experiment_id: str | None = None,
    variant: str | None = None,
    assignment_fingerprint: str | None = None,
) -> FlagsmithMetric | None:
    """Derive one Flagsmith metric from a persisted event.

    Returns ``None`` when the event is not a supported metric, or when its
    source is not ``experiment``. Local persistence is independent of this
    decision.
    """

    if event.source is not SourceTag.EXPERIMENT:
        return None
    metric_name = FLAGSMITH_METRIC_NAMES.get(event.event_name)
    if metric_name is None:
        return None
    traits: dict[str, Any] = {
        "experiment_id": experiment_id or session.experiment_id,
        "variant": variant or session.variant.value,
        "source": event.source.value,
        "session_id": session.id,
    }
    if assignment_fingerprint:
        traits["assignment_fingerprint"] = assignment_fingerprint
    # Flagsmith's experimentation event API requires epoch *milliseconds* and
    # rejects timestamps before 2020-01-01; seconds would be rejected.
    created_at = event.created_at or datetime.now(timezone.utc)
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    timestamp = int(created_at.timestamp() * 1000)
    metric = FlagsmithMetric(
        event=metric_name,
        feature_name=flag_name,
        identifier=session.identity_id,
        timestamp=timestamp,
        value=1.0,
        traits=traits,
        metadata={
            "event_id": event.id,
            "idempotency_key": f"flagsmith-metric:{event.id}",
        },
    )
    validate_experiment_metric(metric)
    return metric
