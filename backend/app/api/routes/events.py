"""Standardized event emission and retrieval."""

from __future__ import annotations

from fastapi import APIRouter, status

from ..dependencies import DbSession, EventEmitterDep
from ..schemas import EventCreate, EventEmissionRead, EventRead

__all__ = ["router"]

router = APIRouter(tags=["events"])


@router.post(
    "/api/events",
    status_code=status.HTTP_201_CREATED,
    response_model=EventEmissionRead,
)
def emit_event(
    payload: EventCreate,
    db: DbSession,
    emitter: EventEmitterDep,
) -> EventEmissionRead:
    emission = emitter.emit(
        db,
        session_id=payload.session_id,
        event_name=payload.event_name,
        source=payload.source,
        payload=payload.payload,
        idempotency_key=payload.idempotency_key,
    )
    return EventEmissionRead(
        event=EventRead.model_validate(emission.event),
        created=emission.created,
    )


@router.get(
    "/api/sessions/{session_id}/events",
    response_model=list[EventRead],
)
def list_session_events(
    session_id: str,
    db: DbSession,
    emitter: EventEmitterDep,
):
    return [
        EventRead.model_validate(item)
        for item in emitter.list_for_session(db, session_id)
    ]
