"""Read-only reader for real Flagsmith Experimentation results (P3-19).

Only audited Management API GET operations are used: experiment list/detail,
experiment metrics and metric links, ``/results/``, ``/exposures/`` and the
feature lookup. Nothing here starts, refreshes or mutates a Flagsmith
experiment. Flagsmith's refresh endpoints are rate-limited by the provider and
are deliberately not called.

The reader **reports** provider statistics; it never computes a win
probability. A probability is exposed only when Flagsmith itself supplies a
valid ``chance_to_win`` for the attached primary metric and the experiment is
associated with the configured flag. Missing, delayed or malformed data are
explicit statuses rather than zeroes.

Automated tests inject a clearly labelled fake transport and set
``validation_mode="mocked"``; no test result in this module is external
validation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from threading import Lock
from typing import Any, Callable, Literal, Mapping, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ...schemas import EnforcementStrategy
from .admin import (
    FlagsmithAPIError,
    FlagsmithAPITimeoutError,
)
from .errors import AssignmentConfigurationError
from .spec import FlagSpecification, default_flag_spec

__all__ = [
    "PRIMARY_METRIC_NAME",
    "ExperimentResultsAdmin",
    "FlagsmithResultsReader",
    "ProviderResultError",
    "ProviderResultStatus",
    "ProviderResults",
    "ProviderVariantResult",
    "ProviderWinProbability",
]

PRIMARY_METRIC_NAME = "safe_task_completed"
RESULTS_SOURCE = "flagsmith_management_api"


class ProviderResultStatus(str, Enum):
    """Explicit state of provider-reported results (never inferred locally)."""

    AVAILABLE = "available"
    PENDING = "pending"
    INCOMPLETE = "incomplete"
    MALFORMED = "malformed"
    UNAVAILABLE = "unavailable"


class ProviderResultError(ValueError):
    """Sanitized provider payload validation failure (no raw bodies)."""


class ExperimentResultsAdmin(Protocol):
    """Only the audited read operations needed by the results reader."""

    def find_feature(self, flag_name: str) -> dict[str, Any] | None: ...

    def list_experiments(self, name: str | None = None) -> list[dict[str, Any]]: ...

    def get_experiment(self, experiment_id: int) -> dict[str, Any]: ...

    def list_experiment_metrics(self, name: str | None = None) -> list[dict[str, Any]]: ...

    def list_experiment_metric_links(self, experiment_id: int) -> list[dict[str, Any]]: ...

    def get_experiment_results(self, experiment_id: int) -> dict[str, Any] | None: ...

    def get_experiment_exposures(self, experiment_id: int) -> dict[str, Any] | None: ...


class _ProviderModel(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


def _utc_timestamp(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (
        moment.astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    return int(value)


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if result == result and abs(result) != float("inf") else None


def _require_mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise ProviderResultError(f"{field} must be an object")
    return value


def _items(value: Any, field: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, dict):
        value = value.get("results", [])
    if not isinstance(value, list):
        raise ProviderResultError(f"{field} must be a list")
    return [item for item in value if isinstance(item, dict)]


class ProviderVariantResult(_ProviderModel):
    """Raw per-variant counts as reported by Flagsmith."""

    variant: str
    identities: int | None = Field(default=None, ge=0)
    value_sum: float | None = None
    value_sum_squares: float | None = None


class ProviderWinProbability(_ProviderModel):
    """Provider-reported ``chance_to_win``; no local inference is performed."""

    metric: str
    baseline_variant: str
    candidate_variant: str
    baseline: EnforcementStrategy | None = None
    candidate: EnforcementStrategy
    chance_to_win: float = Field(ge=0.0, le=1.0)
    lift: float | None = None
    credible_interval: tuple[float, float] | None = None
    source: Literal["flagsmith_management_api"] = RESULTS_SOURCE
    retrieved_at: str

    @field_validator("retrieved_at")
    @classmethod
    def _timestamp(cls, value: str) -> str:
        if not value or not value.endswith("Z"):
            raise ValueError("retrieved_at must be a UTC timestamp")
        return value


class ProviderResults(_ProviderModel):
    """A provider-observed result snapshot, including its provenance."""

    source: Literal["flagsmith_management_api"] = RESULTS_SOURCE
    retrieved_at: str
    validation_mode: Literal["live", "mocked"] = "live"
    status: ProviderResultStatus
    reason: str | None = None
    experiment_id: int | None = None
    experiment_name: str | None = None
    experiment_status: str | None = None
    flag_name: str | None = None
    feature_id: int | None = None
    metric: str | None = None
    metric_id: int | None = None
    metric_attached: bool = False
    variants: tuple[ProviderVariantResult, ...] = ()
    exposures_available: bool = False
    exposure_counts: dict[str, int] = Field(default_factory=dict)
    statistics_available: bool = False
    win_probability: ProviderWinProbability | None = None
    as_of: str | None = None
    is_final: bool | None = None
    sample_size_warning: str | None = None
    srm_p_value: float | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class _ParsedStatistics:
    variants: tuple[ProviderVariantResult, ...]
    metrics: list[Mapping[str, Any]]
    srm_p_value: float | None
    incomplete: bool


def _parse_variants(value: Any) -> tuple[ProviderVariantResult, ...]:
    """Read provider variant totals without deriving new metrics."""

    if isinstance(value, list):
        raw = _items(value, "statistics.variants")
        parsed = [
            ProviderVariantResult(
                variant=str(item.get("variant") or ""),
                identities=_as_int(item.get("evaluations")),
                value_sum=_as_float(item.get("conversions")),
                value_sum_squares=_as_float(item.get("conversion_rate")),
            )
            for item in raw
        ]
    elif isinstance(value, dict):
        parsed = [
            ProviderVariantResult(
                variant=str(name),
                identities=_as_int(stats.get("n")),
                value_sum=_as_float(stats.get("sum")),
                value_sum_squares=_as_float(stats.get("sum_squares")),
            )
            for name, stats in value.items()
            if isinstance(name, str) and isinstance(stats, dict)
        ]
    elif value is None:
        # Variant totals live inside each metric result in current Flagsmith
        # payloads; they are parsed once the primary metric is identified.
        return ()
    else:
        raise ProviderResultError("statistics.variants must be an object or list")
    if any(not item.variant for item in parsed):
        raise ProviderResultError("statistics.variants is invalid")
    return tuple(parsed)


def _parse_statistics(payload: Mapping[str, Any]) -> _ParsedStatistics:
    raw = payload.get("statistics")
    # Some Flagsmith versions put statistics at the top level of the payload.
    if raw is None and isinstance(payload.get("metrics"), list):
        raw = payload
    raw = _require_mapping(raw, "statistics")
    metrics = [
        item
        for item in _items(raw.get("metrics"), "statistics.metrics")
        if _as_int(item.get("metric_id")) is not None
    ]
    if not metrics:
        raise ProviderResultError("statistics.metrics is empty or invalid")
    variants = _parse_variants(raw.get("variants", payload.get("variants")))
    return _ParsedStatistics(
        variants=variants,
        metrics=metrics,
        srm_p_value=_as_float(raw.get("srm_p_value")),
        incomplete=False,
    )


def _parse_exposures(value: Any) -> dict[str, int]:
    if value is None:
        return {}
    envelope = _require_mapping(value, "exposures")
    payload = _require_mapping(envelope.get("payload", envelope), "exposures.payload")
    counts: dict[str, int] = {}
    timeseries = payload.get("timeseries")
    if isinstance(timeseries, dict):
        points = _items(timeseries.get("points"), "exposures.timeseries.points")
        for point in points:
            identities = point.get("new_identities")
            if not isinstance(identities, dict):
                continue
            for variant, count in identities.items():
                if isinstance(variant, str) and _as_int(count) is not None:
                    counts[variant] = counts.get(variant, 0) + int(count)
    return counts


def _variant_key(spec: FlagSpecification, strategy: EnforcementStrategy) -> str:
    for variant in spec.variants:
        if variant.value is strategy:
            return variant.key
    return strategy.value


def _feature_identity(item: Mapping[str, Any]) -> tuple[int | None, str | None]:
    feature = item.get("feature")
    if isinstance(feature, dict):
        return _as_int(feature.get("id")), (
            str(feature["name"]) if isinstance(feature.get("name"), str) else None
        )
    identifier = _as_int(feature)
    return identifier, None


class FlagsmithResultsReader:
    """Read provider results through the existing Management API client.

    ``admin=None`` represents missing/invalid credentials: the reader reports
    an explicit unavailable state and performs no network calls. A short-lived
    in-process cache avoids repeated reads of a rate-limited provider; cached
    snapshots keep their original retrieval timestamp and validation mode.
    """

    def __init__(
        self,
        admin: ExperimentResultsAdmin | None = None,
        *,
        spec: FlagSpecification | None = None,
        metric_name: str = PRIMARY_METRIC_NAME,
        clock: Callable[[], datetime] | None = None,
        cache_ttl_seconds: float = 300.0,
        validation_mode: Literal["live", "mocked"] = "live",
    ) -> None:
        if cache_ttl_seconds < 0:
            raise ValueError("cache_ttl_seconds must be non-negative")
        if validation_mode not in ("live", "mocked"):
            raise ValueError("validation_mode must be 'live' or 'mocked'")
        self._admin = admin
        self._spec = spec or default_flag_spec()
        self._metric_name = metric_name
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._ttl = cache_ttl_seconds
        self._validation_mode = validation_mode
        self._cache: dict[tuple[Any, ...], tuple[datetime, ProviderResults]] = {}
        self._lock = Lock()

    def refresh_cache(self) -> None:
        """Drop cached snapshots so the next read goes to the provider."""

        with self._lock:
            self._cache.clear()

    def read(
        self,
        *,
        baseline: EnforcementStrategy = EnforcementStrategy.PERMISSION_ONLY,
        candidate: EnforcementStrategy = EnforcementStrategy.TASK_CONTRACT,
        refresh: bool = False,
    ) -> ProviderResults:
        """Return a provider-observed snapshot for the configured flag."""

        if baseline is candidate:
            raise ValueError("baseline and candidate must differ")
        key = (self._spec.flag_name, self._metric_name, baseline, candidate)
        now = self._clock()
        if not refresh and self._ttl > 0:
            with self._lock:
                cached = self._cache.get(key)
            if cached is not None and (now - cached[0]).total_seconds() <= self._ttl:
                return cached[1]
        snapshot = self._read_provider(now, baseline=baseline, candidate=candidate)
        cacheable = (
            ProviderResultStatus.AVAILABLE,
            ProviderResultStatus.PENDING,
            ProviderResultStatus.INCOMPLETE,
        )
        if snapshot.status in cacheable and self._ttl > 0:
            with self._lock:
                self._cache[key] = (now, snapshot)
        return snapshot

    def _unavailable(
        self, now: datetime, reason: str, *, warnings: tuple[str, ...] = ()
    ) -> ProviderResults:
        return ProviderResults(
            retrieved_at=_utc_timestamp(now),
            validation_mode=self._validation_mode,
            status=ProviderResultStatus.UNAVAILABLE,
            reason=reason,
            flag_name=self._spec.flag_name,
            warnings=warnings,
        )

    def _result(
        self,
        now: datetime,
        status: ProviderResultStatus,
        *,
        reason: str | None = None,
        **fields: Any,
    ) -> ProviderResults:
        defaults: dict[str, Any] = {
            "retrieved_at": _utc_timestamp(now),
            "validation_mode": self._validation_mode,
            "status": status,
            "reason": reason,
            "flag_name": self._spec.flag_name,
            "warnings": (
                "Flagsmith Experimentation is Beta; manual dashboard inspection "
                "is required to confirm the Exposures/Results panels",
                "provider win probability is descriptive only and never "
                "authorises a rollout",
            ),
        }
        defaults.update(fields)
        return ProviderResults(**defaults)

    def _read_provider(
        self,
        now: datetime,
        *,
        baseline: EnforcementStrategy,
        candidate: EnforcementStrategy,
    ) -> ProviderResults:
        admin = self._admin
        if admin is None:
            return self._unavailable(now, "credentials_not_configured")
        try:
            feature = admin.find_feature(self._spec.flag_name)
            if not isinstance(feature, dict):
                return self._unavailable(now, "flag_not_found")
            feature_pk = _as_int(feature.get("id"))
            if feature_pk is None:
                raise ProviderResultError("feature id missing")

            experiments = _items(admin.list_experiments(), "experiments")
            matched: dict[str, Any] | None = None
            for item in experiments:
                item_feature_id, item_feature_name = _feature_identity(item)
                if item_feature_id == feature_pk and (
                    item_feature_name is None
                    or item_feature_name == self._spec.flag_name
                ):
                    matched = item
                    break
            if matched is None:
                return self._unavailable(now, "experiment_not_found")
            experiment_id = _as_int(matched.get("id"))
            if experiment_id is None:
                raise ProviderResultError("experiment id missing")

            detail = _require_mapping(
                admin.get_experiment(experiment_id), "experiment"
            )
            detail_feature_id, detail_feature_name = _feature_identity(detail)
            if detail_feature_id != feature_pk or (
                detail_feature_name is not None
                and detail_feature_name != self._spec.flag_name
            ):
                return self._unavailable(now, "experiment_flag_mismatch")

            metrics = _items(
                admin.list_experiment_metrics(self._metric_name), "experiment_metrics"
            )
            metric = next(
                (
                    item
                    for item in metrics
                    if item.get("name") == self._metric_name
                ),
                None,
            )
            if metric is None:
                return self._unavailable(
                    now, "metric_not_found", warnings=self._manual_warning()
                )
            metric_id = _as_int(metric.get("id"))
            definition = metric.get("definition")
            if metric_id is None or not isinstance(definition, dict) or definition.get("event") != self._metric_name:
                return self._unavailable(
                    now, "metric_definition_mismatch", warnings=self._manual_warning()
                )
            links = _items(
                admin.list_experiment_metric_links(experiment_id), "metric_links"
            )
            attached = any(
                _as_int(link.get("metric")) == metric_id
                or link.get("metric_name") == self._metric_name
                for link in links
            )
            if not attached:
                return self._unavailable(
                    now, "metric_not_attached", warnings=self._manual_warning()
                )

            raw_results = admin.get_experiment_results(experiment_id)
            if not isinstance(raw_results, dict):
                return self._result(
                    now,
                    ProviderResultStatus.PENDING,
                    reason="results_not_computed",
                    experiment_id=experiment_id,
                    experiment_name=str(detail.get("name") or "") or None,
                    experiment_status=_status(detail),
                    feature_id=feature_pk,
                    metric=self._metric_name,
                    metric_id=metric_id,
                    metric_attached=True,
                    warnings=self._manual_warning(),
                )
            envelope = raw_results.get("results", raw_results)
            if envelope is None:
                return self._result(
                    now,
                    ProviderResultStatus.PENDING,
                    reason="results_not_computed",
                    experiment_id=experiment_id,
                    experiment_name=str(detail.get("name") or "") or None,
                    experiment_status=_status(detail),
                    feature_id=feature_pk,
                    metric=self._metric_name,
                    metric_id=metric_id,
                    metric_attached=True,
                    warnings=self._manual_warning(),
                )
            computation = _require_mapping(envelope, "results")
            as_of = computation.get("as_of")
            is_final = computation.get("is_final")
            payload = _require_mapping(computation.get("payload"), "results.payload")
            result_feature = payload.get("feature")
            if isinstance(result_feature, str) and result_feature != self._spec.flag_name:
                return self._unavailable(
                    now, "result_feature_mismatch", warnings=self._manual_warning()
                )

            stats = _parse_statistics(payload)
            raw_exposures = admin.get_experiment_exposures(experiment_id)
            exposure_counts: dict[str, int] = {}
            exposures_available = False
            if isinstance(raw_exposures, dict) and raw_exposures.get("exposures") is not None:
                exposures_available = True
                exposure_counts = _parse_exposures(raw_exposures["exposures"])

            metric_result = next(
                (
                    item
                    for item in stats.metrics
                    if _as_int(item.get("metric_id")) == metric_id
                ),
                None,
            )
            variants = stats.variants
            if not variants and metric_result is not None:
                variants = _parse_variants(metric_result.get("variants"))
            common: dict[str, Any] = {
                "experiment_id": experiment_id,
                "experiment_name": str(detail.get("name") or "") or None,
                "experiment_status": _status(detail),
                "feature_id": feature_pk,
                "metric": self._metric_name,
                "metric_id": metric_id,
                "metric_attached": True,
                "variants": variants,
                "exposures_available": exposures_available,
                "exposure_counts": exposure_counts,
                "as_of": as_of if isinstance(as_of, str) else None,
                "is_final": is_final if isinstance(is_final, bool) else None,
                "srm_p_value": stats.srm_p_value,
                "warnings": self._manual_warning(),
            }
            if metric_result is None:
                return self._result(
                    now,
                    ProviderResultStatus.INCOMPLETE,
                    reason="metric_result_missing",
                    **common,
                )
            probabilities = _parse_probability(
                metric_result,
                candidate_value=_variant_key(self._spec, candidate),
                baseline_value=_variant_key(self._spec, baseline),
                candidate=candidate,
                baseline=baseline,
                metric_name=self._metric_name,
                retrieved_at=_utc_timestamp(now),
            )
            if probabilities is None:
                return self._result(
                    now,
                    ProviderResultStatus.INCOMPLETE,
                    reason="statistics_missing",
                    sample_size_warning=_sample_warning(metric_result),
                    **common,
                )
            return self._result(
                now,
                ProviderResultStatus.AVAILABLE,
                win_probability=probabilities,
                statistics_available=True,
                sample_size_warning=_sample_warning(metric_result),
                **common,
            )
        except FlagsmithAPITimeoutError:
            return self._unavailable(now, "provider_timeout")
        except (FlagsmithAPIError, AssignmentConfigurationError):
            return self._unavailable(now, "provider_error")
        except ProviderResultError:
            return self._result(
                now, ProviderResultStatus.MALFORMED, reason="invalid_payload"
            )
        except Exception:
            # Provider responses are untrusted; never echo their contents.
            return self._unavailable(now, "provider_error")

    @staticmethod
    def _manual_warning() -> tuple[str, ...]:
        return (
            "Flagsmith Experimentation is Beta; manual dashboard inspection "
            "is required to confirm the Exposures/Results panels",
            "provider win probability is descriptive only and never "
            "authorises a rollout",
        )


def _status(detail: Mapping[str, Any]) -> str | None:
    value = detail.get("status")
    return str(value) if isinstance(value, str) else None


def _sample_warning(metric_result: Mapping[str, Any]) -> str | None:
    value = metric_result.get("conversions_timeseries")
    if isinstance(value, dict) and isinstance(value.get("sample_size_warning"), str):
        return value["sample_size_warning"]
    inference = metric_result.get("inference")
    if isinstance(inference, dict):
        for item in inference.values():
            if isinstance(item, dict) and isinstance(
                item.get("sample_size_warning"), str
            ):
                return item["sample_size_warning"]
    return None


def _parse_probability(
    metric_result: Mapping[str, Any],
    *,
    candidate_value: str,
    baseline_value: str,
    candidate: EnforcementStrategy,
    baseline: EnforcementStrategy,
    metric_name: str,
    retrieved_at: str,
) -> ProviderWinProbability | None:
    """Extract Flagsmith's own chance_to_win; never derive one locally."""

    inference = metric_result.get("inference")
    if not isinstance(inference, dict) or not inference:
        return None
    variant_stats = metric_result.get("variants")
    known_variants = set(variant_stats) if isinstance(variant_stats, dict) else set()
    candidate_key = next(
        (
            key
            for key in inference
            if key in (candidate_value, candidate.value)
        ),
        None,
    )
    if candidate_key is None:
        return None
    entry = inference.get(candidate_key)
    if not isinstance(entry, dict):
        return None
    chance = _as_float(entry.get("chance_to_win"))
    if chance is None or not 0.0 <= chance <= 1.0:
        return None
    lift = _as_float(entry.get("lift"))
    low = _as_float(entry.get("ci_low"))
    high = _as_float(entry.get("ci_high"))
    interval = (low, high) if low is not None and high is not None else None
    if "control" in known_variants:
        baseline_key = "control"
        baseline_strategy = None
    else:
        baseline_key = baseline_value
        baseline_strategy = baseline
    return ProviderWinProbability(
        metric=metric_name,
        baseline_variant=baseline_key,
        candidate_variant=str(candidate_key),
        baseline=baseline_strategy,
        candidate=candidate,
        chance_to_win=chance,
        lift=lift,
        credible_interval=interval,
        retrieved_at=retrieved_at,
    )
