"""Dashboard backend APIs backed entirely by persisted experiment data."""

from __future__ import annotations

from fastapi import APIRouter, Query

from ...analytics.models import (
    AnalyticsSummary,
    DashboardOverview,
    ExperimentResults,
    SessionDetail,
    SessionSummary,
    ShadowEvaluationReport,
    StrategyMetrics,
)
from ...integrations.flagsmith.ingestion import ProviderDashboardState
from ...schemas import EnforcementStrategy, SessionStatus, SourceTag
from ..dependencies import (
    DbSession,
    IngestionVerifierDep,
    ProviderResultsReaderDep,
    ResultsReaderDep,
)

__all__ = ["router"]

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/overview", response_model=DashboardOverview)
def overview(reader: ResultsReaderDep) -> DashboardOverview:
    return reader.overview()


@router.get("/flagsmith", response_model=ProviderDashboardState)
def flagsmith_state(
    db: DbSession,
    reader: ProviderResultsReaderDep,
    verifier: IngestionVerifierDep,
) -> ProviderDashboardState:
    """Provider-derived dashboard state, separate from persisted local results."""

    results = reader.read()
    return ProviderDashboardState(
        retrieved_at=results.retrieved_at,
        validation_mode=results.validation_mode,
        results=results,
        ingestion=verifier.verify(db),
    )


@router.get("/experiments", response_model=list[dict])
def list_experiments(reader: ResultsReaderDep) -> list[dict]:
    return reader.list_experiments()


@router.get(
    "/experiments/{experiment_id}/results", response_model=ExperimentResults
)
def experiment_results(
    experiment_id: str, reader: ResultsReaderDep
) -> ExperimentResults:
    from fastapi import HTTPException

    result = reader.results(experiment_id)
    if result is None:
        raise HTTPException(status_code=404, detail="experiment results not found")
    return result


@router.get(
    "/experiments/{experiment_id}/comparison",
    response_model=list[StrategyMetrics],
)
def strategy_comparison(
    experiment_id: str, reader: ResultsReaderDep
) -> list[StrategyMetrics]:
    from fastapi import HTTPException

    result = reader.results(experiment_id)
    if result is None:
        raise HTTPException(status_code=404, detail="experiment results not found")
    return list(result.strategies)


@router.get(
    "/shadow-evaluation", response_model=ShadowEvaluationReport
)
def shadow_evaluation(reader: ResultsReaderDep) -> ShadowEvaluationReport:
    """Shadow policy evaluation only — never experiment or Flagsmith results."""

    return reader.shadow_evaluation()


@router.get("/sessions", response_model=list[SessionSummary])
def list_sessions(
    reader: ResultsReaderDep,
    experiment_id: str | None = Query(default=None),
    identity_id: str | None = Query(default=None),
    variant: EnforcementStrategy | None = Query(default=None),
    task_type: str | None = Query(default=None),
    agent_profile: str | None = Query(default=None),
    source: SourceTag | None = Query(default=None),
    status: SessionStatus | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[SessionSummary]:
    _, rows = reader.sessions(
        experiment_id=experiment_id,
        identity_id=identity_id,
        variant=variant,
        task_type=task_type,
        agent_profile=agent_profile,
        source=source,
        status=status,
        search=search,
        limit=limit,
        offset=offset,
    )
    return rows


@router.get("/sessions/count", response_model=dict)
def session_count(
    reader: ResultsReaderDep,
    experiment_id: str | None = Query(default=None),
    identity_id: str | None = Query(default=None),
    variant: EnforcementStrategy | None = Query(default=None),
    task_type: str | None = Query(default=None),
    agent_profile: str | None = Query(default=None),
    source: SourceTag | None = Query(default=None),
    status: SessionStatus | None = Query(default=None),
    search: str | None = Query(default=None),
) -> dict:
    total, _ = reader.sessions(
        experiment_id=experiment_id,
        identity_id=identity_id,
        variant=variant,
        task_type=task_type,
        agent_profile=agent_profile,
        source=source,
        status=status,
        search=search,
        limit=1,
    )
    return {"total": total}


@router.get("/sessions/{session_id}", response_model=SessionDetail)
def session_detail(session_id: str, reader: ResultsReaderDep) -> SessionDetail:
    from fastapi import HTTPException

    detail = reader.session_detail(session_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="session not found")
    return detail


@router.get("/analytics", response_model=AnalyticsSummary)
def analytics(
    reader: ResultsReaderDep,
    experiment_id: str | None = Query(default=None),
) -> AnalyticsSummary:
    return reader.analytics(experiment_id)
