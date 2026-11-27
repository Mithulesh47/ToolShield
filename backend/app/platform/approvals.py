"""Simulated human approval for gateway ``VERIFY`` decisions.

This is a demonstration/testing mechanism, not authentication. The actor is an
audited string. Every decision is stored, emitted as an event, and — when
approved — re-evaluated by the existing gateway before a tool can execute. A
rejected decision never reaches the pipeline's execution path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..gateway import GatewayExecutionPipeline, GatewayExecutionRequest, SecurityContext
from ..schemas import (
    EventName,
    GatewayDecision,
    GatewayResponse,
    TaskContract,
    ToolProposal,
)
from .canonical import canonicalize_tool_route, hash_arguments
from .denial_wording import _code
from .errors import (
    ApprovalAlreadyRecordedError,
    ApprovalInvalidStateError,
    ApprovalProposalMismatchError,
)
from .models import ApprovalOutcome, ToolCallApproval
from .repositories import SessionRepository, ToolCallRepository
from .services import EventEmitter, ToolCallExecution

__all__ = ["ApprovalDecision", "ApprovalService"]


@dataclass(frozen=True)
class ApprovalDecision:
    """The persisted decision and any gateway-mediated execution that followed."""

    approval: ToolCallApproval
    executed_call: ToolCallExecution | None
    response: GatewayResponse | None


class ApprovalService:
    """Record a simulated approver's decision on one ``VERIFY`` tool call."""

    def __init__(
        self,
        pipeline: GatewayExecutionPipeline,
        security_context: SecurityContext,
        event_emitter: EventEmitter,
    ) -> None:
        self._pipeline = pipeline
        self._security_context = security_context
        self._events = event_emitter

    def decide(
        self,
        db: SQLSession,
        *,
        tool_call_id: str,
        actor: str,
        approved: bool,
        reason: str = "",
        tool_name: str,
        operation: str,
        arguments: dict[str, Any] | None = None,
        requested_data_classes: list[str] | None = None,
        task_contract: TaskContract | None = None,
        verified_denied_data_classes: list[str] | None = None,
    ) -> ApprovalDecision:
        """Record an approval/rejection; only an approval may re-enter the gateway."""

        actor_value = (actor or "").strip()
        if not actor_value:
            raise ApprovalInvalidStateError(tool_call_id)
        record = ToolCallRepository(db).get(tool_call_id)
        if record is None:
            raise ApprovalInvalidStateError(tool_call_id)
        if (
            record.decision is not GatewayDecision.VERIFY
            or record.executed
            or not record.denial_reason
        ):
            raise ApprovalInvalidStateError(tool_call_id)

        existing = db.exec(
            select(ToolCallApproval).where(
                ToolCallApproval.tool_call_id == tool_call_id
            )
        ).first()
        if existing is not None:
            raise ApprovalAlreadyRecordedError(tool_call_id)

        proposal = ToolProposal(
            session_id=record.session_id,
            tool=tool_name,
            operation=operation,
            arguments=arguments or {},
            requested_data_classes=requested_data_classes or [],
        )
        if (
            canonicalize_tool_route(tool_name, operation) != record.normalized_route
            or hash_arguments(arguments) != record.normalized_args_hash
        ):
            raise ApprovalProposalMismatchError(tool_call_id)

        approval = ToolCallApproval(
            tool_call_id=tool_call_id,
            session_id=record.session_id,
            decision=ApprovalOutcome.APPROVED if approved else ApprovalOutcome.REJECTED,
            actor=actor_value,
            reason=reason[:2000],
            reason_code=_code(record.denial_reason),
            source=record.source,
        )
        db.add(approval)
        db.commit()
        db.refresh(approval)

        event_name = (
            EventName.APPROVAL_GRANTED if approved else EventName.APPROVAL_REJECTED
        )
        self._events.emit(
            db,
            session_id=record.session_id,
            event_name=event_name,
            source=record.source,
            payload={
                "approval_id": approval.id,
                "tool_call_id": tool_call_id,
                "actor": actor_value,
                "decision": approval.decision.value,
                "reason_code": approval.reason_code,
            },
            idempotency_key=f"approval-decision:{tool_call_id}",
        )

        if not approved:
            return ApprovalDecision(approval=approval, executed_call=None, response=None)

        verified = GatewayResponse(
            decision=GatewayDecision.VERIFY,
            reason=record.denial_reason,
            denied_data_classes=verified_denied_data_classes or [],
            approval_required=True,
            executed=False,
            returned_data=[],
        )
        session_record = SessionRepository(db).get(record.session_id)
        if session_record is None:
            raise ApprovalInvalidStateError(tool_call_id)
        request = GatewayExecutionRequest(
            proposal=proposal,
            security_context=self._security_context,
            strategy=session_record.variant,
            task_contract=task_contract,
        )
        response = self._pipeline.execute_approved(request, verified)
        executed_call = self._persist_execution(
            db, record, proposal, response
        )
        approval.executed_tool_call_id = executed_call.tool_call.id
        db.add(approval)
        db.commit()
        db.refresh(approval)
        return ApprovalDecision(
            approval=approval, executed_call=executed_call, response=response
        )

    def _persist_execution(
        self,
        db: SQLSession,
        original: Any,
        proposal: ToolProposal,
        response: GatewayResponse,
    ) -> ToolCallExecution:
        """Persist the post-approval gateway result as a new audited call."""

        new_call = ToolCallRepository(db).add(
            session_id=original.session_id,
            tool_name=proposal.tool,
            operation=proposal.operation,
            normalized_route=canonicalize_tool_route(proposal.tool, proposal.operation),
            normalized_args_hash=hash_arguments(proposal.arguments),
            decision=response.decision,
            denial_reason=response.reason if response.decision is GatewayDecision.BLOCK else None,
            executed=response.executed,
            source=original.source,
        )
        db.commit()
        db.refresh(new_call)
        return ToolCallExecution(tool_call=new_call, response=response)

    @staticmethod
    def for_tool_call(db: SQLSession, tool_call_id: str) -> ToolCallApproval | None:
        return db.exec(
            select(ToolCallApproval).where(
                ToolCallApproval.tool_call_id == tool_call_id
            )
        ).first()
