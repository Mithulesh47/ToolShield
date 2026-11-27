"""Consolidated results reader and statistical comparison endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from ...analytics.models import (
    ExperimentOutcomeReport,
    ExperimentResults,
    WinProbability,
)
from ...integrations.flagsmith.results import ProviderResults
from ...schemas import EnforcementStrategy
from ..dependencies import ProviderResultsReaderDep, ResultsReaderDep

__all__ = ["router"]

router = APIRouter(prefix="/api/results", tags=["results"])


@router.get("/flagsmith", response_model=ProviderResults)
def flagsmith_results(
    reader: ProviderResultsReaderDep,
    baseline: EnforcementStrategy = Query(default=EnforcementStrategy.PERMISSION_ONLY),
    candidate: EnforcementStrategy = Query(default=EnforcementStrategy.TASK_CONTRACT),
    refresh: bool = Query(default=False),
) -> ProviderResults:
    """Provider-reported results, including explicit unavailable states.

    This endpoint never returns a locally calculated win probability or a
    placeholder value. A probability is present only when Flagsmith supplied
    valid statistics for the attached primary metric.
    """

    try:
        return reader.read(baseline=baseline, candidate=candidate, refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/experiments", response_model=list[dict])
def list_experiments(reader: ResultsReaderDep) -> list[dict]:
    return reader.list_experiments()


@router.get(
    "/experiments/{experiment_id}", response_model=ExperimentResults
)
def get_results(experiment_id: str, reader: ResultsReaderDep) -> ExperimentResults:
    result = reader.results(experiment_id)
    if result is None:
        raise HTTPException(status_code=404, detail="experiment results not found")
    return result


@router.get(
    "/experiments/{experiment_id}/outcomes",
    response_model=ExperimentOutcomeReport,
)
def experiment_outcomes(
    experiment_id: str, reader: ResultsReaderDep
) -> ExperimentOutcomeReport:
    """Aggregated, experiment-only session outcomes for the dashboard chart."""

    return reader.outcome_breakdown(experiment_id)


@router.get("/experiments/{experiment_id}/export")
def export_results(experiment_id: str, reader: ResultsReaderDep) -> JSONResponse:
    payload = reader.export(experiment_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="experiment results not found")
    return JSONResponse(
        content=payload,
        headers={
            "Content-Disposition": (
                f'attachment; filename="toolshield-{experiment_id}-results.json"'
            )
        },
    )


@router.get(
    "/experiments/{experiment_id}/win-probability",
    response_model=WinProbability,
)
def win_probability(
    experiment_id: str,
    reader: ResultsReaderDep,
    baseline: EnforcementStrategy = Query(default=EnforcementStrategy.PERMISSION_ONLY),
    candidate: EnforcementStrategy = Query(default=EnforcementStrategy.TASK_CONTRACT),
    samples: int = Query(default=20_000, ge=100, le=100_000),
) -> WinProbability:
    try:
        result = reader.win_probability(
            experiment_id, baseline=baseline, candidate=candidate, samples=samples
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if result is None:
        raise HTTPException(status_code=404, detail="experiment results not found")
    return result
