"""Rollout and rollback management with explicit operator approval."""

from __future__ import annotations

from fastapi import APIRouter, Query, status

from ..dependencies import DbSession, RolloutServiceDep
from ..schemas import (
    RolloutAction,
    RolloutCreate,
    RolloutEventRead,
    RolloutRead,
    RolloutUpdate,
)

__all__ = ["router"]

router = APIRouter(prefix="/api/rollouts", tags=["rollouts"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=RolloutRead,
)
def create_rollout(
    payload: RolloutCreate, db: DbSession, service: RolloutServiceDep
) -> RolloutRead:
    return RolloutRead.model_validate(
        service.create(
            db,
            experiment_id=payload.experiment_id,
            flag_name=payload.flag_name,
            current_strategy=payload.current_strategy,
            proposed_strategy=payload.proposed_strategy,
            current_percentage=payload.current_percentage,
            target_percentage=payload.target_percentage,
            rationale=payload.rationale,
            operator=payload.operator,
            evidence=payload.evidence,
        )
    )


@router.get("", response_model=list[RolloutRead])
def list_rollouts(
    db: DbSession,
    service: RolloutServiceDep,
    experiment_id: str | None = Query(default=None),
) -> list[RolloutRead]:
    return [
        RolloutRead.model_validate(item)
        for item in service.list(db, experiment_id=experiment_id)
    ]


@router.get("/{rollout_id}", response_model=RolloutRead)
def get_rollout(
    rollout_id: str, db: DbSession, service: RolloutServiceDep
) -> RolloutRead:
    return RolloutRead.model_validate(service.get(db, rollout_id))


@router.patch("/{rollout_id}", response_model=RolloutRead)
def update_rollout(
    rollout_id: str,
    payload: RolloutUpdate,
    db: DbSession,
    service: RolloutServiceDep,
) -> RolloutRead:
    return RolloutRead.model_validate(
        service.update(
            db,
            rollout_id,
            current_percentage=payload.current_percentage,
            target_percentage=payload.target_percentage,
            rationale=payload.rationale,
            operator=payload.operator,
        )
    )


@router.post("/{rollout_id}/request-approval", response_model=RolloutRead)
def request_rollout_approval(
    rollout_id: str,
    payload: RolloutAction,
    db: DbSession,
    service: RolloutServiceDep,
) -> RolloutRead:
    return RolloutRead.model_validate(
        service.request_approval(
            db, rollout_id, actor=payload.actor, reason=payload.reason
        )
    )


@router.post("/{rollout_id}/approve", response_model=RolloutRead)
def approve_rollout(
    rollout_id: str,
    payload: RolloutAction,
    db: DbSession,
    service: RolloutServiceDep,
) -> RolloutRead:
    return RolloutRead.model_validate(
        service.approve(
            db,
            rollout_id,
            actor=payload.actor,
            reason=payload.reason,
            explicit_approval=payload.approved,
        )
    )


@router.post("/{rollout_id}/start", response_model=RolloutRead)
def start_rollout(
    rollout_id: str,
    payload: RolloutAction,
    db: DbSession,
    service: RolloutServiceDep,
) -> RolloutRead:
    return RolloutRead.model_validate(
        service.start(
            db,
            rollout_id,
            actor=payload.actor,
            reason=payload.reason,
            explicit_approval=payload.approved,
            expected_target_percentage=payload.expected_target_percentage,
        )
    )


@router.post("/{rollout_id}/pause", response_model=RolloutRead)
def pause_rollout(
    rollout_id: str,
    payload: RolloutAction,
    db: DbSession,
    service: RolloutServiceDep,
) -> RolloutRead:
    return RolloutRead.model_validate(
        service.pause(db, rollout_id, actor=payload.actor, reason=payload.reason)
    )


@router.post("/{rollout_id}/rollback", response_model=RolloutRead)
def rollback_rollout(
    rollout_id: str,
    payload: RolloutAction,
    db: DbSession,
    service: RolloutServiceDep,
) -> RolloutRead:
    return RolloutRead.model_validate(
        service.rollback(db, rollout_id, actor=payload.actor, reason=payload.reason)
    )


@router.get("/{rollout_id}/history", response_model=list[RolloutEventRead])
def rollout_history(
    rollout_id: str, db: DbSession, service: RolloutServiceDep
) -> list[RolloutEventRead]:
    return [
        RolloutEventRead.model_validate(item)
        for item in service.history(db, rollout_id)
    ]
