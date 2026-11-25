"""SQLite-backed experiment persistence with atomic claim primitives.

Connection strategy: each public operation opens its own connection, uses it
only on the calling thread, and closes it on exit (default
``check_same_thread=True``). Multi-statement operations use a short
``BEGIN IMMEDIATE`` write transaction so a single writer can atomically claim
an experiment or condition while readers continue under WAL mode.
"""

from __future__ import annotations

import functools
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence, TypeVar

from pydantic_core import ValidationError

from ..experiment.models import (
    ConditionOutcome,
    ExperimentConfig,
    ExperimentManifest,
    MatrixCondition,
    StrategyAggregate,
)
from ..integrations.flagsmith.errors import InvalidAssignmentError
from ..integrations.flagsmith.models import FlagAssignment
from ..schemas import EnforcementStrategy
from .models import (
    SCHEMA_VERSION,
    SCHEMA_VERSION_TEXT,
    AggregateRecord,
    ConditionRecord,
    ConditionState,
    ExperimentProgress,
    ExperimentRecord,
    ExperimentStatus,
    dump_model,
    load_model,
)

__all__ = [
    "ClaimConflictError",
    "DuplicateAggregateError",
    "DuplicateAssignmentError",
    "DuplicateConditionError",
    "DuplicateExperimentError",
    "ExperimentRepository",
    "InvalidTransitionError",
    "MissingConditionError",
    "MissingExperimentError",
    "PersistenceError",
    "SchemaVersionError",
]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS experiments (
    experiment_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    config_json TEXT NOT NULL,
    manifest_json TEXT NULL,
    assignment_json TEXT NULL,
    error TEXT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT NULL,
    completed_at TEXT NULL,
    conditions_planned INTEGER NOT NULL DEFAULT 0,
    conditions_completed INTEGER NOT NULL DEFAULT 0,
    conditions_failed_execution INTEGER NOT NULL DEFAULT 0,
    conditions_pending INTEGER NOT NULL DEFAULT 0,
    conditions_running INTEGER NOT NULL DEFAULT 0,
    schema_version TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_experiments_status
    ON experiments(status);

CREATE TABLE IF NOT EXISTS conditions (
    pk INTEGER PRIMARY KEY,
    experiment_id TEXT NOT NULL,
    matrix_index INTEGER NOT NULL,
    session_id TEXT NOT NULL UNIQUE,
    strategy TEXT NOT NULL,
    scenario_id TEXT NOT NULL,
    agent_profile TEXT NOT NULL,
    repetition INTEGER NOT NULL,
    state TEXT NOT NULL,
    error TEXT NULL,
    started_at TEXT NULL,
    completed_at TEXT NULL,
    outcome_json TEXT NULL,
    UNIQUE (experiment_id, matrix_index),
    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_conditions_experiment_order
    ON conditions(experiment_id, matrix_index);

CREATE TABLE IF NOT EXISTS aggregates (
    experiment_id TEXT NOT NULL,
    strategy TEXT NOT NULL,
    aggregate_json TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, strategy),
    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id) ON DELETE CASCADE
);
"""


class PersistenceError(Exception):
    """Base class for safely wrapped persistence failures."""


class DuplicateExperimentError(PersistenceError):
    def __init__(self, experiment_id: str) -> None:
        super().__init__(f"experiment already exists: {experiment_id}")
        self.experiment_id = experiment_id


class MissingExperimentError(PersistenceError):
    def __init__(self, experiment_id: str) -> None:
        super().__init__(f"experiment not found: {experiment_id}")
        self.experiment_id = experiment_id


class MissingConditionError(PersistenceError):
    def __init__(self, session_id: str) -> None:
        super().__init__(f"condition not found: {session_id}")
        self.session_id = session_id


class DuplicateConditionError(PersistenceError):
    def __init__(self, detail: str = "duplicate condition") -> None:
        super().__init__(detail)


class DuplicateAggregateError(PersistenceError):
    def __init__(self, experiment_id: str, strategy: str) -> None:
        super().__init__(
            f"aggregate already exists: {experiment_id}/{strategy}"
        )
        self.experiment_id = experiment_id
        self.strategy = strategy


class DuplicateAssignmentError(PersistenceError):
    def __init__(self, experiment_id: str) -> None:
        super().__init__(f"assignment already exists for experiment: {experiment_id}")
        self.experiment_id = experiment_id


class ClaimConflictError(PersistenceError):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)


class InvalidTransitionError(PersistenceError):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)


class SchemaVersionError(PersistenceError):
    def __init__(self, found: int, expected: int) -> None:
        super().__init__(
            f"unsupported schema version: found {found}, expected {expected}"
        )
        self.found = found
        self.expected = expected


FuncT = TypeVar("FuncT", bound=Callable[..., Any])


def _wrap_sqlite_errors(func: FuncT) -> FuncT:
    """Keep raw SQLite exception text out of the public repository API."""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except PersistenceError:
            raise
        except sqlite3.Error as exc:
            raise PersistenceError("sqlite persistence operation failed") from exc

    return wrapper  # type: ignore[return-value]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_error(error: str | None) -> str | None:
    """Bound and normalise stored failure text."""

    if error is None:
        return None
    return " ".join(str(error).split())[:2000] or None


class ExperimentRepository:
    """Repository for experiment lifecycle, matrix and aggregate records.

    ``fail_experiment_if_created`` is the ownership-safe cleanup primitive: it
    conditionally fails a still-CREATED experiment in one transaction and
    cannot overwrite a RUNNING or terminal state claimed by another caller.
    """

    def __init__(self, db_path: str | Path, *, timeout: float = 30.0) -> None:
        self._path = Path(db_path)
        self._timeout = timeout
        self._initialize()

    @property
    def db_path(self) -> Path:
        return self._path

    # -- connection and schema -------------------------------------------

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            str(self._path), timeout=self._timeout, isolation_level=None
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(f"PRAGMA busy_timeout = {int(self._timeout * 1000)}")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    @_wrap_sqlite_errors
    def _initialize(self) -> None:
        with self._connect() as conn:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version == 0:
                try:
                    conn.execute("PRAGMA journal_mode = WAL")
                except sqlite3.OperationalError:
                    # Rollback-journal mode remains valid on restricted filesystems.
                    pass
                conn.executescript(SCHEMA_SQL)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif version == 1:
                # Migrate v1 -> v2 inside one ``BEGIN IMMEDIATE`` transaction so
                # the column addition and version bump commit or roll back
                # together. A failed migration leaves the v1 database intact.
                with self._transaction() as migrate_conn:
                    self._migrate_v1(migrate_conn)
            elif version != SCHEMA_VERSION:
                raise SchemaVersionError(version, SCHEMA_VERSION)

    def _migrate_v1(self, conn: sqlite3.Connection) -> None:
        """Bring a schema v1 database up to the latest schema version.

        Runs inside the caller's write transaction. The nullable
        ``assignment_json`` column is added only when absent; the schema version
        is then bumped. Existing rows are never rewritten, so experiments,
        conditions, aggregates and counters are preserved as-is.
        """

        columns = [
            row[1]
            for row in conn.execute("PRAGMA table_info(experiments)").fetchall()
        ]
        if "assignment_json" not in columns:
            conn.execute(
                "ALTER TABLE experiments ADD COLUMN assignment_json TEXT NULL"
            )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    # -- row conversion ---------------------------------------------------

    @staticmethod
    def _experiment_from_row(row: sqlite3.Row) -> ExperimentRecord:
        return ExperimentRecord.model_validate(dict(row))

    @staticmethod
    def _condition_from_row(row: sqlite3.Row) -> ConditionRecord:
        return ConditionRecord.model_validate(dict(row))

    @staticmethod
    def _aggregate_from_row(row: sqlite3.Row) -> AggregateRecord:
        return AggregateRecord.model_validate(dict(row))

    def _get_experiment(
        self, conn: sqlite3.Connection, experiment_id: str
    ) -> ExperimentRecord:
        row = conn.execute(
            "SELECT * FROM experiments WHERE experiment_id = ?", (experiment_id,)
        ).fetchone()
        if row is None:
            raise MissingExperimentError(experiment_id)
        return self._experiment_from_row(row)

    def _get_condition(
        self, conn: sqlite3.Connection, session_id: str
    ) -> ConditionRecord:
        row = conn.execute(
            "SELECT * FROM conditions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise MissingConditionError(session_id)
        return self._condition_from_row(row)

    def _refresh_counters(
        self, conn: sqlite3.Connection, experiment_id: str
    ) -> None:
        """Derive materialized counters from condition rows in one statement."""

        conn.execute(
            """
            UPDATE experiments
            SET conditions_planned = (
                    SELECT COUNT(*) FROM conditions WHERE experiment_id = ?),
                conditions_pending = (
                    SELECT COUNT(*) FROM conditions
                    WHERE experiment_id = ? AND state = ?),
                conditions_running = (
                    SELECT COUNT(*) FROM conditions
                    WHERE experiment_id = ? AND state = ?),
                conditions_completed = (
                    SELECT COUNT(*) FROM conditions
                    WHERE experiment_id = ? AND state = ?),
                conditions_failed_execution = (
                    SELECT COUNT(*) FROM conditions
                    WHERE experiment_id = ? AND state = ?)
            WHERE experiment_id = ?
            """,
            (
                experiment_id,
                experiment_id,
                ConditionState.PENDING.value,
                experiment_id,
                ConditionState.RUNNING.value,
                experiment_id,
                ConditionState.COMPLETED.value,
                experiment_id,
                ConditionState.EXECUTION_FAILED.value,
                experiment_id,
            ),
        )

    # -- experiment operations -------------------------------------------

    @_wrap_sqlite_errors
    def create_experiment(
        self,
        config: ExperimentConfig | dict[str, Any],
        *,
        created_at: str | None = None,
    ) -> ExperimentRecord:
        validated = (
            config
            if isinstance(config, ExperimentConfig)
            else ExperimentConfig.model_validate(config)
        )
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO experiments (
                        experiment_id, status, config_json, created_at, schema_version
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        validated.experiment_id,
                        ExperimentStatus.CREATED.value,
                        dump_model(validated),
                        created_at or _utc_now(),
                        SCHEMA_VERSION_TEXT,
                    ),
                )
                return self._get_experiment(conn, validated.experiment_id)
        except sqlite3.IntegrityError as exc:
            raise DuplicateExperimentError(validated.experiment_id) from exc

    @_wrap_sqlite_errors
    def get_experiment(self, experiment_id: str) -> ExperimentRecord:
        with self._connect() as conn:
            return self._get_experiment(conn, experiment_id)

    @_wrap_sqlite_errors
    def get_experiment_snapshot(
        self, experiment_id: str
    ) -> tuple[ExperimentRecord, list[ConditionRecord], list[AggregateRecord]]:
        """Read experiment, ordered conditions and aggregates in one snapshot.

        A deferred read transaction gives a consistent view while status,
        conditions and aggregates are loaded. Missing experiments raise the
        established ``MissingExperimentError``; no row is mutated.
        """

        with self._connect() as conn:
            conn.execute("BEGIN")
            try:
                record = self._get_experiment(conn, experiment_id)
                condition_rows = conn.execute(
                    """
                    SELECT * FROM conditions
                    WHERE experiment_id = ?
                    ORDER BY matrix_index
                    """,
                    (experiment_id,),
                ).fetchall()
                aggregate_rows = conn.execute(
                    """
                    SELECT * FROM aggregates
                    WHERE experiment_id = ?
                    ORDER BY strategy
                    """,
                    (experiment_id,),
                ).fetchall()
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return (
            record,
            [self._condition_from_row(row) for row in condition_rows],
            [self._aggregate_from_row(row) for row in aggregate_rows],
        )

    @_wrap_sqlite_errors
    def list_experiments(
        self,
        *,
        status: ExperimentStatus | str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ExperimentRecord]:
        if limit < 1 or offset < 0:
            raise ValueError("limit must be positive and offset non-negative")
        query = "SELECT * FROM experiments"
        params: list[Any] = []
        if status is not None:
            status_value = status.value if isinstance(status, ExperimentStatus) else str(status)
            query += " WHERE status = ?"
            params.append(status_value)
        query += " ORDER BY created_at, experiment_id LIMIT ? OFFSET ?"
        params.extend((limit, offset))
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._experiment_from_row(row) for row in rows]

    @_wrap_sqlite_errors
    def get_manifest(self, experiment_id: str) -> ExperimentManifest | None:
        return self.get_experiment(experiment_id).manifest

    @_wrap_sqlite_errors
    def get_progress(self, experiment_id: str) -> ExperimentProgress:
        return self.get_experiment(experiment_id).progress

    @_wrap_sqlite_errors
    def claim_experiment(
        self, experiment_id: str, *, started_at: str | None = None
    ) -> ExperimentRecord:
        with self._transaction() as conn:
            self._get_experiment(conn, experiment_id)
            result = conn.execute(
                """
                UPDATE experiments
                SET status = ?, started_at = ?
                WHERE experiment_id = ? AND status = ?
                """,
                (
                    ExperimentStatus.RUNNING.value,
                    started_at or _utc_now(),
                    experiment_id,
                    ExperimentStatus.CREATED.value,
                ),
            )
            if result.rowcount != 1:
                self._raise_claim_conflict(conn, experiment_id)
            return self._get_experiment(conn, experiment_id)

    def _raise_claim_conflict(
        self, conn: sqlite3.Connection, experiment_id: str
    ) -> None:
        """Distinguish a live claim race from a terminal-state misuse."""

        row = conn.execute(
            "SELECT status FROM experiments WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchone()
        status = row["status"] if row is not None else None
        if status == ExperimentStatus.RUNNING.value:
            raise ClaimConflictError(
                f"experiment is already being executed: {experiment_id}"
            )
        raise InvalidTransitionError(
            f"experiment cannot be claimed from its current status: {experiment_id}"
        )

    @_wrap_sqlite_errors
    def mark_experiment_completed(
        self, experiment_id: str, *, completed_at: str | None = None
    ) -> ExperimentRecord:
        """Complete an experiment only when its whole matrix is terminal.

        Validation and the status update share one write transaction, so a
        concurrent condition transition cannot slip between the check and the
        commit. No field is mutated before every invariant is satisfied.
        """

        with self._transaction() as conn:
            record = self._get_experiment(conn, experiment_id)
            if record.status is not ExperimentStatus.RUNNING:
                raise InvalidTransitionError(
                    f"only a RUNNING experiment can complete: {experiment_id}"
                )

            counts = conn.execute(
                """
                SELECT
                    COUNT(*) AS planned,
                    SUM(CASE WHEN state IN (?, ?) THEN 1 ELSE 0 END) AS non_terminal
                FROM conditions
                WHERE experiment_id = ?
                """,
                (
                    ConditionState.PENDING.value,
                    ConditionState.RUNNING.value,
                    experiment_id,
                ),
            ).fetchone()
            planned = int(counts["planned"])
            non_terminal = int(counts["non_terminal"] or 0)
            if planned == 0:
                raise InvalidTransitionError(
                    f"cannot complete an experiment without a planned matrix: {experiment_id}"
                )
            if non_terminal:
                raise InvalidTransitionError(
                    f"cannot complete experiment with {non_terminal} non-terminal "
                    f"condition(s): {experiment_id}"
                )

            result = conn.execute(
                """
                UPDATE experiments
                SET status = ?, completed_at = ?
                WHERE experiment_id = ? AND status = ?
                """,
                (
                    ExperimentStatus.COMPLETED.value,
                    completed_at or _utc_now(),
                    experiment_id,
                    ExperimentStatus.RUNNING.value,
                ),
            )
            if result.rowcount != 1:
                raise InvalidTransitionError(
                    f"only a RUNNING experiment can complete: {experiment_id}"
                )
            return self._get_experiment(conn, experiment_id)

    @_wrap_sqlite_errors
    def mark_experiment_failed(
        self,
        experiment_id: str,
        *,
        error: str | None = None,
        completed_at: str | None = None,
    ) -> ExperimentRecord:
        with self._transaction() as conn:
            self._get_experiment(conn, experiment_id)
            result = conn.execute(
                """
                UPDATE experiments
                SET status = ?, error = ?, completed_at = ?
                WHERE experiment_id = ? AND status IN (?, ?)
                """,
                (
                    ExperimentStatus.FAILED.value,
                    _safe_error(error),
                    completed_at or _utc_now(),
                    experiment_id,
                    ExperimentStatus.CREATED.value,
                    ExperimentStatus.RUNNING.value,
                ),
            )
            if result.rowcount != 1:
                raise InvalidTransitionError(
                    f"experiment cannot fail from its current status: {experiment_id}"
                )
            return self._get_experiment(conn, experiment_id)

    @_wrap_sqlite_errors
    def fail_experiment_if_created(
        self,
        experiment_id: str,
        *,
        error: str | None = None,
        completed_at: str | None = None,
    ) -> bool:
        """Fail an experiment only while it is still atomically ``CREATED``.

        The status guard and the update share one write transaction, so another
        caller cannot claim the experiment between an ownership check and this
        cleanup. Returns ``True`` only when this call performed the transition.
        """

        with self._transaction() as conn:
            result = conn.execute(
                """
                UPDATE experiments
                SET status = ?, error = ?, completed_at = ?
                WHERE experiment_id = ? AND status = ?
                """,
                (
                    ExperimentStatus.FAILED.value,
                    _safe_error(error),
                    completed_at or _utc_now(),
                    experiment_id,
                    ExperimentStatus.CREATED.value,
                ),
            )
            return result.rowcount == 1

    @_wrap_sqlite_errors
    def update_experiment_failure(
        self,
        experiment_id: str,
        *,
        error: str | None = None,
        completed_at: str | None = None,
    ) -> ExperimentRecord:
        """Record an experiment-level failure (same semantics as mark_failed)."""

        return self.mark_experiment_failed(
            experiment_id, error=error, completed_at=completed_at
        )

    @_wrap_sqlite_errors
    def start_experiment(
        self,
        experiment_id: str,
        matrix: Sequence[MatrixCondition],
        manifest: ExperimentManifest,
        *,
        started_at: str | None = None,
    ) -> ExperimentRecord:
        """Atomically claim, store the planned matrix and store the manifest."""

        planned = list(matrix)
        for condition in planned:
            if not isinstance(condition, MatrixCondition):
                raise TypeError("matrix must contain MatrixCondition values")
            if condition.experiment_id != experiment_id:
                raise ValueError(
                    f"matrix condition belongs to another experiment: {condition.session_id}"
                )
        if not isinstance(manifest, ExperimentManifest):
            raise TypeError("manifest must be an ExperimentManifest")

        with self._transaction() as conn:
            self._get_experiment(conn, experiment_id)
            claim = conn.execute(
                """
                UPDATE experiments
                SET status = ?, started_at = ?, manifest_json = ?
                WHERE experiment_id = ? AND status = ?
                """,
                (
                    ExperimentStatus.RUNNING.value,
                    started_at or _utc_now(),
                    dump_model(manifest),
                    experiment_id,
                    ExperimentStatus.CREATED.value,
                ),
            )
            if claim.rowcount != 1:
                self._raise_claim_conflict(conn, experiment_id)
            try:
                self._insert_matrix(conn, experiment_id, planned)
            except sqlite3.IntegrityError as exc:
                raise DuplicateConditionError(
                    "matrix contains a duplicate session_id or matrix index"
                ) from exc
            self._refresh_counters(conn, experiment_id)
            return self._get_experiment(conn, experiment_id)

    # -- condition operations --------------------------------------------

    def _insert_matrix(
        self,
        conn: sqlite3.Connection,
        experiment_id: str,
        matrix: Sequence[MatrixCondition],
    ) -> list[ConditionRecord]:
        records: list[ConditionRecord] = []
        for index, planned in enumerate(matrix):
            conn.execute(
                """
                INSERT INTO conditions (
                    experiment_id, matrix_index, session_id, strategy,
                    scenario_id, agent_profile, repetition, state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    experiment_id,
                    index,
                    planned.session_id,
                    planned.strategy.value,
                    planned.scenario_id,
                    planned.agent_profile,
                    planned.repetition,
                    ConditionState.PENDING.value,
                ),
            )
            records.append(self._get_condition(conn, planned.session_id))
        return records

    @_wrap_sqlite_errors
    def insert_matrix(
        self,
        experiment_id: str,
        matrix: Sequence[MatrixCondition],
    ) -> list[ConditionRecord]:
        """Insert a planned matrix for a still-CREATED experiment."""

        planned = list(matrix)
        with self._transaction() as conn:
            record = self._get_experiment(conn, experiment_id)
            if record.status is not ExperimentStatus.CREATED:
                raise InvalidTransitionError(
                    f"matrix can only be inserted for a CREATED experiment: {experiment_id}"
                )
            try:
                records = self._insert_matrix(conn, experiment_id, planned)
            except sqlite3.IntegrityError as exc:
                raise DuplicateConditionError(
                    "matrix contains a duplicate session_id or matrix index"
                ) from exc
            self._refresh_counters(conn, experiment_id)
            return records

    @_wrap_sqlite_errors
    def get_conditions(self, experiment_id: str) -> list[ConditionRecord]:
        with self._connect() as conn:
            self._get_experiment(conn, experiment_id)
            rows = conn.execute(
                """
                SELECT * FROM conditions
                WHERE experiment_id = ?
                ORDER BY matrix_index
                """,
                (experiment_id,),
            ).fetchall()
        return [self._condition_from_row(row) for row in rows]

    @_wrap_sqlite_errors
    def get_condition(self, session_id: str) -> ConditionRecord:
        with self._connect() as conn:
            return self._get_condition(conn, session_id)

    @_wrap_sqlite_errors
    def claim_condition(
        self, session_id: str, *, started_at: str | None = None
    ) -> ConditionRecord:
        with self._transaction() as conn:
            self._get_condition(conn, session_id)
            result = conn.execute(
                """
                UPDATE conditions
                SET state = ?, started_at = ?
                WHERE session_id = ? AND state = ?
                """,
                (
                    ConditionState.RUNNING.value,
                    started_at or _utc_now(),
                    session_id,
                    ConditionState.PENDING.value,
                ),
            )
            if result.rowcount != 1:
                raise ClaimConflictError(
                    f"condition cannot be claimed from its current state: {session_id}"
                )
            condition = self._get_condition(conn, session_id)
            self._refresh_counters(conn, condition.experiment_id)
            return condition

    @_wrap_sqlite_errors
    def complete_condition(
        self,
        session_id: str,
        outcome: ConditionOutcome,
        *,
        completed_at: str | None = None,
    ) -> ConditionRecord:
        if not isinstance(outcome, ConditionOutcome):
            raise TypeError("outcome must be a ConditionOutcome")
        if outcome.session_id != session_id:
            raise ValueError("outcome session_id does not match the target condition")
        with self._transaction() as conn:
            self._get_condition(conn, session_id)
            result = conn.execute(
                """
                UPDATE conditions
                SET state = ?, outcome_json = ?, error = NULL, completed_at = ?
                WHERE session_id = ? AND state = ?
                """,
                (
                    ConditionState.COMPLETED.value,
                    dump_model(outcome),
                    completed_at or _utc_now(),
                    session_id,
                    ConditionState.RUNNING.value,
                ),
            )
            if result.rowcount != 1:
                raise InvalidTransitionError(
                    f"only a RUNNING condition can complete: {session_id}"
                )
            condition = self._get_condition(conn, session_id)
            self._refresh_counters(conn, condition.experiment_id)
            return condition

    @_wrap_sqlite_errors
    def fail_condition(
        self,
        session_id: str,
        error: str,
        *,
        completed_at: str | None = None,
    ) -> ConditionRecord:
        """Persist an execution failure as state plus sanitized error only.

        Unlike :meth:`complete_condition`, this stores no ``outcome_json``.
        Callers still receive the full failed ``ConditionOutcome`` in the
        returned ``ExperimentResult``, but a complete result cannot be rebuilt
        from storage alone when execution failures occurred. This is an
        intentional limitation of the current milestone.
        """
        with self._transaction() as conn:
            self._get_condition(conn, session_id)
            result = conn.execute(
                """
                UPDATE conditions
                SET state = ?, error = ?, completed_at = ?
                WHERE session_id = ? AND state = ?
                """,
                (
                    ConditionState.EXECUTION_FAILED.value,
                    _safe_error(error),
                    completed_at or _utc_now(),
                    session_id,
                    ConditionState.RUNNING.value,
                ),
            )
            if result.rowcount != 1:
                raise InvalidTransitionError(
                    f"only a RUNNING condition can fail execution: {session_id}"
                )
            condition = self._get_condition(conn, session_id)
            self._refresh_counters(conn, condition.experiment_id)
            return condition

    # -- aggregate operations --------------------------------------------

    @_wrap_sqlite_errors
    def store_aggregate(
        self,
        experiment_id: str,
        aggregate: StrategyAggregate,
        *,
        computed_at: str | None = None,
    ) -> AggregateRecord:
        """Store one strategy aggregate in its own transaction.

        Aggregates are stored individually, so a failure partway through an
        experiment can leave partial rows. Consumers must not treat stored
        aggregates as final unless the experiment status is ``COMPLETED``;
        retrieval must expose that completeness explicitly.
        """
        if not isinstance(aggregate, StrategyAggregate):
            raise TypeError("aggregate must be a StrategyAggregate")
        strategy = aggregate.strategy.value
        try:
            with self._connect() as conn:
                self._get_experiment(conn, experiment_id)
                conn.execute(
                    """
                    INSERT INTO aggregates (
                        experiment_id, strategy, aggregate_json, computed_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        experiment_id,
                        strategy,
                        dump_model(aggregate),
                        computed_at or _utc_now(),
                    ),
                )
                row = conn.execute(
                    """
                    SELECT * FROM aggregates
                    WHERE experiment_id = ? AND strategy = ?
                    """,
                    (experiment_id, strategy),
                ).fetchone()
                assert row is not None
                return self._aggregate_from_row(row)
        except sqlite3.IntegrityError as exc:
            raise DuplicateAggregateError(experiment_id, strategy) from exc

    @_wrap_sqlite_errors
    def get_aggregates(self, experiment_id: str) -> list[AggregateRecord]:
        with self._connect() as conn:
            self._get_experiment(conn, experiment_id)
            rows = conn.execute(
                """
                SELECT * FROM aggregates
                WHERE experiment_id = ?
                ORDER BY strategy
                """,
                (experiment_id,),
            ).fetchall()
        return [self._aggregate_from_row(row) for row in rows]

    @_wrap_sqlite_errors
    def get_aggregate(
        self, experiment_id: str, strategy: EnforcementStrategy | str
    ) -> AggregateRecord:
        strategy_value = strategy.value if hasattr(strategy, "value") else str(strategy)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM aggregates
                WHERE experiment_id = ? AND strategy = ?
                """,
                (experiment_id, strategy_value),
            ).fetchone()
        if row is None:
            raise PersistenceError(
                f"aggregate not found: {experiment_id}/{strategy_value}"
            )
        return self._aggregate_from_row(row)

    # -- assignment operations ---------------------------------------------

    @_wrap_sqlite_errors
    def get_assignment(self, experiment_id: str) -> FlagAssignment | None:
        """Return the stored assignment for an experiment, or ``None`` if none.

        The stored JSON is validated against :class:`FlagAssignment` on read;
        corrupted data raises :class:`PersistenceError`.
        """
        with self._connect() as conn:
            self._get_experiment(conn, experiment_id)
            row = conn.execute(
                "SELECT assignment_json FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
        if row is None:
            raise MissingExperimentError(experiment_id)
        if row["assignment_json"] is None:
            return None
        try:
            return load_model(row["assignment_json"], FlagAssignment)
        except (ValidationError, InvalidAssignmentError) as exc:
            raise PersistenceError("invalid assignment JSON") from exc

    @_wrap_sqlite_errors
    def store_assignment(
        self,
        experiment_id: str,
        assignment: FlagAssignment,
    ) -> FlagAssignment:
        """Atomically store an assignment for an experiment.

        The assignment is write-once/immutable:

        - If no assignment exists, it is stored and returned.
        - If an identical assignment already exists, it is returned unchanged.
        - If a different assignment already exists, :class:`DuplicateAssignmentError`
          is raised.
        - The experiment lifecycle status is not altered.

        Persistence is independent of the experiment lifecycle state: no status,
        condition counter or aggregate is touched by this method.
        """
        if not isinstance(assignment, FlagAssignment):
            raise TypeError("assignment must be a FlagAssignment")
        with self._transaction() as conn:
            self._get_experiment(conn, experiment_id)
            row = conn.execute(
                "SELECT assignment_json FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            existing_json = row["assignment_json"] if row else None
            if existing_json is not None:
                try:
                    existing = load_model(existing_json, FlagAssignment)
                except (ValidationError, InvalidAssignmentError) as exc:
                    raise PersistenceError("invalid assignment JSON") from exc
                if existing.fingerprint == assignment.fingerprint:
                    return existing
                raise DuplicateAssignmentError(experiment_id)
            conn.execute(
                """
                UPDATE experiments
                SET assignment_json = ?
                WHERE experiment_id = ?
                """,
                (dump_model(assignment), experiment_id),
            )
            return assignment
