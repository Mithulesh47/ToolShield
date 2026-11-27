"""End-to-end Phase 2 lifecycle test with the real enforcement gateway."""

from __future__ import annotations

import asyncio

from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.experiment import BatchConfig, BatchMode, build_batch_runner
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.models import Event, Experiment, SessionRecord, ToolCall


def _sorted_results(runner, run_id):
    return sorted(
        [
            item.model_dump(exclude={"session_id"}, mode="json")
            for item in runner.results(run_id)
        ],
        key=lambda item: item["assignment_id"],
    )


class TestPhase2FullLifecycle:
    def test_configuration_to_persisted_aggregated_results(self):
        engine = create_platform_engine(":memory:")
        init_database(engine)
        runner = build_batch_runner(engine=engine)
        config = BatchConfig(
            experiment_id="p2-lifecycle",
            mode=BatchMode.PILOT,
            task_count=12,
            seed=42,
            max_concurrency=3,
            requests_per_minute=600,
        )
        run = runner.create(config)
        final = asyncio.run(runner.run(run.run_id))

        assert final.status == "completed"
        assert final.total_count == 12
        assert final.completed_count + final.failed_count == 12

        results = runner.results(run.run_id)
        assert len(results) == 12
        assert all(item.goal_spec_fingerprint for item in results)
        assert all(isinstance(item.goal_checks_passed, bool) for item in results)
        assert all(item.prompt_version == config.prompt_version for item in results)
        assert all(item.proposal_count >= 1 for item in results)

        successes = [item for item in results if item.task_success]
        with SQLSession(engine) as db:
            assert len(db.exec(select(Experiment)).all()) == 1
            assert len(db.exec(select(SessionRecord)).all()) == 12
            stored_calls = db.exec(select(ToolCall)).all()
            stored_events = db.exec(select(Event)).all()
        assert len(stored_calls) == sum(item.proposal_count for item in results)
        assert len(stored_events) == sum(1 for item in results if item.safe_task_completed_event)
        assert all(event.source.value == "experiment" for event in stored_events)
        assert all(
            event.payload["seed"] == config.seed for event in stored_events
        )

        report = runner.report(run.run_id)
        assert report["totals"]["successful_sessions"] == len(successes)
        assert sum(item["session_count"] for item in report["strategy_comparison"]) == 12
        assert sum(item["session_count"] for item in report["task_type_breakdown"]) == 12
        assert sum(item["session_count"] for item in report["agent_profile_breakdown"]) == 12
        assert sum(item["session_count"] for item in report["variant_breakdown"]) == 12
        assert all(
            item["task_completion_rate"] is not None
            for item in report["strategy_comparison"]
        )
        engine.dispose()

    def test_identical_seed_reproduces_deterministic_assignments_and_outcomes(self):
        def execute():
            engine = create_platform_engine(":memory:")
            init_database(engine)
            runner = build_batch_runner(engine=engine)
            config = BatchConfig(
                experiment_id="p2-repro",
                mode=BatchMode.PILOT,
                task_count=12,
                seed=4242,
                requests_per_minute=600,
            )
            run = runner.create(config)
            asyncio.run(runner.run(run.run_id))
            assignment_ids = sorted(
                item.assignment_id for item in runner.get_sessions(run.run_id)
            )
            results = _sorted_results(runner, run.run_id)
            engine.dispose()
            return assignment_ids, results

        first_ids, first_results = execute()
        second_ids, second_results = execute()
        assert first_ids == second_ids
        assert first_results == second_results

    def test_different_seed_changes_assignment_ids(self):
        def ids(seed: int):
            engine = create_platform_engine(":memory:")
            init_database(engine)
            runner = build_batch_runner(engine=engine)
            run = runner.create(
                BatchConfig(experiment_id=f"p2-seed-{seed}", task_count=12, seed=seed)
            )
            result = sorted(
                item.assignment_id for item in runner.get_sessions(run.run_id)
            )
            engine.dispose()
            return result

        assert ids(1) != ids(2)
