"""Shadow-evaluation create and retrieval endpoints.

Every request is evaluated against all three existing policies without a
gateway execution pipeline, an event emitter, an outbox, or a Flagsmith client.
Only the dedicated shadow tables are written.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Query, status

from ...platform.errors import ShadowEvaluationNotFoundError
from ...schemas import ToolProposal
from ...shadow_evaluation import ShadowEvaluationService
from ..dependencies import DbSession, ShadowEvaluationServiceDep
from ..schemas import (
    ShadowEvaluationCreate,
    ShadowEvaluationRead,
    ShadowPolicyDecisionRead,
)

__all__ = ["router"]

router = APIRouter(
    prefix="/api/shadow-evaluations", tags=["shadow-evaluations"]
)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ShadowEvaluationRead,
)
def create_shadow_evaluation(
    payload: ShadowEvaluationCreate,
    db: DbSession,
    service: ShadowEvaluationServiceDep,
) -> ShadowEvaluationRead:
    """Evaluate an identical proposal against all policies; execute nothing."""

    row = service.evaluate(
        db,
        proposal=ToolProposal(
            session_id=payload.session_id,
            tool=payload.tool_name,
            operation=payload.operation,
            arguments=payload.arguments,
            requested_data_classes=payload.requested_data_classes,
        ),
        security_context=payload.security_context,
        task_contract=payload.task_contract,
    )
    return _read_model(db, service, row)


@router.get("", response_model=list[ShadowEvaluationRead])
def list_shadow_evaluations(
    db: DbSession,
    service: ShadowEvaluationServiceDep,
    session_id: str | None = Query(default=None, min_length=1),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[ShadowEvaluationRead]:
    """List stored shadow evaluations, never experiment or provider results."""

    rows = service.list(db, session_id=session_id, limit=limit, offset=offset)
    return [_read_model(db, service, row) for row in rows]


@router.get("/{evaluation_id}", response_model=ShadowEvaluationRead)
def get_shadow_evaluation(
    evaluation_id: str,
    db: DbSession,
    service: ShadowEvaluationServiceDep,
) -> ShadowEvaluationRead:
    row = service.get(db, evaluation_id)
    if row is None:
        raise ShadowEvaluationNotFoundError(evaluation_id)
    return _read_model(db, service, row)


def _read_model(
    db: DbSession,
    service: ShadowEvaluationService,
    row: Any,
) -> ShadowEvaluationRead:
    """Translate isolated ORM rows into the typed API contract."""

    return ShadowEvaluationRead(
        id=row.id,
        source=row.source.value,
        status=row.status,
        created_at=row.created_at,
        session_id=row.session_id,
        tool=row.tool,
        operation=row.operation,
        proposal=_load(row.redacted_proposal_json),
        baseline=_load(row.baseline_json),
        decisions=[
            ShadowPolicyDecisionRead(
                strategy=decision.strategy,
                status=decision.status,
                decision=decision.decision,
                reason=decision.reason,
                denied_data_classes=_load(decision.denied_data_classes_json),
                approval_required=decision.approval_required,
                executed=decision.executed,
                detail=_load(decision.detail_json),
            )
            for decision in service.decisions_for(db, row.id)
        ],
    )


def _load(raw: str) -> Any:
    return json.loads(raw)
