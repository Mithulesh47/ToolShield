"""Approval-controlled rollout workflow (P3-17).

These endpoints are additive: the original ``/api/rollouts`` routes keep their
legacy semantics, while this router exposes the mandatory
PROPOSED → APPROVED → APPLIED → ROLLED_BACK workflow with separate approval and
application operations.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Query, status

from ..dependencies import DbSession, RolloutWorkflowServiceDep
from ..schemas import (
    RolloutEventRead,
    RolloutProposalAction,
    RolloutProposalCreate,
    RolloutProposalRead,
)
from ...platform.errors import RolloutConfigurationError
from ...platform.models import Rollout, RolloutWorkflowState
from ...platform.rollout_config import config_from_json

__all__ = ["router"]

router = APIRouter(prefix="/api/rollout-proposals", tags=["rollout-approvals"])


def _config(raw: str | None) -> dict[str, Any]:
    try:
        return config_from_json(raw).to_dict()
    except RolloutConfigurationError:
        return {}


def _diff(raw: str) -> dict[str, Any] | None:
    if not raw or raw == "{}":
        return None
    try:
        payload = json.loads(raw)
        return payload if isinstance(payload, dict) else None
    except ValueError:
        return None


def _state(record: Rollout) -> str:
    return record.workflow_state or ""


def _application_status(record: Rollout) -> str:
    state = _state(record)
    if state in {
        RolloutWorkflowState.APPLIED.value,
        RolloutWorkflowState.ROLLING_BACK.value,
        RolloutWorkflowState.ROLLED_BACK.value,
    }:
        return "applied"
    if state == RolloutWorkflowState.APPLYING.value:
        return "in_progress"
    if state == RolloutWorkflowState.UNCERTAIN.value:
        return "uncertain"
    if state == RolloutWorkflowState.FAILED.value:
        return "failed"
    return "not_applied"


def _rollback_status(record: Rollout) -> str:
    state = _state(record)
    if state == RolloutWorkflowState.ROLLED_BACK.value:
        return "rolled_back"
    if state == RolloutWorkflowState.ROLLING_BACK.value:
        return "in_progress"
    return "not_rolled_back"


def proposal_read(record: Rollout) -> RolloutProposalRead:
    """Build the wire contract from persisted evidence (never from a local guess)."""

    original = _config(record.flag_state_before_json)
    applied = _config(record.flag_state_after_json) if record.flag_state_after_json else None
    return RolloutProposalRead(
        id=record.id,
        experiment_id=record.experiment_id,
        flag_name=record.flag_name,
        workflow=record.workflow,
        workflow_state=_state(record),
        current_configuration=applied or original,
        original_configuration=original,
        proposed_configuration=_config(record.proposed_config_json),
        applied_configuration=applied,
        configuration_diff=_diff(record.config_diff_json),
        creator=record.creator,
        approval_status=record.approval_status,
        approved_by=record.approved_by,
        approved_at=record.approved_at,
        application_status=_application_status(record),
        applied_by=record.applied_by,
        applied_at=record.applied_at,
        rollback_status=_rollback_status(record),
        rolled_back_by=record.rolled_back_by,
        rolled_back_at=record.rolled_back_at,
        current_strategy=record.current_strategy,
        proposed_strategy=record.proposed_strategy,
        current_percentage=record.current_percentage,
        target_percentage=record.target_percentage,
        provider_status=record.provider_status,
        provider_detail=record.provider_detail,
        rationale=record.rationale,
        status=record.status.value,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=RolloutProposalRead)
def create_proposal(
    payload: RolloutProposalCreate, db: DbSession, service: RolloutWorkflowServiceDep
) -> RolloutProposalRead:
    return proposal_read(
        service.propose(
            db,
            experiment_id=payload.experiment_id,
            proposed_strategy=payload.proposed_strategy,
            target_percentage=payload.target_percentage,
            actor=payload.actor,
            flag_name=payload.flag_name,
            rationale=payload.rationale,
            evidence=payload.evidence,
        )
    )


@router.get("", response_model=list[RolloutProposalRead])
def list_proposals(
    db: DbSession,
    service: RolloutWorkflowServiceDep,
    experiment_id: str | None = Query(default=None),
) -> list[RolloutProposalRead]:
    return [
        proposal_read(item)
        for item in service.list(db, experiment_id=experiment_id)
    ]


@router.get("/{proposal_id}", response_model=RolloutProposalRead)
def get_proposal(
    proposal_id: str, db: DbSession, service: RolloutWorkflowServiceDep
) -> RolloutProposalRead:
    return proposal_read(service.get(db, proposal_id))


@router.get("/{proposal_id}/history", response_model=list[RolloutEventRead])
def proposal_history(
    proposal_id: str, db: DbSession, service: RolloutWorkflowServiceDep
) -> list[RolloutEventRead]:
    return [
        RolloutEventRead.model_validate(item)
        for item in service.history(db, proposal_id)
    ]


@router.post("/{proposal_id}/approve", response_model=RolloutProposalRead)
def approve_proposal(
    proposal_id: str,
    payload: RolloutProposalAction,
    db: DbSession,
    service: RolloutWorkflowServiceDep,
) -> RolloutProposalRead:
    return proposal_read(
        service.approve(
            db, proposal_id, actor=payload.actor, confirm=payload.confirm,
            reason=payload.reason,
        )
    )


@router.post("/{proposal_id}/apply", response_model=RolloutProposalRead)
def apply_proposal(
    proposal_id: str,
    payload: RolloutProposalAction,
    db: DbSession,
    service: RolloutWorkflowServiceDep,
) -> RolloutProposalRead:
    return proposal_read(
        service.apply(
            db, proposal_id, actor=payload.actor, confirm=payload.confirm,
            reason=payload.reason,
            expected_target_percentage=payload.expected_target_percentage,
        )
    )


@router.post("/{proposal_id}/rollback", response_model=RolloutProposalRead)
def rollback_proposal(
    proposal_id: str,
    payload: RolloutProposalAction,
    db: DbSession,
    service: RolloutWorkflowServiceDep,
) -> RolloutProposalRead:
    return proposal_read(
        service.rollback(
            db, proposal_id, actor=payload.actor, confirm=payload.confirm,
            reason=payload.reason,
        )
    )
