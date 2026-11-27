"""P3-19: Flagsmith Experimentation results reader tests.

Every provider interaction here is a MOCKED, in-memory transport. No real
Flagsmith account is contacted and no result in this module is external
validation. Test-built results are labelled ``validation_mode='mocked'``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from pydantic import SecretStr

from backend.app.integrations.flagsmith.admin import (
    FlagsmithAdminClient,
    FlagsmithAdminConfig,
    FlagsmithAPITimeoutError,
)
from backend.app.integrations.flagsmith.results import (
    PRIMARY_METRIC_NAME,
    FlagsmithResultsReader,
    ProviderResultStatus,
)
from backend.app.integrations.flagsmith.spec import default_flag_spec
from backend.app.schemas import EnforcementStrategy

FLAG_NAME = "toolshield_enforcement_strategy"
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 11, 27, 12, 5, tzinfo=timezone.utc)


def _experiment(
    feature_id: int = 4242, name: str = FLAG_NAME, experiment_id: int = 7
) -> dict[str, Any]:
    return {
        "id": experiment_id,
        "name": "ToolShield guardrail experiment",
        "status": "completed",
        "feature": {"id": feature_id, "name": name},
        "hypothesis": "Task contract improves safe completion",
    }


def _metric() -> dict[str, Any]:
    return {
        "id": 11,
        "name": PRIMARY_METRIC_NAME,
        "definition": {"version": 1, "event": PRIMARY_METRIC_NAME},
        "aggregation": "occurrence",
        "direction": "up",
    }


def _results(
    *,
    chance: float | None = 0.97,
    identities: int = 105,
    with_inference: bool = True,
) -> dict[str, Any]:
    inference: dict[str, Any] = {}
    if with_inference:
        inference["ts_task_contract_v1"] = {
            "lift": 0.3333,
            "ci_low": 0.12,
            "ci_high": 0.54,
            "chance_to_win": chance,
        }
    return {
        "as_of": "2026-11-27T10:00:00Z",
        "last_error_at": None,
        "refresh_requested_at": None,
        "is_final": True,
        "payload": {
            "feature": FLAG_NAME,
            "srm_p_value": 0.42,
            "metrics": [
                {
                    "metric_id": 11,
                    "variants": {
                        "ts_permission_only_v1": {
                            "n": identities,
                            "sum": 63.0,
                            "sum_squares": 25.2,
                        },
                        "ts_task_contract_v1": {
                            "n": identities,
                            "sum": 84.0,
                            "sum_squares": 13.4,
                        },
                    },
                    "inference": inference,
                    "conversions_timeseries": {
                        "granularity": "hour",
                        "points": [],
                    },
                }
            ],
            "exposures_timeseries": {"granularity": "hour", "points": []},
        },
    }


def _exposures() -> dict[str, Any]:
    return {
        "as_of": "2026-11-27T10:00:00Z",
        "is_final": True,
        "payload": {
            "excluded_identities": 0,
            "timeseries": {
                "granularity": "hour",
                "points": [
                    {
                        "bucket": "2026-11-27T09:00:00Z",
                        "new_identities": {
                            "ts_permission_only_v1": 105,
                            "ts_task_contract_v1": 105,
                        },
                    }
                ],
            },
        },
    }


class MockedResultsTransport:
    """Audited-path fake: returns provider-shaped payloads without a network."""

    def __init__(
        self,
        *,
        experiments: list[dict[str, Any]] | None = None,
        detail: dict[str, Any] | None = None,
        metrics: list[dict[str, Any]] | None = None,
        links: list[dict[str, Any]] | None = None,
        results: dict[str, Any] | None = None,
        exposures: dict[str, Any] | None = None,
        feature: dict[str, Any] | None = None,
        error_on: str | None = None,
        results_null: bool = False,
    ) -> None:
        self.experiments = [_experiment()] if experiments is None else experiments
        self.detail = detail
        self.metrics = [_metric()] if metrics is None else metrics
        self.links = (
            [{"id": 21, "metric": 11, "metric_name": PRIMARY_METRIC_NAME}]
            if links is None
            else links
        )
        self.results = None if results_null else (_results() if results is None else results)
        self.exposures = _exposures() if exposures is None else exposures
        self.feature = (
            {"id": 4242, "name": FLAG_NAME, "type": "STANDARD"}
            if feature is None
            else feature
        )
        self.error_on = error_on
        self.calls: list[tuple[str, str]] = []

    def request(
        self, method: str, path: str, *, json_body: dict[str, Any] | None = None
    ) -> tuple[int, Any]:
        self.calls.append((method, path))
        if self.error_on and self.error_on in path:
            raise FlagsmithAPITimeoutError(f"{method} {path}")
        route = path.split("?", 1)[0]
        if "/features/" in route and "/features/?search=" in path:
            return 200, [self.feature]
        if route.endswith("/experiments/"):
            return 200, {"count": len(self.experiments), "results": self.experiments}
        if "/experiments/7/metrics/" in route:
            return 200, self.links
        if route.endswith("/experiments/7/results/"):
            return 200, {"results": self.results}
        if route.endswith("/experiments/7/exposures/"):
            return 200, {"exposures": self.exposures}
        if "/experiment-metrics/" in route:
            return 200, {"count": len(self.metrics), "results": self.metrics}
        if route.endswith("/experiments/7/"):
            return 200, self.detail if self.detail is not None else self.experiments[0]
        raise AssertionError(f"unexpected audited path: {method} {path}")


def _reader(transport: MockedResultsTransport, *, clock=lambda: NOW, **kwargs: Any):
    config = FlagsmithAdminConfig(
        api_key=SecretStr("mocked-management-key"),
        project_id="1",
        environment_key=SecretStr("mocked-environment-key"),
    )
    admin = FlagsmithAdminClient(config, transport=transport)
    return FlagsmithResultsReader(
        admin, clock=clock, validation_mode="mocked", **kwargs
    )


class TestMockedResultRetrieval:
    def test_successful_retrieval_and_provider_association(self) -> None:
        transport = MockedResultsTransport()
        reader = _reader(transport)

        result = reader.read()

        assert result.status is ProviderResultStatus.AVAILABLE
        assert result.reason is None
        assert result.validation_mode == "mocked"
        assert result.source == "flagsmith_management_api"
        assert result.retrieved_at == "2026-11-27T12:00:00Z"
        assert result.experiment_id == 7
        assert result.feature_id == 4242
        assert result.flag_name == FLAG_NAME
        assert result.metric == PRIMARY_METRIC_NAME
        assert result.metric_id == 11
        assert result.metric_attached is True
        assert result.is_final is True
        assert result.as_of == "2026-11-27T10:00:00Z"
        assert result.exposure_counts == {
            "ts_permission_only_v1": 105,
            "ts_task_contract_v1": 105,
        }
        probability = result.win_probability
        assert probability is not None
        assert probability.chance_to_win == 0.97
        assert probability.candidate is EnforcementStrategy.TASK_CONTRACT
        assert probability.candidate_variant == "ts_task_contract_v1"
        assert probability.baseline_variant == "ts_permission_only_v1"
        assert probability.baseline is EnforcementStrategy.PERMISSION_ONLY
        assert probability.source == "flagsmith_management_api"
        assert probability.retrieved_at == result.retrieved_at
        # Only verified GET operations; no refresh/start/mutation endpoints.
        assert transport.calls
        assert all(method == "GET" for method, _ in transport.calls)
        assert any(path.endswith("/experiments/7/results/") for _, path in transport.calls)
        assert any(
            path.endswith("/experiments/7/exposures/") for _, path in transport.calls
        )
        assert not any("refresh" in path or "start" in path for _, path in transport.calls)

    def test_provider_control_variant_is_labelled_as_control(self) -> None:
        results = _results()
        results["payload"]["metrics"][0]["variants"]["control"] = {
            "n": 105,
            "sum": 63.0,
            "sum_squares": 25.2,
        }

        result = _reader(MockedResultsTransport(results=results)).read()

        probability = result.win_probability
        assert probability is not None
        assert probability.baseline_variant == "control"
        assert probability.baseline is None

    def test_missing_experiment_is_unavailable_not_zero(self) -> None:
        reader = _reader(MockedResultsTransport(experiments=[]))

        result = reader.read()

        assert result.status is ProviderResultStatus.UNAVAILABLE
        assert result.reason == "experiment_not_found"
        assert result.win_probability is None
        assert result.variants == ()

    def test_missing_metric_is_unavailable(self) -> None:
        reader = _reader(MockedResultsTransport(metrics=[]))

        result = reader.read()

        assert result.status is ProviderResultStatus.UNAVAILABLE
        assert result.reason == "metric_not_found"
        assert result.win_probability is None

    def test_metric_not_attached_is_unavailable(self) -> None:
        reader = _reader(MockedResultsTransport(links=[]))

        result = reader.read()

        assert result.status is ProviderResultStatus.UNAVAILABLE
        assert result.reason == "metric_not_attached"
        assert result.win_probability is None

    def test_experiment_for_another_flag_is_rejected(self) -> None:
        transport = MockedResultsTransport(
            detail=_experiment(feature_id=999, name="another_flag")
        )

        result = _reader(transport).read()

        assert result.status is ProviderResultStatus.UNAVAILABLE
        assert result.reason == "experiment_flag_mismatch"
        assert result.win_probability is None

    def test_incomplete_results_have_no_probability(self) -> None:
        transport = MockedResultsTransport(
            results=_results(with_inference=False),
        )

        result = _reader(transport).read()

        assert result.status is ProviderResultStatus.INCOMPLETE
        assert result.reason == "statistics_missing"
        assert result.win_probability is None
        assert result.variants[0].identities == 105
        assert result.exposure_counts["ts_task_contract_v1"] == 105

    def test_metric_result_missing_for_attached_metric(self) -> None:
        payload = _results()["payload"]
        payload["metrics"][0]["metric_id"] = 999
        result = _reader(
            MockedResultsTransport(results=_results() | {"payload": payload})
        ).read()

        assert result.status is ProviderResultStatus.INCOMPLETE
        assert result.reason == "metric_result_missing"
        assert result.win_probability is None

    def test_null_results_are_pending_not_zero_valued(self) -> None:
        result = _reader(MockedResultsTransport(results_null=True)).read()

        assert result.status is ProviderResultStatus.PENDING
        assert result.reason == "results_not_computed"
        assert result.win_probability is None

    def test_zero_valued_provider_statistics_are_not_unavailable(self) -> None:
        transport = MockedResultsTransport(
            results=_results(chance=0.0, identities=0)
        )

        result = _reader(transport).read()

        assert result.status is ProviderResultStatus.AVAILABLE
        probability = result.win_probability
        assert probability is not None
        assert probability.chance_to_win == 0.0
        assert result.variants[0].identities == 0
        assert not any(
            warning.lower().startswith("unavailable")
            for warning in result.warnings
        )

    def test_malformed_payload_is_explicit_and_not_a_fabricated_result(self) -> None:
        transport = MockedResultsTransport(
            results={"as_of": "2026-11-27T10:00:00Z", "payload": {"metrics": "bad"}}
        )

        result = _reader(transport).read()

        assert result.status is ProviderResultStatus.MALFORMED
        assert result.reason == "invalid_payload"
        assert result.win_probability is None

    def test_timeout_is_distinct_from_missing_data(self) -> None:
        transport = MockedResultsTransport(error_on="/experiments/7/results/")

        result = _reader(transport).read()

        assert result.status is ProviderResultStatus.UNAVAILABLE
        assert result.reason == "provider_timeout"
        assert result.win_probability is None

    def test_provider_http_error_is_not_local_result(self) -> None:
        class ErrorTransport(MockedResultsTransport):
            def request(self, method, path, *, json_body=None):  # type: ignore[no-untyped-def]
                if path.endswith("/experiments/7/results/"):
                    return 500, {"detail": "internal secret"}
                return super().request(method, path, json_body=json_body)

        result = _reader(ErrorTransport()).read()

        assert result.status is ProviderResultStatus.UNAVAILABLE
        assert result.reason == "provider_error"
        assert "internal secret" not in str(result.model_dump())
        assert result.win_probability is None

    def test_missing_credentials_never_call_provider(self) -> None:
        reader = FlagsmithResultsReader(
            None,
            spec=default_flag_spec(),
            clock=lambda: NOW,
            validation_mode="mocked",
        )

        result = reader.read()

        assert result.status is ProviderResultStatus.UNAVAILABLE
        assert result.reason == "credentials_not_configured"
        assert result.win_probability is None
        assert result.retrieved_at == "2026-11-27T12:00:00Z"

    def test_cache_preserves_original_retrieval_timestamp(self) -> None:
        moments = iter([NOW, LATER, LATER])
        transport = MockedResultsTransport()
        reader = _reader(transport, clock=lambda: next(moments))

        first = reader.read()
        cached = reader.read()
        refreshed = reader.read(refresh=True)

        assert first.retrieved_at == cached.retrieved_at == "2026-11-27T12:00:00Z"
        assert cached.status is ProviderResultStatus.AVAILABLE
        assert refreshed.retrieved_at == "2026-11-27T12:05:00Z"
        assert sum(
            path.endswith("/experiments/7/results/") for _, path in transport.calls
        ) == 2

    def test_no_fabricated_probability_field_when_unavailable(self) -> None:
        result = _reader(MockedResultsTransport(experiments=[])).read()
        payload = result.model_dump(mode="json")

        assert "probability_candidate_better" not in payload
        assert payload["win_probability"] is None
        assert payload["status"] == "unavailable"
        assert payload["validation_mode"] == "mocked"


if __name__ == "__main__":  # pragma: no cover - documentation aid
    pytest.main([__file__])
