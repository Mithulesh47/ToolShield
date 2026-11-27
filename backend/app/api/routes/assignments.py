"""Assignment caching and external metric delivery endpoints."""

from __future__ import annotations

from fastapi import APIRouter, status
from sqlmodel import select

from ...platform.models import AssignmentRecord, OutboxEvent
from ..dependencies import (
    AssignmentCacheDep,
    DbSession,
    ExperimentSessionServiceDep,
    OutboxDispatcherDep,
)
from ..schemas import (
    AssignedVariantRead,
    AssignmentResolveRead,
    AssignmentResolveRequest,
    ExperimentSessionCreate,
    ExperimentSessionRead,
    OutboxDispatchRead,
    SessionRead,
)

__all__ = ["router"]

router = APIRouter(tags=["assignments"])


@router.post(
    "/api/assignments/resolve",
    status_code=status.HTTP_200_OK,
    response_model=AssignmentResolveRead,
)
def resolve_assignment(
    payload: AssignmentResolveRequest,
    db: DbSession,
    cache: AssignmentCacheDep,
) -> AssignmentResolveRead:
    record = cache.resolve(
        db,
        experiment_id=payload.experiment_id,
        identity_id=payload.identity_id,
        config_fingerprint=payload.config_fingerprint,
    )
    return AssignmentResolveRead.model_validate(record)


@router.post(
    "/api/experiment-sessions",
    status_code=status.HTTP_201_CREATED,
    response_model=ExperimentSessionRead,
)
def create_experiment_session(
    payload: ExperimentSessionCreate,
    db: DbSession,
    service: ExperimentSessionServiceDep,
) -> ExperimentSessionRead:
    """Create a session with one authoritative Flagsmith assignment."""

    session = service.create(
        db,
        experiment_id=payload.experiment_id,
        config_fingerprint=payload.config_fingerprint,
        identity_id=payload.identity_id,
    )
    assigned = service.assigned_variant(db, session.id)
    return ExperimentSessionRead(
        session=SessionRead.model_validate(session),
        assigned_variant=AssignedVariantRead(
            variant=assigned.variant,
            assignment_id=assigned.assignment_id,
            assignment_fingerprint=assigned.assignment_fingerprint,
            config_fingerprint=assigned.config_fingerprint,
            resolver_source=assigned.resolver_source,
            flag_name=assigned.flag_name,
            resolved_at=assigned.resolved_at,
            externally_assigned=assigned.externally_assigned,
        ),
    )


@router.get(
    "/api/experiment-sessions/{session_id}",
    response_model=AssignedVariantRead,
)
def get_assigned_variant(
    session_id: str,
    db: DbSession,
    service: ExperimentSessionServiceDep,
) -> AssignedVariantRead:
    """Read the cached variant without re-evaluating the flag."""

    assigned = service.assigned_variant(db, session_id)
    return AssignedVariantRead(
        variant=assigned.variant,
        assignment_id=assigned.assignment_id,
        assignment_fingerprint=assigned.assignment_fingerprint,
        config_fingerprint=assigned.config_fingerprint,
        resolver_source=assigned.resolver_source,
        flag_name=assigned.flag_name,
        resolved_at=assigned.resolved_at,
        externally_assigned=assigned.externally_assigned,
    )


@router.get("/api/assignments", response_model=list[AssignmentResolveRead])
def list_assignments(db: DbSession) -> list[AssignmentResolveRead]:
    rows = db.exec(select(AssignmentRecord)).all()
    return [AssignmentResolveRead.model_validate(row) for row in rows]


@router.post("/api/events/outbox/dispatch", response_model=OutboxDispatchRead)
def dispatch_outbox(db: DbSession, dispatcher: OutboxDispatcherDep) -> OutboxDispatchRead:
    report = dispatcher.dispatch_pending(db)
    return OutboxDispatchRead(
        processed=report.processed,
        sent=report.sent,
        failed=report.failed,
        deferred=report.deferred,
    )


@router.get("/api/events/outbox", response_model=list[dict])
def list_outbox(db: DbSession) -> list[dict]:
    rows = db.exec(
        select(OutboxEvent).order_by(OutboxEvent.created_at, OutboxEvent.id)
    ).all()
    return [
        {
            "id": row.id,
            "event_id": row.event_id,
            "target": row.target,
            "operation": row.operation,
            "status": row.status.value,
            "source": row.source.value,
            "delivery_status": row.delivery_status.value,
            "receipt_status": row.receipt_status,
            "receipt_accepted": row.receipt_accepted,
            "receipt_rejected_count": row.receipt_rejected_count,
            "attempts": row.attempts,
            "last_error": row.last_error,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "sent_at": row.sent_at.isoformat() if row.sent_at else None,
        }
        for row in rows
    ]
