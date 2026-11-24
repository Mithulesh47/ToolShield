"""Experiment lifecycle orchestration over the runner and persistence layer.

Persistence limitations (intentional for this milestone):

* Aggregates are stored one strategy at a time. A persistence failure partway
  through aggregate storage can leave partial aggregate rows. Such rows must
  not be presented as final results unless the experiment status is
  ``COMPLETED``; Task 13.3 retrieval must check status and expose completeness.
* A full ``ConditionOutcome`` for an execution-failed condition is returned to
  the caller, but ``ExperimentRepository.fail_condition()`` persists only the
  condition state and sanitized error, not the full outcome JSON. A complete
  ``ExperimentResult`` therefore cannot always be reconstructed from persisted
  records when execution failures occurred. This is not a task-failure versus
  execution-failure semantic defect.
* Failure marking is best-effort: if the persistence backend is unavailable,
  ``mark_experiment_failed()`` can itself fail and the experiment may remain
  ``RUNNING``. Startup reconciliation is deferred to a later task.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from ..experiment.models import (
    ConditionOutcome,
    ConditionStatus,
    ExperimentConfig,
    ExperimentResult,
)
from ..experiment.runner import ExperimentRunner
from ..persistence.models import ExperimentRecord, ExperimentStatus
from ..persistence.repository import (
    ClaimConflictError,
    ExperimentRepository,
    InvalidTransitionError,
)

__all__ = [
    "ExperimentExecutionError",
    "ExperimentService",
    "ExperimentServiceError",
    "InvalidExperimentStateError",
]


class ExperimentServiceError(Exception):
    """Base class for service-level failures."""


class InvalidExperimentStateError(ExperimentServiceError):
    """The stored experiment is not eligible for the requested operation."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)


class ExperimentExecutionError(ExperimentServiceError):
    """Execution, persistence or aggregation failed during a run.

    The original exception is retained as ``__cause__``; the message is a
    bounded, normalized description that never includes raw result payloads.
    """

    def __init__(self, detail: str) -> None:
        super().__init__(detail)


T = TypeVar("T")


def _describe_error(error: BaseException) -> str:
    """Build a bounded, single-line description without payload values."""

    message = " ".join(str(error).split())[:1000] or "unknown error"
    return f"{type(error).__name__}: {message}"


class ExperimentService:
    """Create and execute persisted experiments using explicit dependencies."""

    def __init__(
        self, runner: ExperimentRunner, repository: ExperimentRepository
    ) -> None:
        self._runner = runner
        self._repository = repository

    @property
    def runner(self) -> ExperimentRunner:
        return self._runner

    @property
    def repository(self) -> ExperimentRepository:
        return self._repository

    def create_experiment(
        self, config: ExperimentConfig | Mapping[str, Any]
    ) -> ExperimentRecord:
        """Validate and persist a new experiment without executing it."""

        validated = (
            config
            if isinstance(config, ExperimentConfig)
            else ExperimentConfig.model_validate(config)
        )
        return self._repository.create_experiment(validated)

    def get_experiment(self, experiment_id: str) -> ExperimentRecord:
        return self._repository.get_experiment(experiment_id)

    def run_experiment(self, experiment_id: str) -> ExperimentResult:
        """Execute a CREATED experiment once, persisting progress incrementally."""

        record = self._repository.get_experiment(experiment_id)
        if record.status is not ExperimentStatus.CREATED:
            raise InvalidExperimentStateError(
                f"experiment {experiment_id} is {record.status.value}; "
                "only a CREATED experiment can be run"
            )

        prepared = self._runner.prepare(record.config)
        try:
            self._repository.start_experiment(
                experiment_id, prepared.matrix, prepared.manifest
            )
        except (ClaimConflictError, InvalidTransitionError):
            # Another execution owns this experiment, or it reached a terminal
            # state; do not fail or mutate that record.
            raise
        except Exception as exc:
            # Cleanup is conditional on the experiment still being CREATED and
            # runs in one atomic transaction. A concurrent claim that happens
            # after this failure cannot be turned into a FAILED experiment.
            self._cleanup_failed_start(experiment_id, exc)
            raise ExperimentExecutionError(
                f"failed to start experiment: {_describe_error(exc)}"
            ) from exc

        outcomes: list[ConditionOutcome] = []
        for planned in prepared.matrix:
            session_id = planned.session_id
            self._guarded(
                experiment_id,
                "condition claim failed",
                lambda session_id=session_id: self._repository.claim_condition(
                    session_id
                ),
            )
            outcome = self._guarded(
                experiment_id,
                "condition execution failed",
                lambda planned=planned: self._runner.run_condition(prepared, planned),
            )
            if outcome.status is ConditionStatus.EXECUTION_FAILED:
                self._guarded(
                    experiment_id,
                    "condition failure persistence failed",
                    lambda session_id=session_id, outcome=outcome: self
                    ._repository.fail_condition(
                        session_id, outcome.error or "execution_failed"
                    ),
                )
            else:
                self._guarded(
                    experiment_id,
                    "condition outcome persistence failed",
                    lambda session_id=session_id, outcome=outcome: self
                    ._repository.complete_condition(session_id, outcome),
                )
            outcomes.append(outcome)

        result = self._guarded(
            experiment_id,
            "result assembly failed",
            lambda: self._runner.assemble_result(prepared, outcomes),
        )
        self._guarded(
            experiment_id,
            "aggregate persistence failed",
            lambda: [
                self._repository.store_aggregate(experiment_id, aggregate)
                for aggregate in result.strategy_results
            ],
        )
        self._guarded(
            experiment_id,
            "experiment completion failed",
            lambda: self._repository.mark_experiment_completed(experiment_id),
        )
        return result

    def _cleanup_failed_start(self, experiment_id: str, error: BaseException) -> None:
        """Best-effort, ownership-safe cleanup after a failed start attempt.

        The repository primitive rejects the transition unless the persisted
        status is still CREATED at update time; no separate status read can be
        raced by another claimant. Errors here never mask the original error.
        """

        try:
            self._repository.fail_experiment_if_created(
                experiment_id, error=_describe_error(error)
            )
        except Exception:
            pass

    def _guarded(
        self, experiment_id: str, description: str, operation: Callable[[], T]
    ) -> T:
        """Run one orchestration step, failing the experiment on error."""

        try:
            return operation()
        except Exception as exc:
            self._fail_experiment(experiment_id, exc)
            raise ExperimentExecutionError(
                f"{description}: {_describe_error(exc)}"
            ) from exc

    def _fail_experiment(self, experiment_id: str, error: BaseException) -> None:
        """Best-effort failure marking that never masks the original error."""

        try:
            self._repository.mark_experiment_failed(
                experiment_id, error=_describe_error(error)
            )
        except Exception:
            pass
