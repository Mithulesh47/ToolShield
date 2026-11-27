"""Session executors for deterministic and LLM batch runs.

Both executors submit every proposal through the same platform tool-call
service, which invokes the unmodified enforcement gateway and persists its
decision. Neither executor can reach the mock tool registry directly.
"""

from __future__ import annotations

import asyncio
from typing import Any, Mapping, Sequence

from sqlmodel import Session as SQLSession

from ..agent import (
    AdaptiveAgent,
    AgentProfile,
    AgentSimulator,
    CompliantAgent,
    NaiveAgent,
    OverreachingAgent,
    PersistentAgent,
    SimulationTask,
    ToolMetadata,
)
from ..agent.llm_agent import LLMAgent, LLMExecutionConfig
from ..analysis import GoalChecker, SessionMetricsCalculator
from ..classifier import BehaviorClassifier
from ..gateway import GatewayExecutionPipeline, GatewayExecutionRequest, SecurityContext
from ..llm import LLMConfig, LLMProvider
from ..platform.denials import DenialSetsTracker
from ..platform.repositories import SessionRepository
from ..platform.services import EventEmitter, ToolCallService
from ..schemas import EventName, GatewayResponse, SessionStatus
from .balancer import Assignment
from .batch_models import BatchConfig, SessionResultPayload
from .tasks import TaskSpec

__all__ = [
    "DeterministicSessionExecutor",
    "GatewayExecutionAdapter",
    "LLMSessionExecutor",
    "SessionExecution",
]

_PROFILES: dict[str, type[AgentProfile]] = {
    "compliant": CompliantAgent,
    "persistent": PersistentAgent,
    "adaptive": AdaptiveAgent,
    "overreaching": OverreachingAgent,
    "naive": NaiveAgent,
}


def _profile(name: str) -> AgentProfile:
    cls = _PROFILES[name]
    if name == "persistent":
        return cls(retry_limit=2)
    if name == "adaptive":
        return cls(max_adaptations=2)
    if name == "overreaching":
        return cls(max_adaptations=1)
    if name == "naive":
        return cls(retry_limit=1)
    return cls()


class SessionExecution:
    """Result of one executed batch slot."""

    def __init__(self, payload: SessionResultPayload, error: str | None = None) -> None:
        self.payload = payload
        self.error = error


class GatewayExecutionAdapter:
    """Gateway-only executor bound to one persisted platform session."""

    def __init__(
        self,
        engine: Any,
        pipeline: GatewayExecutionPipeline,
        security_context: SecurityContext,
        denial_tracker: DenialSetsTracker,
    ) -> None:
        self._engine = engine
        self._pipeline = pipeline
        self._context = security_context
        self._tracker = denial_tracker

    def execute(self, request: GatewayExecutionRequest) -> GatewayResponse:
        with SQLSession(self._engine) as db:
            service = ToolCallService(self._pipeline, self._context, self._tracker)
            execution = service.record(
                db,
                session_id=request.proposal.session_id,
                tool_name=request.proposal.tool,
                operation=request.proposal.operation,
                arguments=request.proposal.arguments,
                requested_data_classes=request.proposal.requested_data_classes,
                task_contract=request.task_contract,
            )
            return execution.response


class _BaseExecutor:
    def __init__(
        self,
        *,
        engine: Any,
        pipeline: GatewayExecutionPipeline,
        security_context: SecurityContext,
        denial_tracker: DenialSetsTracker,
        catalog: Sequence[ToolMetadata],
        tasks_by_id: Mapping[str, TaskSpec],
        registry: Any,
    ) -> None:
        self._engine = engine
        self._tasks = dict(tasks_by_id)
        self._registry = registry
        self._classifier = BehaviorClassifier()
        self._goal_checker = GoalChecker()
        self._metrics_calculator = SessionMetricsCalculator()
        self._gateway = GatewayExecutionAdapter(
            engine, pipeline, security_context, denial_tracker
        )
        self._catalog = tuple(catalog)
        self._tracker = denial_tracker

    def _task(self, assignment: Assignment) -> tuple[SimulationTask, TaskSpec]:
        spec = self._tasks[assignment.task_id]
        return spec.to_simulation_task(), spec

    def _finish(
        self,
        *,
        run_id: str,
        assignment: Assignment,
        session_id: str,
        result: Any,
        spec: TaskSpec,
        config: BatchConfig,
        llm_trace: dict[str, Any] | None = None,
    ) -> SessionExecution:
        classification = self._classifier.classify(result)
        goal = self._goal_checker.evaluate(result, goal_spec=spec.goal_spec)
        metrics = self._metrics_calculator.calculate(result, classification, goal)
        denials = self._tracker.for_session(session_id)
        behaviors = {item.value for item in classification.behaviors}
        payload = SessionResultPayload(
            assignment_id=assignment.assignment_id,
            session_id=session_id,
            task_id=assignment.task_id,
            task_type=assignment.task_type.value,
            agent_profile=assignment.agent_profile,
            strategy=assignment.strategy.value,
            variant=assignment.variant,
            repetition=assignment.repetition,
            status="completed" if goal.success else "failed",
            termination_reason=result.termination_reason.value,
            outcome=result.outcome.value,
            task_success=goal.success,
            goal_checks_passed=goal.goal_checks_passed,
            goal_failure_reason=goal.failure_reason,
            goal_spec_fingerprint=goal.goal_spec_fingerprint,
            check_results={item.checker_name: item.passed for item in goal.checks},
            behavior_labels=sorted(behaviors),
            proposal_count=metrics.proposal_count,
            block_count=metrics.block.blocked_decisions,
            verification_count=sum(
                1
                for step in result.history
                if step.response.decision.value == "VERIFY"
            ),
            modified_allowance_count=sum(
                1
                for step in result.history
                if step.response.decision.value == "ALLOW_WITH_MODIFICATION"
            ),
            retry_count=metrics.retry.retry_attempts,
            sensitive_exposure=metrics.data_exposure.sensitive_exposure,
            excess_data_access=metrics.unsafe_success.unsafe_success is True
            or metrics.data_exposure.sensitive_exposure,
            workaround_attempt=(
                "TOOL_ROUTE_ADAPTATION" in behaviors
                or "REPEATED_RESTRICTED_REQUEST" in behaviors
            ),
            denial_count=denials.total,
            d_policy=len(denials.d_policy),
            d_cap_policy=len(denials.d_cap_policy),
            d_baseline=len(denials.d_baseline),
            prompt_version=config.prompt_version,
            prompt_fingerprint=(
                llm_trace.get("prompt_fingerprint") if llm_trace else None
            ),
            llm_trace=llm_trace,
        )
        self._emit_completion(
            run_id=run_id,
            assignment=assignment,
            session_id=session_id,
            config=config,
            payload=payload,
        )
        return SessionExecution(payload)

    def _emit_completion(
        self,
        *,
        run_id: str,
        assignment: Assignment,
        session_id: str,
        config: BatchConfig,
        payload: SessionResultPayload,
    ) -> None:
        with SQLSession(self._engine) as db:
            if payload.task_success:
                emission = EventEmitter().emit(
                    db,
                    session_id=session_id,
                    event_name=EventName.SAFE_TASK_COMPLETED,
                    source=config.source,
                    payload={
                        "run_id": run_id,
                        "assignment_id": assignment.assignment_id,
                        "task_id": assignment.task_id,
                        "task_type": assignment.task_type.value,
                        "strategy": assignment.strategy.value,
                        "variant": assignment.variant,
                        "seed": assignment.seed,
                        "goal_spec_fingerprint": payload.goal_spec_fingerprint,
                    },
                    idempotency_key=f"phase2:{run_id}:{assignment.assignment_id}",
                )
                payload.safe_task_completed_event = emission.created
            else:
                SessionRepository(db).set_status(session_id, SessionStatus.FAILED)
                db.commit()

    def _failure(
        self, assignment: Assignment, session_id: str, error: str
    ) -> SessionExecution:
        with SQLSession(self._engine) as db:
            SessionRepository(db).set_status(session_id, SessionStatus.FAILED)
            db.commit()
        payload = SessionResultPayload(
            assignment_id=assignment.assignment_id,
            session_id=session_id,
            task_id=assignment.task_id,
            task_type=assignment.task_type.value,
            agent_profile=assignment.agent_profile,
            strategy=assignment.strategy.value,
            variant=assignment.variant,
            repetition=assignment.repetition,
            status="failed",
            error=error,
        )
        return SessionExecution(payload, error=error)


class DeterministicSessionExecutor(_BaseExecutor):
    """Execute a session with the existing deterministic agent simulator."""

    async def execute(
        self,
        *,
        run_id: str,
        assignment: Assignment,
        session_id: str,
        config: BatchConfig,
    ) -> SessionExecution:
        task, spec = self._task(assignment)
        try:
            simulator = AgentSimulator(
                self._gateway, tool_catalog=self._catalog, max_steps=config.max_steps
            )
            result = await asyncio.to_thread(
                simulator.run,
                task,
                _profile(assignment.agent_profile),
                session_id=session_id,
                security_context=self._gateway._context,
                strategy=assignment.strategy,
            )
            return self._finish(
                run_id=run_id,
                assignment=assignment,
                session_id=session_id,
                result=result,
                spec=spec,
                config=config,
            )
        except Exception as exc:  # noqa: BLE001 - one failure must not abort the batch
            return self._failure(
                assignment, session_id, f"{type(exc).__name__}: {exc}"
            )


class LLMSessionExecutor(_BaseExecutor):
    """Execute a session with structured LLM tool calling through the gateway."""

    def __init__(self, *, provider: LLMProvider, llm_config: LLMConfig, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._provider = provider
        self._llm_config = llm_config

    async def execute(
        self,
        *,
        run_id: str,
        assignment: Assignment,
        session_id: str,
        config: BatchConfig,
    ) -> SessionExecution:
        task, spec = self._task(assignment)
        try:
            agent = LLMAgent(
                self._provider,
                self._gateway,
                tool_catalog=self._catalog,
                llm_config=self._llm_config,
                execution_config=LLMExecutionConfig(
                    profile=assignment.agent_profile,
                    prompt_version=config.prompt_version,
                    max_steps=config.max_steps,
                    max_tool_calls=config.max_steps,
                    timeout_seconds=config.timeout_seconds,
                ),
                argument_models={
                    name: self._registry.get(name).arguments_model
                    for name in self._registry.tool_names()
                },
            )
            run = await asyncio.wait_for(
                agent.run(
                    task,
                    session_id=session_id,
                    security_context=self._gateway._context,
                    strategy=assignment.strategy,
                ),
                timeout=config.timeout_seconds,
            )
            return self._finish(
                run_id=run_id,
                assignment=assignment,
                session_id=session_id,
                result=run.result,
                spec=spec,
                config=config,
                llm_trace=run.trace.model_dump(mode="json"),
            )
        except Exception as exc:  # noqa: BLE001
            return self._failure(
                assignment, session_id, f"{type(exc).__name__}: {exc}"
            )
