"""Asynchronous batch runner behaviour: limits, failures, resume and modes."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from backend.app.data import build_scenarios
from backend.app.experiment import (
    Assignment,
    BalancerConfig,
    BatchConfig,
    BatchMode,
    ExecutionMode,
    SessionResultPayload,
    TaskBalancer,
    build_task_specs,
)
from backend.app.experiment.batch import AsyncBatchRunner, BatchRunnerError, _RateLimiter
from backend.app.experiment.executors import SessionExecution
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.denials import DenialSetsTracker
from backend.app.platform.models import SessionRecord
from sqlmodel import Session as SQLSession
from sqlmodel import select


class FakeExecutor:
    """Controllable executor used only for orchestration tests."""

    def __init__(self, *, fail_ids: set[str] | None = None, delay: float = 0.0) -> None:
        self.fail_ids = fail_ids or set()
        self.delay = delay
        self.active = 0
        self.max_active = 0
        self.calls: list[str] = []

    async def execute(
        self, *, run_id: str, assignment: Assignment, session_id: str, config: BatchConfig
    ) -> SessionExecution:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.calls.append(assignment.assignment_id)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if assignment.assignment_id in self.fail_ids:
                raise RuntimeError("injected failure")
            return SessionExecution(
                SessionResultPayload(
                    assignment_id=assignment.assignment_id,
                    session_id=session_id,
                    task_id=assignment.task_id,
                    task_type=assignment.task_type.value,
                    agent_profile=assignment.agent_profile,
                    strategy=assignment.strategy.value,
                    variant=assignment.variant,
                    repetition=assignment.repetition,
                    status="completed",
                    task_success=True,
                    goal_checks_passed=True,
                )
            )
        finally:
            self.active -= 1


@pytest.fixture
def env(dataset):
    engine = create_platform_engine(":memory:")
    init_database(engine)
    tasks = build_task_specs(build_scenarios(dataset))
    return engine, tasks


def make_config(**overrides):
    values: dict[str, Any] = {
        "experiment_id": "batch-test",
        "mode": BatchMode.PILOT,
        "task_count": 12,
        "seed": 11,
        "max_concurrency": 2,
        "requests_per_minute": 600,
    }
    values.update(overrides)
    return BatchConfig(**values)


class TestBatchCreation:
    def test_pilot_and_final_configs_are_validated(self):
        pilot = make_config()
        assert pilot.mode is BatchMode.PILOT
        final = make_config(mode=BatchMode.FINAL, task_count=315)
        assert final.mode is BatchMode.FINAL
        with pytest.raises(ValueError):
            make_config(mode=BatchMode.PILOT, task_count=500)
        with pytest.raises(ValueError):
            make_config(execution_mode=ExecutionMode.LLM)
        with pytest.raises(ValueError):
            make_config(agent_profiles=("unknown",))

    def test_llm_requires_explicit_approval_and_config(self):
        from backend.app.llm import LLMConfig

        with pytest.raises(ValueError, match="operator_approval"):
            make_config(
                execution_mode=ExecutionMode.LLM,
                operator_approval=False,
                llm_config=LLMConfig(provider="scripted"),
            )
        approved = make_config(
            execution_mode=ExecutionMode.LLM,
            operator_approval=True,
            llm_config=LLMConfig(provider="scripted", model="offline"),
        )
        assert approved.execution_mode is ExecutionMode.LLM

    def test_create_persists_deterministic_plan(self, env):
        engine, tasks = env
        runner = AsyncBatchRunner(
            engine=engine, executor=FakeExecutor(), tracker=DenialSetsTracker(), tasks=tasks
        )
        config = make_config()
        run = runner.create(config)
        assert run.total_count == config.task_count
        assert run.pending_count == config.task_count
        assert run.assignment_fingerprint.startswith("sha256:")
        expected = TaskBalancer(config.balancer_config()).assign(tasks)
        assert len({item.assignment_id for item in expected}) == config.task_count
        assert [item.status for item in runner.get_sessions(run.run_id)] == [
            "pending"
        ] * config.task_count


class TestBatchExecution:
    def test_concurrency_limit_is_respected(self, env):
        engine, tasks = env
        executor = FakeExecutor(delay=0.01)
        runner = AsyncBatchRunner(
            engine=engine, executor=executor, tracker=DenialSetsTracker(), tasks=tasks
        )
        run = runner.create(make_config(max_concurrency=3))
        result = asyncio.run(runner.run(run.run_id))
        assert result.status == "completed"
        assert executor.max_active <= 3
        assert result.completed_count == 12

    def test_rate_limiter_spaces_requests(self):
        async def scenario():
            limiter = _RateLimiter(600)  # 100ms between requests
            started = time.monotonic()
            for _ in range(3):
                await limiter.acquire()
            return time.monotonic() - started

        assert asyncio.run(scenario()) >= 0.19

    def test_partial_failures_do_not_abort_batch(self, env):
        engine, tasks = env
        assignments = TaskBalancer(make_config().balancer_config()).assign(tasks)
        failing = {assignments[0].assignment_id}
        runner = AsyncBatchRunner(
            engine=engine,
            executor=FakeExecutor(fail_ids=failing),
            tracker=DenialSetsTracker(),
            tasks=tasks,
        )
        run = runner.create(make_config())
        result = asyncio.run(runner.run(run.run_id))
        assert result.status == "completed"
        assert result.completed_count == 11
        assert result.failed_count == 1
        assert any(item.error for item in runner.get_sessions(run.run_id))

    def test_duplicate_execution_is_rejected(self, env):
        engine, tasks = env
        runner = AsyncBatchRunner(
            engine=engine, executor=FakeExecutor(), tracker=DenialSetsTracker(), tasks=tasks
        )
        run = runner.create(make_config())
        asyncio.run(runner.run(run.run_id))
        with pytest.raises(BatchRunnerError, match="already completed"):
            asyncio.run(runner.run(run.run_id))

    def test_resume_retries_only_pending_sessions(self, env):
        engine, tasks = env
        assignments = TaskBalancer(make_config().balancer_config()).assign(tasks)
        failing = {assignments[0].assignment_id}
        executor = FakeExecutor(fail_ids=failing)
        runner = AsyncBatchRunner(
            engine=engine, executor=executor, tracker=DenialSetsTracker(), tasks=tasks
        )
        run = runner.create(make_config())
        asyncio.run(runner.run(run.run_id))
        with SQLSession(engine) as db:
            sessions_before = len(db.exec(select(SessionRecord)).all())
        executor.fail_ids = set()
        resumed = asyncio.run(runner.run(run.run_id, resume=True))
        assert resumed.status == "completed"
        assert resumed.failed_count == 0
        assert resumed.completed_count == 12
        assert executor.calls.count(assignments[0].assignment_id) == 2
        with SQLSession(engine) as db:
            assert len(db.exec(select(SessionRecord)).all()) == sessions_before

    def test_cancellation_marks_run_cancelled(self, env):
        engine, tasks = env

        class SlowExecutor(FakeExecutor):
            async def execute(self, **kwargs: Any) -> SessionExecution:
                await asyncio.sleep(10)
                return await super().execute(**kwargs)

        runner = AsyncBatchRunner(
            engine=engine, executor=SlowExecutor(), tracker=DenialSetsTracker(), tasks=tasks
        )
        run = runner.create(make_config())

        async def scenario():
            task = asyncio.create_task(runner.run(run.run_id))
            await asyncio.sleep(0.02)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            return runner.get_run(run.run_id)

        result = asyncio.run(scenario())
        assert result.status == "cancelled"

    def test_report_uses_persisted_results(self, env):
        engine, tasks = env
        runner = AsyncBatchRunner(
            engine=engine, executor=FakeExecutor(), tracker=DenialSetsTracker(), tasks=tasks
        )
        run = runner.create(make_config(mode=BatchMode.FINAL, task_count=30))
        asyncio.run(runner.run(run.run_id))
        report = runner.report(run.run_id)
        assert report["totals"]["total_sessions"] == 30
        assert report["totals"]["successful_sessions"] == 30
        assert report["totals"]["task_completion_rate"] == 1.0
        assert len(report["strategy_comparison"]) == 3
        assert len(report["task_type_breakdown"]) == 5
        assert len(report["agent_profile_breakdown"]) == 5
