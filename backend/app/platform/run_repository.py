"""Repository for asynchronous batch runs and their persisted slots.

Each operation owns a short SQLModel transaction. Atomic conditional updates
prevent the same assignment from being executed twice, including across
processes sharing a SQLite file.
"""

from __future__ import annotations

from typing import Any, Sequence

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session as SQLSession
from sqlmodel import select, update

from ..schemas import SourceTag
from .models import (
    ExperimentRun,
    ExperimentRunStatus,
    RunSession,
    RunSessionStatus,
    utc_now,
)

__all__ = ["BatchRunRepository", "ClaimConflictError"]


class ClaimConflictError(RuntimeError):
    """The slot was already claimed or completed by another worker."""


class BatchRunRepository:
    """CRUD and atomic state transitions for Phase 2 batch executions."""

    def __init__(self, db: SQLSession) -> None:
        self._db = db

    def add_run(
        self,
        *,
        experiment_id: str,
        run_type: str,
        execution_mode: str,
        seed: int,
        config_json: str,
        assignment_fingerprint: str,
        total_count: int,
        source: SourceTag = SourceTag.EXPERIMENT,
    ) -> ExperimentRun:
        record = ExperimentRun(
            experiment_id=experiment_id,
            source=SourceTag(source),
            run_type=run_type,
            execution_mode=execution_mode,
            seed=seed,
            config_json=config_json,
            assignment_fingerprint=assignment_fingerprint,
            total_count=total_count,
            pending_count=total_count,
        )
        self._db.add(record)
        self._db.commit()
        self._db.refresh(record)
        return record

    def get_run(self, run_id: str) -> ExperimentRun | None:
        return self._db.get(ExperimentRun, run_id)

    def list_runs(self, *, experiment_id: str | None = None) -> Sequence[ExperimentRun]:
        statement = select(ExperimentRun)
        if experiment_id is not None:
            statement = statement.where(ExperimentRun.experiment_id == experiment_id)
        return self._db.exec(statement.order_by(ExperimentRun.created_at)).all()

    def update_run(self, run: ExperimentRun, **fields: Any) -> ExperimentRun:
        for name, value in fields.items():
            setattr(run, name, value)
        self._db.add(run)
        self._db.commit()
        self._db.refresh(run)
        return run

    def start_run(self, run_id: str) -> ExperimentRun | None:
        run = self.get_run(run_id)
        if run is None or run.status is not ExperimentRunStatus.PENDING:
            return None
        return self.update_run(
            run, status=ExperimentRunStatus.RUNNING, started_at=utc_now()
        )

    def finish_run(
        self, run_id: str, status: ExperimentRunStatus, *, error: str | None = None
    ) -> ExperimentRun | None:
        run = self.get_run(run_id)
        if run is None or run.status in (
            ExperimentRunStatus.COMPLETED,
            ExperimentRunStatus.CANCELLED,
            ExperimentRunStatus.FAILED,
        ):
            return run
        return self.update_run(
            run, status=status, completed_at=utc_now(), error=error
        )

    def add_sessions(self, rows: Sequence[RunSession]) -> None:
        try:
            for row in rows:
                self._db.add(row)
            self._db.commit()
        except IntegrityError as exc:
            self._db.rollback()
            raise ClaimConflictError("duplicate session insertion") from exc

    def list_sessions(self, run_id: str) -> Sequence[RunSession]:
        statement = (
            select(RunSession)
            .where(RunSession.run_id == run_id)
            .order_by(RunSession.index)
        )
        return self._db.exec(statement).all()

    def pending_sessions(self, run_id: str) -> Sequence[RunSession]:
        statement = (
            select(RunSession)
            .where(RunSession.run_id == run_id)
            .where(
                RunSession.status.in_(
                    [RunSessionStatus.PENDING, RunSessionStatus.RUNNING]
                )
            )
            .order_by(RunSession.index)
        )
        return self._db.exec(statement).all()

    def reset_running(self, run_id: str) -> int:
        """Requeue stale RUNNING slots before a resume (never touches terminal)."""

        statement = (
            update(RunSession)
            .where(RunSession.run_id == run_id)
            .where(RunSession.status == RunSessionStatus.RUNNING)
            .values(status=RunSessionStatus.PENDING, platform_session_id=None)
        )
        result = self._db.exec(statement)
        self._db.commit()
        return result.rowcount or 0

    def reset_failed(self, run_id: str) -> int:
        """Requeue failed slots for a resume without creating duplicate sessions."""

        statement = (
            update(RunSession)
            .where(RunSession.run_id == run_id)
            .where(RunSession.status == RunSessionStatus.FAILED)
            .values(status=RunSessionStatus.PENDING)
        )
        result = self._db.exec(statement)
        self._db.commit()
        return result.rowcount or 0

    def claim(self, run_id: str, assignment_id: str, platform_session_id: str) -> bool:
        """Atomically claim one pending slot and bind its platform session."""

        statement = (
            update(RunSession)
            .where(RunSession.run_id == run_id)
            .where(RunSession.assignment_id == assignment_id)
            .where(RunSession.status == RunSessionStatus.PENDING)
            .values(
                status=RunSessionStatus.RUNNING,
                platform_session_id=platform_session_id,
            )
        )
        result = self._db.exec(statement)
        self._db.commit()
        return result.rowcount == 1

    def complete(
        self, run_id: str, assignment_id: str, *, result_json: str
    ) -> None:
        self._transition(
            run_id,
            assignment_id,
            RunSessionStatus.COMPLETED,
            result_json=result_json,
        )

    def fail(
        self, run_id: str, assignment_id: str, *, error: str, result_json: str | None = None
    ) -> None:
        self._transition(
            run_id,
            assignment_id,
            RunSessionStatus.FAILED,
            error=error,
            result_json=result_json,
        )

    def _transition(
        self,
        run_id: str,
        assignment_id: str,
        status: RunSessionStatus,
        *,
        result_json: str | None = None,
        error: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"status": status, "completed_at": utc_now()}
        if result_json is not None:
            values["result_json"] = result_json
        if error is not None:
            values["error"] = error
        statement = (
            update(RunSession)
            .where(RunSession.run_id == run_id)
            .where(RunSession.assignment_id == assignment_id)
            .where(RunSession.status == RunSessionStatus.RUNNING)
            .values(**values)
        )
        self._db.exec(statement)
        self._db.commit()

    def refresh_counts(self, run_id: str) -> ExperimentRun | None:
        run = self.get_run(run_id)
        if run is None:
            return None
        rows = self.list_sessions(run_id)
        counts = {
            status: sum(1 for row in rows if row.status is status)
            for status in RunSessionStatus
        }
        return self.update_run(
            run,
            completed_count=counts[RunSessionStatus.COMPLETED],
            failed_count=counts[RunSessionStatus.FAILED],
            pending_count=counts[RunSessionStatus.PENDING]
            + counts[RunSessionStatus.RUNNING],
        )
