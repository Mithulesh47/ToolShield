"""Asynchronous, resumable pilot/final batch experiment runner."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, Protocol, Sequence, runtime_checkable

from sqlmodel import Session as SQLSession

from ..data import DatasetConfig, build_dataset, build_scenarios
from ..platform.denials import DenialSetsTracker
from ..platform.errors import DuplicateExperimentError
from ..platform.models import (
    ExperimentRun,
    ExperimentRunStatus,
    RunSession,
    RunSessionStatus,
)
from ..platform.repositories import SessionRepository
from ..platform.run_repository import BatchRunRepository
from ..platform.services import PlatformExperimentService, SessionService
from .balancer import TaskBalancer
from .batch_models import (
    BatchConfig,
    BatchMode,
    BatchRunRead,
    BatchSessionRead,
    ExecutionMode,
    SessionResultPayload,
)
from .executors import SessionExecution
from .intervention import (
    eligible_decision_count as session_eligible_decisions,
)
from .intervention import has_intervention
from .segment_aggregation import aggregate_segments
from .tasks import TaskSpec, build_task_specs

__all__ = ["AsyncBatchRunner", "BatchRunnerError", "SessionExecutor"]


class BatchRunnerError(RuntimeError):
    """Invalid run lifecycle transition or configuration."""


@runtime_checkable
class SessionExecutor(Protocol):
    async def execute(
        self,
        *,
        run_id: str,
        assignment: Any,
        session_id: str,
        config: BatchConfig,
    ) -> SessionExecution: ...


class _RateLimiter:
    """Cooperative, conservative token pacing shared by all workers."""

    def __init__(self, requests_per_minute: int) -> None:
        self._interval = 60.0 / requests_per_minute
        self._lock = asyncio.Lock()
        self._next = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            delay = max(0.0, self._next - now)
            self._next = max(now, self._next) + self._interval
        if delay:
            await asyncio.sleep(delay)


def _timestamp(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


class AsyncBatchRunner:
    """Create, execute, resume and report on asynchronous batch runs."""

    def __init__(
        self,
        *,
        engine: Any,
        tracker: DenialSetsTracker,
        executor: SessionExecutor | None = None,
        executor_factory: Callable[[BatchConfig], SessionExecutor] | None = None,
        tasks: Sequence[TaskSpec] | None = None,
    ) -> None:
        if executor is None and executor_factory is None:
            raise ValueError("an executor or executor_factory is required")
        self._engine = engine
        self._executor = executor
        self._executor_factory = executor_factory
        self._tracker = tracker
        self._tasks = tuple(
            tasks
            if tasks is not None
            else build_task_specs(build_scenarios(build_dataset(DatasetConfig())))
        )
        self._limiter: _RateLimiter | None = None
        self._background: set[asyncio.Task[Any]] = set()

    def _repo(self, db: SQLSession | None = None) -> BatchRunRepository:
        return BatchRunRepository(db or SQLSession(self._engine))

    @staticmethod
    def _read(run: ExperimentRun) -> BatchRunRead:
        return BatchRunRead(
            run_id=run.id,
            experiment_id=run.experiment_id,
            run_type=run.run_type,
            execution_mode=run.execution_mode,
            status=run.status.value,
            seed=run.seed,
            config_fingerprint=json.loads(run.config_json).get("config_fingerprint", ""),
            assignment_fingerprint=run.assignment_fingerprint,
            total_count=run.total_count,
            completed_count=run.completed_count,
            failed_count=run.failed_count,
            pending_count=run.pending_count,
            created_at=_timestamp(run.created_at) or "",
            started_at=_timestamp(run.started_at),
            completed_at=_timestamp(run.completed_at),
            error=run.error,
        )

    def create(self, config: BatchConfig) -> BatchRunRead:
        """Persist a run and its complete, deterministic assignment plan."""

        with SQLSession(self._engine) as db:
            service = PlatformExperimentService()
            try:
                service.create(
                    db,
                    experiment_id=config.experiment_id,
                    name=config.name or config.experiment_id,
                    description=config.description,
                    source=config.source,
                )
            except DuplicateExperimentError:
                pass
            balancer = TaskBalancer(config.balancer_config())
            assignments = balancer.assign(self._tasks)
            payload = config.model_dump(mode="json")
            payload["config_fingerprint"] = config.fingerprint()
            payload["balancer_config"] = balancer.config.model_dump(mode="json")
            repo = self._repo(db)
            run = repo.add_run(
                experiment_id=config.experiment_id,
                run_type=config.mode.value,
                execution_mode=config.execution_mode.value,
                seed=config.seed,
                config_json=json.dumps(payload, sort_keys=True, separators=(",", ":")),
                assignment_fingerprint=balancer.fingerprint,
                total_count=len(assignments),
                source=config.source,
            )
            repo.add_sessions(
                [
                    RunSession(
                        run_id=run.id,
                        assignment_id=item.assignment_id,
                        task_id=item.task_id,
                        task_type=item.task_type.value,
                        agent_profile=item.agent_profile,
                        strategy=item.strategy.value,
                        variant=item.variant,
                        repetition=item.repetition,
                        index=item.index,
                        source=config.source,
                    )
                    for item in assignments
                ]
            )
            return self._read(repo.get_run(run.id) or run)

    def _config(self, run: ExperimentRun) -> BatchConfig:
        payload = json.loads(run.config_json)
        fields = set(BatchConfig.model_fields)
        return BatchConfig.model_validate(
            {name: value for name, value in payload.items() if name in fields}
        )

    def _assignments(self, run: ExperimentRun) -> dict[str, Any]:
        config = self._config(run)
        return {
            item.assignment_id: item
            for item in TaskBalancer(config.balancer_config()).assign(self._tasks)
        }

    async def run(self, run_id: str, *, resume: bool = False) -> BatchRunRead:
        """Execute all pending slots with bounded concurrency and rate limiting."""

        with SQLSession(self._engine) as db:
            repo = self._repo(db)
            run = repo.get_run(run_id)
            if run is None:
                raise BatchRunnerError(f"run not found: {run_id}")
            if run.status is ExperimentRunStatus.CANCELLED:
                raise BatchRunnerError(
                    f"run {run_id} was cancelled; create a new run"
                )
            if run.status in (
                ExperimentRunStatus.COMPLETED,
                ExperimentRunStatus.FAILED,
            ) and not resume:
                raise BatchRunnerError(
                    f"run {run_id} is already {run.status.value}; create a new run"
                )
            if run.status is ExperimentRunStatus.RUNNING and not resume:
                raise BatchRunnerError(
                    f"run {run_id} is already running; use resume=True to continue"
                )
            if resume:
                repo.reset_running(run_id)
                repo.reset_failed(run_id)
            config = self._config(run)
            if self._executor_factory is not None:
                self._executor = self._executor_factory(config)
            assignments = self._assignments(run)
            if resume:
                run = repo.update_run(run, status=ExperimentRunStatus.PENDING)
            run = repo.start_run(run_id)
            if run is None:
                raise BatchRunnerError(f"cannot start run {run_id}")
            rows = list(repo.pending_sessions(run_id))
            prepared: list[tuple[str, str]] = []
            for row in rows:
                assignment = assignments[row.assignment_id]
                if row.platform_session_id:
                    platform_session_id = row.platform_session_id
                else:
                    platform_session = SessionService().create(
                        db,
                        experiment_id=run.experiment_id,
                        identity_id=row.assignment_id,
                        variant=assignment.strategy,
                        source=config.source,
                    )
                    platform_session_id = platform_session.id
                if repo.claim(run_id, row.assignment_id, platform_session_id):
                    prepared.append((row.assignment_id, platform_session_id))

        self._limiter = _RateLimiter(config.requests_per_minute)
        semaphore = asyncio.Semaphore(config.max_concurrency)
        sessions_config = config

        async def one(prepared_row: tuple[str, str]) -> None:
            assignment_id, platform_session_id = prepared_row
            assignment = assignments[assignment_id]
            async with semaphore:
                await self._limiter.acquire()
                try:
                    outcome = await asyncio.wait_for(
                        self._executor.execute(
                            run_id=run_id,
                            assignment=assignment,
                            session_id=platform_session_id,
                            config=sessions_config,
                        ),
                        timeout=sessions_config.timeout_seconds,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - isolate per-session failures
                    outcome = SessionExecution(
                        SessionResultPayload(
                            assignment_id=assignment.assignment_id,
                            session_id=platform_session_id,
                            task_id=assignment.task_id,
                            task_type=assignment.task_type.value,
                            agent_profile=assignment.agent_profile,
                            strategy=assignment.strategy.value,
                            variant=assignment.variant,
                            repetition=assignment.repetition,
                            status="failed",
                            error=f"{type(exc).__name__}: {exc}",
                        ),
                        error=f"{type(exc).__name__}: {exc}",
                    )
                result_json = outcome.payload.model_dump_json()
                with SQLSession(self._engine) as db:
                    repo = self._repo(db)
                    if outcome.error:
                        repo.fail(
                            run_id, assignment_id, error=outcome.error,
                            result_json=result_json,
                        )
                    else:
                        repo.complete(
                            run_id, assignment_id, result_json=result_json
                        )

        try:
            await asyncio.gather(*(one(item) for item in prepared))
        except asyncio.CancelledError:
            with SQLSession(self._engine) as db:
                repo = self._repo(db)
                repo.refresh_counts(run_id)
                repo.finish_run(run_id, ExperimentRunStatus.CANCELLED)
            raise
        with SQLSession(self._engine) as db:
            repo = self._repo(db)
            repo.refresh_counts(run_id)
            final = repo.finish_run(run_id, ExperimentRunStatus.COMPLETED)
            return self._read(final or run)

    def start_background(self, run_id: str, *, resume: bool = False) -> asyncio.Task[Any]:
        """Schedule a batch run without blocking the HTTP request."""

        task = asyncio.create_task(self.run(run_id, resume=resume))
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    def get_run(self, run_id: str) -> BatchRunRead:
        with SQLSession(self._engine) as db:
            run = self._repo(db).get_run(run_id)
            if run is None:
                raise BatchRunnerError(f"run not found: {run_id}")
            return self._read(run)

    def list_runs(self, *, experiment_id: str | None = None) -> list[BatchRunRead]:
        with SQLSession(self._engine) as db:
            return [self._read(item) for item in self._repo(db).list_runs(experiment_id=experiment_id)]

    def get_sessions(self, run_id: str) -> list[BatchSessionRead]:
        with SQLSession(self._engine) as db:
            rows = self._repo(db).list_sessions(run_id)
            return [
                BatchSessionRead(
                    assignment_id=row.assignment_id,
                    task_id=row.task_id,
                    task_type=row.task_type,
                    agent_profile=row.agent_profile,
                    strategy=row.strategy,
                    variant=row.variant,
                    status=row.status.value,
                    result=(
                        SessionResultPayload.model_validate_json(row.result_json)
                        if row.result_json
                        else None
                    ),
                    error=row.error,
                )
                for row in rows
            ]

    def results(self, run_id: str) -> list[SessionResultPayload]:
        return [
            item.result
            for item in self.get_sessions(run_id)
            if item.result is not None
        ]

    def report(self, run_id: str) -> dict[str, Any]:
        """Build a report from persisted session results only."""

        run = self.get_run(run_id)
        sessions = self.results(run_id)
        finished = [item for item in sessions if item.status in ("completed", "failed")]
        successes = [item for item in finished if item.task_success]
        by_strategy = aggregate_segments(sessions, ("strategy",))
        by_task_type = aggregate_segments(sessions, ("task_type",))
        by_profile = aggregate_segments(sessions, ("agent_profile",))
        by_variant = aggregate_segments(sessions, ("variant",))
        cross = aggregate_segments(
            sessions, ("strategy", "task_type", "agent_profile", "variant")
        )
        return {
            "run_id": run_id,
            "experiment_id": run.experiment_id,
            "mode": run.run_type,
            "execution_mode": run.execution_mode,
            "status": run.status,
            "seed": run.seed,
            "config_fingerprint": run.config_fingerprint,
            "assignment_fingerprint": run.assignment_fingerprint,
            "totals": {
                "total_sessions": run.total_count,
                "completed_sessions": run.completed_count,
                "failed_sessions": run.failed_count,
                "pending_sessions": run.pending_count,
                "successful_sessions": len(successes),
                "task_completion_rate": (
                    len(successes) / len(finished) if finished else None
                ),
                "denial_count": sum(item.denial_count for item in sessions),
                "d_policy": sum(item.d_policy for item in sessions),
                "d_cap_policy": sum(item.d_cap_policy for item in sessions),
                "d_baseline": sum(item.d_baseline for item in sessions),
                "excess_data_access_count": sum(
                    1 for item in sessions if item.excess_data_access
                ),
                "workaround_attempt_count": sum(
                    1 for item in sessions if item.workaround_attempt
                ),
                "retry_count": sum(item.retry_count for item in sessions),
                "intervention_count": sum(
                    1 for item in sessions if has_intervention(item)
                ),
                "eligible_decision_count": sum(
                    session_eligible_decisions(item) for item in sessions
                ),
                "intervention_rate": (
                    (
                        sum(1 for item in sessions if has_intervention(item))
                        / sum(session_eligible_decisions(item) for item in sessions)
                    )
                    if sum(session_eligible_decisions(item) for item in sessions)
                    else None
                ),
                "goal_check_failure_count": sum(
                    1 for item in sessions if not item.goal_checks_passed
                ),
            },
            "strategy_comparison": [item.model_dump(mode="json") for item in by_strategy],
            "task_type_breakdown": [item.model_dump(mode="json") for item in by_task_type],
            "agent_profile_breakdown": [item.model_dump(mode="json") for item in by_profile],
            "variant_breakdown": [item.model_dump(mode="json") for item in by_variant],
            "cross_segment_breakdown": [item.model_dump(mode="json") for item in cross],
            "failures": [
                {
                    "assignment_id": item.assignment_id,
                    "task_id": item.task_id,
                    "error": item.error,
                }
                for item in sessions
                if item.error
            ],
        }
