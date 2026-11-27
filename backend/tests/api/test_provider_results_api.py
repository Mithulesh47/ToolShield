"""P3-20: API tests for provider-derived results and dashboard states.

Flagsmith results used below are MOCKED Pydantic snapshots explicitly labelled
``validation_mode='mocked'``. The no-credential tests assert that the API
returns an explicit unavailable state instead of a local or fake percentage.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.app.api.dependencies import (
    get_ingestion_verifier,
    get_provider_results_reader,
)
from backend.app.integrations.flagsmith.ingestion import (
    EventIngestionEvidence,
    EventIngestionStatus,
)
from backend.app.integrations.flagsmith.results import (
    ProviderResultStatus,
    ProviderResults,
    ProviderVariantResult,
    ProviderWinProbability,
)
from backend.app.schemas import EnforcementStrategy

CREDENTIAL_VARIABLES = (
    "TOOLSHIELD_FLAGSMITH_API_KEY",
    "TOOLSHIELD_FLAGSMITH_PROJECT_ID",
    "TOOLSHIELD_FLAGSMITH_ENVIRONMENT_KEY",
)


@pytest.fixture(autouse=True)
def _no_credentials(monkeypatch):
    for name in CREDENTIAL_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def _unavailable_snapshot() -> ProviderResults:
    return ProviderResults(
        retrieved_at="2026-11-27T12:00:00Z",
        validation_mode="live",
        status=ProviderResultStatus.UNAVAILABLE,
        reason="credentials_not_configured",
        flag_name="toolshield_enforcement_strategy",
    )


def _available_snapshot() -> ProviderResults:
    return ProviderResults(
        retrieved_at="2026-11-27T12:00:00Z",
        validation_mode="mocked",
        status=ProviderResultStatus.AVAILABLE,
        experiment_id=7,
        experiment_name="Mocked experiment",
        experiment_status="completed",
        feature_id=4242,
        flag_name="toolshield_enforcement_strategy",
        metric="safe_task_completed",
        metric_id=11,
        metric_attached=True,
        variants=(
            ProviderVariantResult(
                variant="ts_permission_only_v1", identities=105, value_sum=63.0
            ),
        ),
        exposures_available=True,
        exposure_counts={"ts_permission_only_v1": 105},
        statistics_available=True,
        win_probability=ProviderWinProbability(
            metric="safe_task_completed",
            baseline_variant="control",
            candidate_variant="ts_task_contract_v1",
            candidate=EnforcementStrategy.TASK_CONTRACT,
            chance_to_win=0.97,
            lift=0.33,
            retrieved_at="2026-11-27T12:00:00Z",
        ),
    )


def _unavailable_evidence() -> EventIngestionEvidence:
    return EventIngestionEvidence(
        retrieved_at="2026-11-27T12:00:00Z",
        validation_mode="live",
        status=EventIngestionStatus.UNAVAILABLE,
        reason="credentials_not_configured",
    )


class MockedReader:
    """Dependency override that returns a fixed MOCKED provider snapshot."""

    def __init__(self, snapshot: ProviderResults) -> None:
        self.snapshot = snapshot

    def read(self, **kwargs: object) -> ProviderResults:
        return self.snapshot


class MockedVerifier:
    """Dependency override returning fixed MOCKED ingestion evidence."""

    def __init__(self, evidence: EventIngestionEvidence) -> None:
        self.evidence = evidence

    def verify(self, db: object) -> EventIngestionEvidence:
        return self.evidence


class TestUnavailableProviderApi:
    def test_results_endpoint_is_available_with_explicit_unavailable_state(
        self, client
    ) -> None:
        response = client.get("/api/results/flagsmith")

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "unavailable"
        assert payload["reason"] == "credentials_not_configured"
        assert payload["source"] == "flagsmith_management_api"
        assert payload["validation_mode"] == "live"
        assert payload["retrieved_at"].endswith("Z")
        assert payload["win_probability"] is None
        assert "probability_candidate_better" not in payload

    def test_dashboard_states_real_results_as_unavailable(self, client) -> None:
        response = client.get("/api/dashboard/flagsmith")

        assert response.status_code == 200
        payload = response.json()
        assert payload["results"]["status"] == "unavailable"
        assert payload["results"]["win_probability"] is None
        assert payload["ingestion"]["status"] == "unavailable"
        assert payload["ingestion"]["manual_dashboard_verification_required"] is True

    def test_provider_endpoint_never_returns_local_win_probability_fields(
        self, client
    ) -> None:
        payload = client.get("/api/results/flagsmith").json()

        assert "model" not in payload
        assert "p_value_two_sided" not in payload
        assert "baseline_sessions" not in payload
        assert payload["win_probability"] is None


class TestMockedProviderResultsApi:
    def test_mocked_provider_probability_is_labelled_as_mocked(self, api_env) -> None:
        app = api_env.app
        app.dependency_overrides[get_provider_results_reader] = (
            lambda: MockedReader(_available_snapshot())
        )
        app.dependency_overrides[get_ingestion_verifier] = (
            lambda: MockedVerifier(_unavailable_evidence())
        )
        try:
            response = api_env.client.get("/api/results/flagsmith")
            assert response.status_code == 200
            payload = response.json()
            assert payload["validation_mode"] == "mocked"
            assert payload["status"] == "available"
            probability = payload["win_probability"]
            assert probability["chance_to_win"] == 0.97
            assert probability["source"] == "flagsmith_management_api"
            assert probability["retrieved_at"] == "2026-11-27T12:00:00Z"
            assert payload["retrieved_at"] == probability["retrieved_at"]

            dashboard = api_env.client.get("/api/dashboard/flagsmith")
            assert dashboard.status_code == 200
            state = dashboard.json()
            assert state["validation_mode"] == "mocked"
            assert state["results"]["win_probability"]["chance_to_win"] == 0.97
        finally:
            app.dependency_overrides.clear()

    def test_mocked_snapshot_can_be_incomplete_without_probability(self, api_env) -> None:
        snapshot = _unavailable_snapshot().model_copy(
            update={
                "validation_mode": "mocked",
                "status": ProviderResultStatus.INCOMPLETE,
                "reason": "statistics_missing",
            }
        )
        app = api_env.app
        app.dependency_overrides[get_provider_results_reader] = lambda: MockedReader(snapshot)
        app.dependency_overrides[get_ingestion_verifier] = (
            lambda: MockedVerifier(_unavailable_evidence())
        )
        try:
            payload = api_env.client.get("/api/dashboard/flagsmith").json()
            assert payload["results"]["status"] == "incomplete"
            assert payload["results"]["win_probability"] is None
            assert payload["validation_mode"] == "mocked"
        finally:
            app.dependency_overrides.clear()

    def test_baseline_and_candidate_must_differ(self, client) -> None:
        response = client.get(
            "/api/results/flagsmith",
            params={
                "baseline": "permission_only",
                "candidate": "permission_only",
            },
        )

        assert response.status_code == 422


def test_retrieval_timestamp_is_utc() -> None:
    """Sanity check for the fixed mocked timestamp used by these tests."""

    moment = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
    assert moment.isoformat().replace("+00:00", "Z") == "2026-11-27T12:00:00Z"
