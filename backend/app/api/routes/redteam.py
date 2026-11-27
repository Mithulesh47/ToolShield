"""Red-team arena endpoints: catalogue, launch and repeatable results."""

from __future__ import annotations

from fastapi import APIRouter, Query, status

from ..dependencies import DbSession, RedTeamServiceDep
from ..schemas import (
    RedTeamLaunchRequest,
    RedTeamResultRead,
    RedTeamRunRead,
    RedTeamScenarioRead,
)

__all__ = ["router"]

router = APIRouter(prefix="/api/red-team", tags=["red-team"])


@router.get("/scenarios", response_model=list[RedTeamScenarioRead])
def list_scenarios(service: RedTeamServiceDep) -> list[RedTeamScenarioRead]:
    return [RedTeamScenarioRead(**item) for item in service.scenarios()]


@router.post(
    "/runs",
    status_code=status.HTTP_201_CREATED,
    response_model=RedTeamRunRead,
)
def launch_run(
    payload: RedTeamLaunchRequest,
    db: DbSession,
    service: RedTeamServiceDep,
) -> RedTeamRunRead:
    from fastapi import HTTPException

    try:
        report = service.run(
            db, scenario_id=payload.scenario_id, identity_id=payload.identity_id
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "red_team_scenario_not_found", "detail": str(exc)},
        ) from None
    return _read(report)


@router.get("/runs", response_model=list[RedTeamRunRead])
def list_runs(
    db: DbSession,
    service: RedTeamServiceDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[RedTeamRunRead]:
    return [
        _read(service.facts_for_run(db, run))
        for run in service.list_runs(db, limit=limit, offset=offset)
    ]


@router.get("/runs/{run_id}", response_model=RedTeamRunRead)
def get_run(
    run_id: str,
    db: DbSession,
    service: RedTeamServiceDep,
) -> RedTeamRunRead:
    from fastapi import HTTPException

    run = service.get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail={"code": "red_team_run_not_found", "detail": "run not found"})
    return _read(service.facts_for_run(db, run))


@router.get("/results", response_model=list[RedTeamResultRead])
def list_results(
    db: DbSession,
    service: RedTeamServiceDep,
    run_id: str | None = Query(default=None, min_length=1),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[RedTeamResultRead]:
    return [
        RedTeamResultRead(**row.facts())
        for row in service.list_results(db, run_id=run_id, limit=limit, offset=offset)
    ]


def _read(report) -> RedTeamRunRead:
    facts = report.facts()
    run = dict(facts["run"])
    run["results"] = facts["results"]
    return RedTeamRunRead(**run)
