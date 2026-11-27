"""Predefined TaskSpec catalogue and LLM-assisted contract drafting.

The provider only proposes JSON. ``ContractDraftAgent`` validates it against
the five hardcoded contracts on the backend; acceptance here never authorises
tool execution.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from ...agent.contract_draft import ContractDraftError, validate_draft_payload
from ...schemas.task_specs import PREDEFINED_TASK_SPECS, predefined_spec_for
from ..dependencies import ContractDraftAgentDep
from ..schemas import (
    ContractDraftRead,
    ContractDraftRequest,
    ContractDraftValidateRequest,
    PredefinedTaskSpecRead,
)

__all__ = ["router"]

router = APIRouter(prefix="/api/task-contracts", tags=["task-contracts"])


@router.get("/predefined", response_model=list[PredefinedTaskSpecRead])
def list_predefined_contracts() -> list[PredefinedTaskSpecRead]:
    return [PredefinedTaskSpecRead(**spec.to_facts()) for spec in PREDEFINED_TASK_SPECS]


@router.post("/draft", response_model=ContractDraftRead)
def draft_contract(
    payload: ContractDraftRequest,
    agent: ContractDraftAgentDep,
) -> ContractDraftRead:
    try:
        result = agent.draft(
            payload.task_description,
            task_type=payload.task_type,
            spec_id=payload.spec_id,
        )
    except ContractDraftError as exc:
        code = (
            "llm_provider_unavailable"
            if exc.kind == "provider_unavailable"
            else "task_contract_draft_invalid"
        )
        http_status = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if exc.kind == "provider_unavailable"
            else status.HTTP_422_UNPROCESSABLE_ENTITY
        )
        raise HTTPException(status_code=http_status, detail={"code": code, "detail": str(exc)}) from None
    return ContractDraftRead(**result.model_dump(mode="json"))


@router.post("/validate", response_model=dict)
def validate_contract(
    payload: ContractDraftValidateRequest,
) -> dict:
    """Backend-only validation of a proposed payload, with no provider call."""

    try:
        spec = (
            predefined_spec_for(payload.spec_id)
            if payload.spec_id is not None
            else next(
                item
                for item in PREDEFINED_TASK_SPECS
                if item.task_type == payload.task_type
            )
        )
    except (KeyError, StopIteration):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "unknown_task_spec", "detail": "unknown task spec"},
        ) from None
    try:
        contract, notes = validate_draft_payload(payload.payload, spec=spec)
    except ContractDraftError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "task_contract_draft_invalid", "detail": str(exc)},
        ) from None
    return {
        "accepted": True,
        "spec_id": spec.spec_id,
        "contract": contract.model_dump(mode="json"),
        "validation_notes": list(notes),
        "execution_authorized": False,
    }
