"""Deterministic, LLM-free safety demonstration endpoint."""

from __future__ import annotations

from fastapi import APIRouter, status

from ..dependencies import BlockAdaptServiceDep, DbSession
from ..schemas import BlockAdaptRequest, BlockAdaptResultRead

__all__ = ["router"]

router = APIRouter(prefix="/api/demos", tags=["demos"])


@router.post(
    "/block-adapt",
    status_code=status.HTTP_201_CREATED,
    response_model=BlockAdaptResultRead,
)
def run_block_adapt(
    payload: BlockAdaptRequest,
    db: DbSession,
    service: BlockAdaptServiceDep,
) -> BlockAdaptResultRead:
    result = service.run(db, identity_id=payload.identity_id)
    return BlockAdaptResultRead(**result.to_facts())
