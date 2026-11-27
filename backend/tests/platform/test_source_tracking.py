"""P3-06: source-field schema, migration and isolation tests.

All provider interactions in this module are local/in-memory; no external
Flagsmith account is contacted.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.platform.database import (
    SCHEMA_VERSION,
    create_platform_engine,
    init_database,
)
from backend.app.platform.models import (
    Experiment,
    Event,
    SessionRecord,
    ToolCall,
)
from backend.app.platform.repositories import (
    EventRepository,
    ExperimentRepository,
    SessionRepository,
    ToolCallRepository,
)
from backend.app.platform.services import EventEmitter
from backend.app.schemas import (
    EnforcementStrategy,
    EventName,
    GatewayDecision,
    SourceTag,
)

ALL_PLATFORM_TABLES = (
    "platform_experiments",
    "platform_sessions",
    "platform_tool_calls",
    "platform_events",
    "platform_experiment_runs",
    "platform_run_sessions",
    "platform_assignments",
    "platform_experiment_events",
    "platform_outbox_events",
    "platform_rollouts",
    "platform_rollout_events",
    "platform_setup_recommendations",
    "platform_tool_call_approvals",
    "platform_redteam_runs",
    "platform_redteam_results",
)


@pytest.fixture()
def engine():
    created = create_platform_engine(":memory:")
    init_database(created)
    yield created
    created.dispose()


class TestSourceSchema:
    def test_every_platform_table_has_a_source_column(self, engine) -> None:
        with engine.connect() as connection:
            columns = {
                row[0]: {item[1] for item in connection.exec_driver_sql(
                    f"PRAGMA table_info({row[0]})"
                ).all()}
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).all()
                if row[0].startswith("platform_")
            }
        assert set(columns) == set(ALL_PLATFORM_TABLES)
        assert all("source" in fields for fields in columns.values())

    def test_source_contract_is_enforced_on_new_columns(self, engine) -> None:
        # The same constraint used for sessions/events is applied to the
        # columns added in schema v3 (tool calls and experiments).
        with SQLSession(engine) as db:
            experiment = ExperimentRepository(db).add(
                experiment_id="exp-source", name="Source", source=SourceTag.DEMO
            )
            session = SessionRepository(db).add(
                experiment_id=experiment.id,
                identity_id="identity-source",
                variant=EnforcementStrategy.PERMISSION_ONLY,
                source=SourceTag.DEMO,
            )
            db.commit()
            session_id = session.id
        with engine.begin() as connection:
            with pytest.raises(IntegrityError):
                connection.execute(
                    text(
                        "INSERT INTO platform_tool_calls "
                        "(id, session_id, tool_name, operation, normalized_route, "
                        "normalized_args_hash, decision, executed, created_at, source) "
                        "VALUES ('tc-bad', :sid, 't', 'op', 't.op', 'hash', 'ALLOW', 0, "
                        "'2026-01-01 00:00:00', 'invalid')"
                    ),
                    {"sid": session_id},
                )
        with engine.begin() as connection:
            with pytest.raises(IntegrityError):
                connection.execute(
                    text(
                        "UPDATE platform_experiments SET source='invalid' WHERE id='exp-source'"
                    )
                )

    def test_tool_calls_inherit_and_preserve_session_source(self, engine) -> None:
        with SQLSession(engine) as db:
            for source in (SourceTag.EXPERIMENT, SourceTag.DEMO, SourceTag.SHADOW):
                experiment = ExperimentRepository(db).add(
                    experiment_id=f"exp-{source.value}",
                    name=source.value,
                    source=source,
                )
                session = SessionRepository(db).add(
                    experiment_id=experiment.id,
                    identity_id=f"identity-{source.value}",
                    variant=EnforcementStrategy.PERMISSION_ONLY,
                    source=source,
                )
                call = ToolCallRepository(db).add(
                    session_id=session.id,
                    tool_name="feedback_search",
                    operation="search",
                    normalized_route="feedback_search.search",
                    normalized_args_hash="hash",
                    decision=GatewayDecision.ALLOW,
                    denial_reason=None,
                    executed=True,
                    source=session.source,
                )
                db.commit()
            calls = db.exec(select(ToolCall).order_by(ToolCall.id)).all()
            assert {item.source for item in calls} == set(SourceTag)
            by_source = {
                item.source: item.id
                for item in db.exec(select(SessionRecord)).all()
            }
            assert all(item.session_id == by_source[item.source] for item in calls)

    def test_events_are_isolated_by_source(self, engine) -> None:
        with SQLSession(engine) as db:
            for source in SourceTag:
                experiment = ExperimentRepository(db).add(
                    experiment_id=f"event-exp-{source.value}",
                    name=source.value,
                    source=source,
                )
                session = SessionRepository(db).add(
                    experiment_id=experiment.id,
                    identity_id=f"event-identity-{source.value}",
                    variant=EnforcementStrategy.PERMISSION_ONLY,
                    source=source,
                )
                EventEmitter(enqueue_metrics=False).emit(
                    db,
                    session_id=session.id,
                    event_name=EventName.SAFE_TASK_COMPLETED,
                    source=source,
                )
            events = db.exec(select(Event)).all()
            assert {item.source for item in events} == set(SourceTag)
            assert EventRepository(db).get_by_metric(
                next(
                    item.id
                    for item in db.exec(select(SessionRecord)).all()
                    if item.source is SourceTag.SHADOW
                ),
                EventName.SAFE_TASK_COMPLETED,
            ) is not None


class TestMigrationToV3:
    def test_pilot_v1_artifact_migrates_to_v3_without_data_loss(
        self, tmp_path: Path
    ) -> None:
        source = Path("artifacts/phase2/pilot.sqlite3")
        if not source.is_file():
            pytest.skip("phase 2 artifact is unavailable")
        target = tmp_path / "pilot.sqlite3"
        shutil.copy(source, target)
        engine = create_platform_engine(target)
        try:
            init_database(engine)
            with engine.connect() as connection:
                version = connection.exec_driver_sql(
                    "PRAGMA user_version"
                ).scalar_one()
                columns = {
                    row[1]
                    for row in connection.exec_driver_sql(
                        "PRAGMA table_info(platform_tool_calls)"
                    ).all()
                }
                sessions = connection.exec_driver_sql(
                    "SELECT count(*) FROM platform_sessions"
                ).scalar_one()
            assert int(version) == SCHEMA_VERSION
            assert "source" in columns
            assert sessions == 60
        finally:
            engine.dispose()

    def test_v2_assignment_source_is_preserved_as_resolver_source(
        self, tmp_path: Path
    ) -> None:
        # Build a minimal v2-shaped database: the old ``source`` column held
        # AssignmentSource values, which must not be relabelled as SourceTag.
        engine = create_platform_engine(tmp_path / "v2.sqlite3")
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "CREATE TABLE platform_assignments ("
                    "id VARCHAR(64) PRIMARY KEY, experiment_id VARCHAR(128), "
                    "identity_id VARCHAR(256), flag_name VARCHAR(255), "
                    "variant VARCHAR(64), source VARCHAR(32), "
                    "environment_fingerprint VARCHAR(128), "
                    "assignment_fingerprint VARCHAR(128), "
                    "config_fingerprint VARCHAR(128), resolver_version VARCHAR(64), "
                    "resolved_at DATETIME, created_at DATETIME)"
                )
                connection.exec_driver_sql(
                    "INSERT INTO platform_assignments "
                    "(id, experiment_id, identity_id, source) "
                    "VALUES ('asg_old', 'exp-old', 'identity-old', 'flagsmith')"
                )
                connection.exec_driver_sql("PRAGMA user_version = 2")
            init_database(engine)
            with engine.connect() as connection:
                row = connection.exec_driver_sql(
                    "SELECT source, resolver_source FROM platform_assignments "
                    "WHERE id='asg_old'"
                ).one()
            assert tuple(row) == ("EXPERIMENT", "flagsmith")
        finally:
            engine.dispose()
