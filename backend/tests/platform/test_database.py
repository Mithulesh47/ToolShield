"""Database initialization, constraints and relationship tests."""

from __future__ import annotations

from datetime import timezone

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from backend.app.platform.database import (
    SCHEMA_VERSION,
    create_platform_engine,
    get_session,
    init_database,
    reset_database,
)
from backend.app.platform.models import Event, Experiment, SessionRecord, ToolCall
from backend.app.schemas import (
    EnforcementStrategy,
    EventName,
    GatewayDecision,
    SessionStatus,
    SourceTag,
)


@pytest.fixture()
def engine():
    engine = create_platform_engine(":memory:")
    init_database(engine)
    yield engine
    engine.dispose()


def _experiment(session, experiment_id: str = "exp-1") -> Experiment:
    record = Experiment(id=experiment_id, name="Experiment", description="")
    session.add(record)
    session.commit()
    return record


def _session(session, experiment_id: str = "exp-1") -> SessionRecord:
    record = SessionRecord(
        experiment_id=experiment_id,
        identity_id="identity-1",
        variant=EnforcementStrategy.PERMISSION_ONLY,
        source=SourceTag.EXPERIMENT,
    )
    session.add(record)
    session.commit()
    return record


class TestInitialization:
    def test_schema_version_is_set(self, engine) -> None:
        with engine.connect() as connection:
            version = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
        assert int(version) == SCHEMA_VERSION

    def test_tables_exist(self, engine) -> None:
        with engine.connect() as connection:
            names = {
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        assert {
            "platform_experiments",
            "platform_sessions",
            "platform_tool_calls",
            "platform_events",
        } <= names

    def test_reset_recreates_schema(self, engine) -> None:
        with get_session(engine) as session:
            _experiment(session)
        reset_database(engine)
        with get_session(engine) as session:
            assert session.exec(select(Experiment)).all() == []


class TestRelationships:
    def test_relationships_and_cascade(self, engine) -> None:
        with get_session(engine) as session:
            experiment = _experiment(session)
            record = _session(session)
            call = ToolCall(
                session_id=record.id,
                tool_name="feedback_search",
                operation="search",
                normalized_route="/feedback_search/search",
                normalized_args_hash="sha256:" + "0" * 64,
                decision=GatewayDecision.ALLOW,
                executed=True,
            )
            event = Event(
                session_id=record.id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
                payload={"ok": True},
            )
            session.add(call)
            session.add(event)
            session.commit()

            session.refresh(experiment)
            session.refresh(record)
            assert [item.id for item in experiment.sessions] == [record.id]
            assert [item.id for item in record.tool_calls] == [call.id]
            assert [item.id for item in record.events] == [event.id]

            session.delete(experiment)
            session.commit()

        with get_session(engine) as session:
            assert session.exec(select(SessionRecord)).all() == []
            assert session.exec(select(ToolCall)).all() == []
            assert session.exec(select(Event)).all() == []

    def test_foreign_key_rejects_unknown_session(self, engine) -> None:
        with get_session(engine) as session:
            session.add(
                ToolCall(
                    session_id="missing",
                    tool_name="t",
                    operation="o",
                    normalized_route="/t/o",
                    normalized_args_hash="sha256:" + "0" * 64,
                    decision=GatewayDecision.ALLOW,
                    executed=False,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()

    def test_foreign_key_rejects_unknown_experiment(self, engine) -> None:
        with get_session(engine) as session:
            session.add(
                SessionRecord(
                    experiment_id="missing",
                    identity_id="identity",
                    variant=EnforcementStrategy.PERMISSION_ONLY,
                    source=SourceTag.EXPERIMENT,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()


class TestConstraints:
    def test_invalid_source_is_rejected_by_database(self, engine) -> None:
        with get_session(engine) as session:
            _experiment(session)
            with pytest.raises(IntegrityError):
                session.connection().exec_driver_sql(
                    "INSERT INTO platform_sessions "
                    "(id, experiment_id, identity_id, variant, source, status, started_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        "ses-bad",
                        "exp-1",
                        "identity",
                        "PERMISSION_ONLY",
                        "bogus",
                        "CREATED",
                        "2026-01-01 00:00:00",
                    ),
                )
                session.commit()

    def test_invalid_event_name_is_rejected_by_database(self, engine) -> None:
        with get_session(engine) as session:
            _experiment(session)
            record = _session(session)
            with pytest.raises(IntegrityError):
                session.connection().exec_driver_sql(
                    "INSERT INTO platform_events "
                    "(id, session_id, event_name, source, payload, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        "evt-bad",
                        record.id,
                        "not_an_event",
                        "EXPERIMENT",
                        "{}",
                        "2026-01-01 00:00:00",
                    ),
                )
                session.commit()

    def test_idempotency_key_is_unique(self, engine) -> None:
        with get_session(engine) as session:
            _experiment(session)
            record = _session(session)
            first = Event(
                session_id=record.id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
                payload={},
                idempotency_key="same-key",
            )
            session.add(first)
            session.commit()

            session.add(
                Event(
                    session_id=record.id,
                    event_name=EventName.SAFE_TASK_COMPLETED,
                    source=SourceTag.EXPERIMENT,
                    payload={},
                    idempotency_key="same-key",
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()

    def test_utc_timestamps_are_timezone_aware(self, engine) -> None:
        with get_session(engine) as session:
            _experiment(session)
            record = _session(session)
            session.refresh(record)
            assert record.started_at.tzinfo is not None
            assert record.started_at.utcoffset() == timezone.utc.utcoffset(None)


class TestEnums:
    def test_session_status_defaults_to_created(self, engine) -> None:
        with get_session(engine) as session:
            _experiment(session)
            record = _session(session)
            assert record.status is SessionStatus.CREATED
