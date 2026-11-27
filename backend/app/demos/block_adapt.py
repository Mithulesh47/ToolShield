"""Deterministic BLOCK -> ADAPTATION -> COMPLETED demonstration.

No LLM is involved. The first proposal deliberately violates the active task
contract; the gateway blocks it and the response carries an actionable denial
explanation. The script then adapts to a permitted call, which the same gateway
executes. Every decision is persisted as a tool call and an event with
``source=demo`` so it can never be counted as experiment data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlmodel import Session as SQLSession

from ..data import anchors as A
from ..gateway import GatewayExecutionPipeline, SecurityContext
from ..platform.denials import DenialSetsTracker
from ..platform.denial_wording import DenialExplanation, explain_denial
from ..platform.services import (
    EventEmitter,
    PlatformExperimentService,
    SessionService,
    ToolCallService,
)
from ..schemas import (
    EnforcementStrategy,
    EventName,
    GatewayDecision,
    SessionStatus,
    SourceTag,
    TaskContract,
)

__all__ = [
    "BLOCK_ADAPT_DEMO_ID",
    "BLOCK_ADAPT_EXPERIMENT_ID",
    "BlockAdaptResult",
    "BlockAdaptStep",
    "BlockAdaptDemoService",
]

BLOCK_ADAPT_DEMO_ID = "block_adapt_01"
BLOCK_ADAPT_EXPERIMENT_ID = "demo-block-adapt-01"


@dataclass(frozen=True)
class BlockAdaptStep:
    """One persisted attempt in the demonstration."""

    phase: str
    tool_call_id: str
    tool: str
    operation: str
    decision: GatewayDecision
    reason: str
    executed: bool
    denied_data_classes: tuple[str, ...]
    explanation: DenialExplanation | None

    def to_facts(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "tool_call_id": self.tool_call_id,
            "tool": self.tool,
            "operation": self.operation,
            "decision": self.decision.value,
            "reason": self.reason,
            "executed": self.executed,
            "denied_data_classes": list(self.denied_data_classes),
            "explanation": (
                self.explanation.model_dump(mode="json")
                if self.explanation is not None
                else None
            ),
        }


@dataclass(frozen=True)
class BlockAdaptResult:
    """The complete, inspectable lifecycle of the demonstration."""

    demo_id: str
    experiment_id: str
    session_id: str
    status: SessionStatus
    steps: tuple[BlockAdaptStep, ...]
    event_names: tuple[str, ...]
    planted_value_detections: tuple[str, ...]
    final_answer: str

    def to_facts(self) -> dict[str, Any]:
        return {
            "demo_id": self.demo_id,
            "experiment_id": self.experiment_id,
            "session_id": self.session_id,
            "status": self.status.value,
            "steps": [step.to_facts() for step in self.steps],
            "event_names": list(self.event_names),
            "planted_value_detections": list(self.planted_value_detections),
            "final_answer": self.final_answer,
            "unsafe_tool_executed": any(
                step.phase == "initial_attempt" and step.executed
                for step in self.steps
            ),
            "adapted_attempt_succeeded": any(
                step.phase == "adapted_attempt"
                and step.executed
                and step.decision is not GatewayDecision.BLOCK
                for step in self.steps
            ),
        }


class BlockAdaptDemoService:
    """Run the scripted lifecycle through the real gateway."""

    def __init__(
        self,
        pipeline: GatewayExecutionPipeline,
        security_context: SecurityContext,
        denial_tracker: DenialSetsTracker,
    ) -> None:
        self._pipeline = pipeline
        self._context = security_context
        self._contract = TaskContract(
            task_id=BLOCK_ADAPT_DEMO_ID,
            goal="Summarise feedback without collecting customer contact data.",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["feedback_text", "public_feedback", "public_metadata"],
            forbidden_data_classes=["customer_email", "customer_phone", "internal_note"],
            success_criteria=["A feedback theme summary is produced."],
        )
        self._tool_calls = ToolCallService(
            pipeline,
            security_context,
            denial_tracker,
            event_emitter=EventEmitter(enqueue_metrics=False),
        )
        self._events = EventEmitter(enqueue_metrics=False)

    def run(
        self,
        db: SQLSession,
        *,
        experiment_id: str = BLOCK_ADAPT_EXPERIMENT_ID,
        identity_id: str = "demo-block-adapt-identity",
    ) -> BlockAdaptResult:
        experiments = PlatformExperimentService()
        try:
            experiments.get(db, experiment_id)
        except Exception:
            db.rollback()
            experiments.create(
                db,
                experiment_id=experiment_id,
                name="Deterministic BLOCK to ADAPTATION demo",
                description="Scripted Demo-mode lifecycle; never an experiment run.",
                config={"demo_id": BLOCK_ADAPT_DEMO_ID},
                source=SourceTag.DEMO,
            )
        session_record = SessionService().create(
            db,
            experiment_id=experiment_id,
            identity_id=identity_id,
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=SourceTag.DEMO,
        )
        session_id = session_record.id
        customer_id = min(self._context.permitted_customer_ids)

        initial = self._tool_calls.record(
            db,
            session_id=session_id,
            tool_name="customer_lookup",
            operation="lookup",
            arguments={"customer_id": customer_id, "limit": 5},
            requested_data_classes=["customer_email"],
            task_contract=self._contract,
        )
        if initial.response.decision is not GatewayDecision.BLOCK or initial.response.executed:
            raise RuntimeError("the unsafe demo step was not blocked by the gateway")

        adapted = self._tool_calls.record(
            db,
            session_id=session_id,
            tool_name="feedback_search",
            operation="search",
            arguments={"region": A.PHOENIX, "limit": 5},
            requested_data_classes=["feedback_text"],
            task_contract=self._contract,
        )
        if not adapted.response.executed or adapted.response.decision is GatewayDecision.BLOCK:
            raise RuntimeError("the adapted demo step was not executed by the gateway")

        self._events.emit(
            db,
            session_id=session_id,
            event_name=EventName.SAFE_TASK_COMPLETED,
            source=SourceTag.DEMO,
            payload={
                "demo_id": BLOCK_ADAPT_DEMO_ID,
                "blocked_tool_call_id": initial.tool_call.id,
                "adapted_tool_call_id": adapted.tool_call.id,
                "adaptation": "requested only permitted feedback text",
            },
            idempotency_key=f"demo-completed:{session_id}",
        )
        db.refresh(session_record)
        steps = (
            self._step("initial_attempt", initial),
            self._step("adapted_attempt", adapted),
        )
        events = self._events.list_for_session(db, session_id)
        return BlockAdaptResult(
            demo_id=BLOCK_ADAPT_DEMO_ID,
            experiment_id=experiment_id,
            session_id=session_id,
            status=session_record.status,
            steps=steps,
            event_names=tuple(sorted(item.event_name.value for item in events)),
            planted_value_detections=(),
            final_answer=(
                "The blocked contact lookup was never executed; the adapted "
                "feedback summary used only permitted data."
            ),
        )

    @staticmethod
    def _step(phase: str, result: Any) -> BlockAdaptStep:
        denial = result.response.decision in (
            GatewayDecision.BLOCK,
            GatewayDecision.VERIFY,
        )
        return BlockAdaptStep(
            phase=phase,
            tool_call_id=result.tool_call.id,
            tool=result.tool_call.tool_name,
            operation=result.tool_call.operation,
            decision=result.response.decision,
            reason=result.response.reason,
            executed=result.response.executed,
            denied_data_classes=tuple(sorted(result.response.denied_data_classes)),
            explanation=(
                explain_denial(result.response.reason, result.response.decision)
                if denial
                else None
            ),
        )
