"""HTTP contract for the shadow-evaluation endpoint (mocked reader, no provider)."""

from __future__ import annotations

from datetime import datetime, timezone

from backend.app.analytics.models import (
    ShadowEvaluationReport,
    ShadowEvaluationRow,
)
from backend.app.schemas import EnforcementStrategy


class StubReader:
    def __init__(self, report: ShadowEvaluationReport) -> None:
        self.report = report

    def shadow_evaluation(self) -> ShadowEvaluationReport:
        return self.report


def _report(status: str) -> ShadowEvaluationReport:
    available = status == "available"
    return ShadowEvaluationReport(
        status=status,  # type: ignore[arg-type]
        reason=None if available else "no_shadow_evaluation_data",
        retrieved_at=datetime.now(timezone.utc).isoformat(),
        total_sessions=30 if available else 0,
        strategies=(
            (
                ShadowEvaluationRow(
                    strategy=EnforcementStrategy.PERMISSION_ONLY,
                    session_count=30,
                    completed_count=18,
                    intervention_count=6,
                    task_completion_rate=0.6,
                    denial_rate=0.2,
                    intervention_rate=0.2,
                ),
            )
            if available
            else ()
        ),
    )


def test_shadow_evaluation_endpoint_returns_source_labelled_rows(api_env) -> None:
    api_env.app.state.results_reader = StubReader(_report("available"))
    response = api_env.client.get("/api/dashboard/shadow-evaluation")

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "shadow_evaluation_store"
    assert body["status"] == "available"
    assert body["total_sessions"] == 30
    assert body["strategies"][0]["strategy"] == "permission_only"
    assert body["strategies"][0]["intervention_count"] == 6


def test_shadow_evaluation_endpoint_returns_unavailable_state(api_env) -> None:
    api_env.app.state.results_reader = StubReader(_report("unavailable"))
    response = api_env.client.get("/api/dashboard/shadow-evaluation")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["reason"] == "no_shadow_evaluation_data"
    assert body["strategies"] == []
    assert body["total_sessions"] == 0
