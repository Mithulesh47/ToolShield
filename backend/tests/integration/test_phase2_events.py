"""Event emission, deduplication and source-tag integration for batch runs."""

from __future__ import annotations

import asyncio

from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.experiment import BatchConfig, build_batch_runner
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.models import Event, SessionRecord
from backend.app.schemas import SourceTag


def _run_with_source(source: SourceTag):
    engine = create_platform_engine(":memory:")
    init_database(engine)
    runner = build_batch_runner(engine=engine)
    config = BatchConfig(
        experiment_id=f"events-{source.value}", task_count=6, seed=3, source=source,
        requests_per_minute=600,
    )
    run = runner.create(config)
    asyncio.run(runner.run(run.run_id))
    with SQLSession(engine) as db:
        events = list(db.exec(select(Event)).all())
        sessions = list(db.exec(select(SessionRecord)).all())
    results = runner.results(run.run_id)
    engine.dispose()
    return runner, run, events, sessions, results


class TestPhase2EventEmission:
    def test_events_are_emitted_only_for_successful_goal_checks(self):
        _, _, events, sessions, results = _run_with_source(SourceTag.EXPERIMENT)
        expected = sum(1 for item in results if item.task_success)
        assert len(events) == expected
        assert len(sessions) == 6
        successful_ids = {item.session_id for item in results if item.task_success}
        assert {item.session_id for item in events} == successful_ids

    def test_source_tags_are_respected(self):
        for source in (SourceTag.DEMO, SourceTag.SHADOW):
            _, _, events, sessions, _ = _run_with_source(source)
            assert all(item.source is source for item in events)
            assert all(item.source is source for item in sessions)

    def test_resume_does_not_duplicate_events(self):
        engine = create_platform_engine(":memory:")
        init_database(engine)
        runner = build_batch_runner(engine=engine)
        run = runner.create(
            BatchConfig(experiment_id="events-resume", task_count=6, seed=9, requests_per_minute=600)
        )
        asyncio.run(runner.run(run.run_id))
        with SQLSession(engine) as db:
            before = len(db.exec(select(Event)).all())
        asyncio.run(runner.run(run.run_id, resume=True))
        with SQLSession(engine) as db:
            assert len(db.exec(select(Event)).all()) == before
        engine.dispose()
