"""Experiment metadata endpoints.

These manage the platform's experiment records. Execution configuration,
conditions and aggregates remain owned by the existing experiment service and
its SQLite repository.
"""

from __future__ import annotations

from fastapi import APIRouter, status

from ..dependencies import DbSession, ExperimentServiceDep
from ..schemas import ExperimentCreate, ExperimentRead

__all__ = ["router"]

router = APIRouter(prefix="/api/experiments", tags=["experiments"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ExperimentRead,
)
def create_experiment(
    payload: ExperimentCreate,
    db: DbSession,
    service: ExperimentServiceDep,
) -> ExperimentRead:
    return service.create(
        db,
        experiment_id=payload.experiment_id,
        name=payload.name,
        description=payload.description,
        config=payload.config,
    )


@router.get("", response_model=list[ExperimentRead])
def list_experiments(db: DbSession, service: ExperimentServiceDep):
    return service.list(db)


@router.get("/{experiment_id}", response_model=ExperimentRead)
def get_experiment(
    experiment_id: str,
    db: DbSession,
    service: ExperimentServiceDep,
) -> ExperimentRead:
    return service.get(db, experiment_id)
