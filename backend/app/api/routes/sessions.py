"""Session creation, retrieval and filtering."""

from __future__ import annotations

from fastapi import APIRouter, Query, status

from ...schemas import EnforcementStrategy, SessionStatus, SourceTag
from ..dependencies import DbSession, SessionServiceDep
from ..schemas import SessionCreate, SessionRead

__all__ = ["router"]

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SessionRead,
)
def create_session(
    payload: SessionCreate,
    db: DbSession,
    service: SessionServiceDep,
) -> SessionRead:
    return service.create(
        db,
        experiment_id=payload.experiment_id,
        identity_id=payload.identity_id,
        variant=payload.variant,
        source=payload.source,
    )


@router.get("", response_model=list[SessionRead])
def list_sessions(
    db: DbSession,
    service: SessionServiceDep,
    experiment_id: str | None = Query(default=None),
    identity_id: str | None = Query(default=None),
    variant: EnforcementStrategy | None = Query(default=None),
    source: SourceTag | None = Query(default=None),
    status_filter: SessionStatus | None = Query(default=None, alias="status"),
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    rows = service.list(
        db,
        experiment_id=experiment_id,
        identity_id=identity_id,
        variant=variant,
        source=source,
        status=status_filter,
    )
    selected = rows[offset:]
    return selected if limit is None else selected[:limit]


@router.get("/{session_id}", response_model=SessionRead)
def get_session(
    session_id: str,
    db: DbSession,
    service: SessionServiceDep,
) -> SessionRead:
    return service.get(db, session_id)
