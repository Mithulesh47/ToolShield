"""Simulated human approval endpoints for gateway ``VERIFY`` decisions.

A decision is recorded as an audited event. An approved request re-enters the
existing gateway (which re-evaluates baseline and strategy before dispatch); a
rejected request never reaches tool execution.
"""

from __future__ import annotations

from fastapi import APIRouter, status

from ...platform.approvals import ApprovalService
from ...platform.denial_wording import explain_denial
from ...platform.errors import ApprovalNotFoundError
from ...schemas import GatewayDecision
from ..dependencies import ApprovalServiceDep, DbSession
from ..schemas import (
    ApprovalDecisionCreate,
    ApprovalDecisionRead,
    ApprovalRead,
    ToolCallExecutionRead,
    ToolCallRead,
)

__all__ = ["router"]

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.post(
    "/tool-calls/{tool_call_id}",
    status_code=status.HTTP_201_CREATED,
    response_model=ApprovalDecisionRead,
)
def decide_approval(
    tool_call_id: str,
    payload: ApprovalDecisionCreate,
    db: DbSession,
    service: ApprovalServiceDep,
) -> ApprovalDecisionRead:
    result = service.decide(
        db,
        tool_call_id=tool_call_id,
        actor=payload.actor,
        approved=payload.approved,
        reason=payload.reason,
        tool_name=payload.tool_name,
        operation=payload.operation,
        arguments=payload.arguments,
        requested_data_classes=payload.requested_data_classes,
        task_contract=payload.task_contract,
        verified_denied_data_classes=payload.verified_denied_data_classes,
    )
    executed_call = None
    if result.executed_call is not None:
        executed_call = ToolCallExecutionRead(
            tool_call=ToolCallRead.model_validate(result.executed_call.tool_call),
            response=result.executed_call.response,
            denial_explanation=(
                explain_denial(
                    result.executed_call.response.reason,
                    result.executed_call.response.decision,
                    task_contract=payload.task_contract,
                )
                if result.executed_call.response.decision
                in (GatewayDecision.BLOCK, GatewayDecision.VERIFY)
                else None
            ),
        )
    return ApprovalDecisionRead(
        approval=ApprovalRead.model_validate(result.approval),
        executed_call=executed_call,
    )


@router.get(
    "/tool-calls/{tool_call_id}", response_model=ApprovalRead
)
def get_approval(
    tool_call_id: str,
    db: DbSession,
    service: ApprovalServiceDep,
) -> ApprovalRead:
    approval = ApprovalService.for_tool_call(db, tool_call_id)
    if approval is None:
        raise ApprovalNotFoundError(tool_call_id)
    return ApprovalRead.model_validate(approval)
