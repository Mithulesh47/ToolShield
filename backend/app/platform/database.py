"""SQLModel engine creation, initialization and migration support.

The platform database is a separate SQLite file by default. Tests inject a
temporary path or ``:memory:``. Foreign-key enforcement and UTC timestamps are
applied at the connection/type level so every table behaves consistently.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from sqlalchemy import DateTime, Engine, TypeDecorator, create_engine, event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session as SQLSession
from sqlmodel import SQLModel

__all__ = [
    "DEFAULT_DB_PATH",
    "SCHEMA_VERSION",
    "SchemaVersionError",
    "UTCDateTime",
    "create_platform_engine",
    "get_session",
    "init_database",
    "reset_database",
    "session_scope",
]

SCHEMA_VERSION = 6
DEFAULT_DB_PATH = Path("toolshield_platform.sqlite3")
DB_PATH_VARIABLE = "TOOLSHIELD_PLATFORM_DB_PATH"


class SchemaVersionError(RuntimeError):
    """Raised when the database schema is newer than this application."""


class UTCDateTime(TypeDecorator):
    """Store naive UTC in SQLite and return timezone-aware UTC values."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:  # type: ignore[override]
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:  # type: ignore[override]
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


def _enable_foreign_keys(dbapi_connection, connection_record) -> None:  # noqa: ANN001
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def create_platform_engine(
    db_path: str | Path | None = None,
    *,
    echo: bool = False,
) -> Engine:
    """Create a SQLite engine for the platform database.

    ``db_path`` may be a filesystem path, ``":memory:"`` or a SQLAlchemy
    ``sqlite://`` URL. The environment variable
    ``TOOLSHIELD_PLATFORM_DB_PATH`` is used when no path is supplied.
    """

    value: str | Path
    if db_path is None:
        value = os.environ.get(DB_PATH_VARIABLE, str(DEFAULT_DB_PATH))
    else:
        value = db_path

    if isinstance(value, Path):
        url = f"sqlite:///{value}"
        in_memory = False
    elif value == ":memory:":
        url = "sqlite://"
        in_memory = True
    elif value.startswith("sqlite:"):
        url = value
        in_memory = value in ("sqlite://", "sqlite:///:memory:")
    else:
        url = f"sqlite:///{value}"
        in_memory = False

    kwargs: dict = {
        "echo": echo,
        "connect_args": {"check_same_thread": False},
    }
    if in_memory:
        # A shared in-memory database must use one connection pool.
        kwargs["poolclass"] = StaticPool
    engine = create_engine(url, **kwargs)
    event.listen(engine, "connect", _enable_foreign_keys)
    return engine


def _read_schema_version(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())


def _table_columns(engine: Engine, table: str) -> set[str]:
    with engine.connect() as connection:
        rows = connection.exec_driver_sql(f"PRAGMA table_info({table})").all()
    return {str(row[1]) for row in rows}


def _migrate_v1_to_v2(engine: Engine) -> None:
    """Additive migration from the Phase 1/2 platform schema.

    Adds only the new ``config_json`` column to an existing
    ``platform_experiments`` table. New Phase 3 tables are created by
    ``SQLModel.metadata.create_all`` and do not require data conversion. Every
    pre-existing row, pilot/final artifact and report is preserved.
    """

    columns = _table_columns(engine, "platform_experiments")
    if "config_json" not in columns:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE platform_experiments "
                "ADD COLUMN config_json TEXT NOT NULL DEFAULT '{}'"
            )


#: Every platform table that now carries the shared ``SourceTag`` contract.
#: SQLAlchemy stores non-native enum *names*, so the backfill default is
#: ``EXPERIMENT`` (matching pre-existing session/event rows).
_SOURCE_TABLES: tuple[str, ...] = (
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
)


def _add_column_if_missing(
    engine: Engine, table: str, column: str, definition: str
) -> None:
    if column in _table_columns(engine, table):
        return
    # ``definition`` is a fixed, module-owned string; never caller input.
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
        )


def _migrate_v2_to_v3(engine: Engine) -> None:
    """Add source tracking and assignment/delivery provenance (additive).

    Version 2 stored ``AssignmentSource`` (``local``/``flagsmith``) in
    ``platform_assignments.source``. That column is preserved as
    ``resolver_source``; the new ``source`` column uses the shared
    ``experiment``/``demo``/``shadow`` contract. No rows are deleted or
    rewritten and no column is dropped.
    """

    with engine.connect() as connection:
        table_names = {
            str(row[0])
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).all()
        }
    tables = _table_columns(engine, "platform_assignments") if "platform_assignments" in table_names else set()
    if tables and "resolver_source" not in tables and "source" in tables:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE platform_assignments "
                "RENAME COLUMN source TO resolver_source"
            )

    for table in _SOURCE_TABLES:
        _add_column_if_missing(
            engine,
            table,
            "source",
            "VARCHAR(16) NOT NULL DEFAULT 'EXPERIMENT'",
        )

    for column, definition in (
        ("assignment_id", "VARCHAR(64)"),
        ("assignment_fingerprint", "VARCHAR(128)"),
        ("config_fingerprint", "VARCHAR(128)"),
        ("resolver_source", "VARCHAR(32)"),
        ("flag_name", "VARCHAR(255)"),
        ("assignment_resolved_at", "DATETIME"),
    ):
        _add_column_if_missing(engine, "platform_sessions", column, definition)

    _add_column_if_missing(
        engine,
        "platform_events",
        "delivery_status",
        "VARCHAR(24) NOT NULL DEFAULT 'NOT_SUBMITTED'",
    )
    for column, definition in (
        ("receipt_status", "INTEGER"),
        ("receipt_accepted", "INTEGER"),
        ("receipt_rejected_count", "INTEGER"),
        (
            "delivery_status",
            "VARCHAR(24) NOT NULL DEFAULT 'NOT_SUBMITTED'",
        ),
    ):
        _add_column_if_missing(engine, "platform_outbox_events", column, definition)


def _migrate_v3_to_v4(engine: Engine) -> None:
    """Add approval-controlled rollout metadata (additive, no row rewrites).

    The legacy ``status`` enum constraint is intentionally untouched: the P3-17
    state machine lives in the new plain-string ``workflow_state`` column.
    """

    with engine.connect() as connection:
        table_names = {
            str(row[0])
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).all()
        }
    if "platform_rollouts" not in table_names:
        return
    for column, definition in (
        ("workflow", "VARCHAR(16) NOT NULL DEFAULT 'legacy'"),
        ("workflow_state", "VARCHAR(32) DEFAULT NULL"),
        ("creator", "VARCHAR(256) DEFAULT NULL"),
        ("applied_by", "VARCHAR(256) DEFAULT NULL"),
        ("applied_at", "DATETIME DEFAULT NULL"),
        ("rolled_back_by", "VARCHAR(256) DEFAULT NULL"),
        ("rolled_back_at", "DATETIME DEFAULT NULL"),
        ("proposed_config_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("config_diff_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("provider_status", "VARCHAR(32) NOT NULL DEFAULT 'not_attempted'"),
        ("provider_detail", "TEXT DEFAULT NULL"),
        ("operation_lock", "VARCHAR(32) DEFAULT NULL"),
    ):
        _add_column_if_missing(engine, "platform_rollouts", column, definition)


def _migrate_v4_to_v5(engine: Engine) -> None:
    """Add the dedicated shadow-evaluation store (additive).

    The two shadow tables are created by ``SQLModel.metadata.create_all`` above
    because they are new rather than altered. No experiment, session, event,
    assignment or Flagsmith row is read, rewritten, deleted or re-labelled by
    this version step; shadow evaluations are written only by the read-only
    evaluation service into their own tables.
    """

    return


def _migrate_v5_to_v6(engine: Engine) -> None:
    """Add simulated approval records (additive, no row rewrites).

    ``platform_tool_call_approvals`` is a new table created by
    ``SQLModel.metadata.create_all``. Existing sessions, tool calls, events,
    assignments and experiment results are never read, rewritten or deleted.
    """

    return


def init_database(engine: Engine) -> None:
    """Create tables, migrate older databases and set the schema version.

    Version 1 was the Phase 1/2 schema. Version 2 adds the Phase 3 tables and
    the additive ``config_json`` column. Version 3 adds shared source tracking
    and assignment/delivery provenance. Version 4 adds additive approval
    workflow metadata to rollouts. Version 5 adds the isolated shadow-evaluation
    store. Version 6 adds simulated VERIFY approval records. Migration never
    deletes or rewrites experiment data.
    """

    # Imported lazily so models can import UTCDateTime without a cycle.
    from . import models  # noqa: F401
    from .. import shadow_evaluation  # noqa: F401
    from ..redteam import models as _redteam_models  # noqa: F401

    current = _read_schema_version(engine)
    if current > SCHEMA_VERSION:
        raise SchemaVersionError(
            f"database schema version {current} is newer than supported "
            f"version {SCHEMA_VERSION}"
        )

    SQLModel.metadata.create_all(engine)
    if current < 2:
        _migrate_v1_to_v2(engine)
    if current < 3:
        _migrate_v2_to_v3(engine)
    if current < 4:
        _migrate_v3_to_v4(engine)
    if current < 5:
        _migrate_v4_to_v5(engine)
    if current < 6:
        _migrate_v5_to_v6(engine)

    with engine.begin() as connection:
        connection.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")


def reset_database(engine: Engine) -> None:
    """Drop and recreate all platform tables. Intended for tests only."""

    from . import models  # noqa: F401
    from .. import shadow_evaluation  # noqa: F401
    from ..redteam import models as _redteam_models  # noqa: F401

    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")


def get_session(engine: Engine) -> SQLSession:
    """Create a new SQLModel session for one unit of work."""

    return SQLSession(engine)


@contextmanager
def session_scope(engine: Engine) -> Iterator[SQLSession]:
    """Yield a session and commit or roll back atomically."""

    session = get_session(engine)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
