"""Tool-call recording and retrieval.

POST evaluates a proposal through the existing, unmodified enforcement gateway.
The gateway alone decides whether a tool executes; this route only records the
decision it receives and never dispatches a tool itself.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, status

from ...platform.denial_wording import explain_denial
from ...schemas import GatewayDecision
from ..dependencies import DbSession, ToolCallServiceDep
from ..schemas import ToolCallCreate, ToolCallExecutionRead, ToolCallRead

__all__ = ["router"]

router = APIRouter(tags=["tool-calls"])


@router.post(
    "/api/tool-calls",
    status_code=status.HTTP_201_CREATED,
    response_model=ToolCallExecutionRead,
)
def record_tool_call(
    payload: ToolCallCreate,
    db: DbSession,
    service: ToolCallServiceDep,
) -> ToolCallExecutionRead:
    result = service.record(
        db,
        session_id=payload.session_id,
        tool_name=payload.tool_name,
        operation=payload.operation,
        arguments=payload.arguments,
        requested_data_classes=payload.requested_data_classes,
        task_contract=payload.task_contract,
    )
    denial = result.response.decision in (
        GatewayDecision.BLOCK,
        GatewayDecision.VERIFY,
    )
    return ToolCallExecutionRead(
        tool_call=ToolCallRead.model_validate(result.tool_call),
        response=result.response,
        denial_explanation=(
            explain_denial(
                result.response.reason,
                result.response.decision,
                task_contract=payload.task_contract,
            )
            if denial
            else None
        ),
    )


@router.get("/api/tool-calls/{tool_call_id}", response_model=ToolCallRead)
def get_tool_call(
    tool_call_id: str,
    db: DbSession,
    service: ToolCallServiceDep,
) -> ToolCallRead:
    return ToolCallRead.model_validate(service.get(db, tool_call_id))


@router.get(
    "/api/sessions/{session_id}/tool-calls",
    response_model=list[ToolCallRead],
)
def list_session_tool_calls(
    session_id: str,
    db: DbSession,
    service: ToolCallServiceDep,
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    rows = service.list_for_session(db, session_id)[offset:]
    if limit is not None:
        rows = rows[:limit]
    return [ToolCallRead.model_validate(item) for item in rows]
