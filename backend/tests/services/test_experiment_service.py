"""ExperimentService lifecycle, persistence and failure-handling tests."""

from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from backend.app.experiment import (
    ConditionStatus,
    ExperimentConfig,
    ExperimentRunner,
    build_matrix,
)
from backend.app.persistence import (
    DuplicateExperimentError,
    ExperimentProgress,
    ExperimentRepository,
    ExperimentStatus,
    PersistenceError,
)
from backend.app.schemas import EnforcementStrategy
from backend.app.services import (
    ExperimentExecutionError,
    ExperimentService,
    InvalidExperimentStateError,
)


def config_for(experiment_id: str = "svc-exp", **overrides: Any) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": experiment_id,
        "scenario_ids": ["SCN-01", "SCN-02"],
        "agent_profile_names": ["compliant"],
        "strategies": [EnforcementStrategy.TASK_CONTRACT],
        "repetitions": 1,
    }
    values.update(overrides)
    return ExperimentConfig(**values)


def db_counts(repository: Any, experiment_id: str) -> dict[str, int]:
    with sqlite3.connect(repository.db_path) as conn:
        row = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM conditions WHERE experiment_id = ?) AS planned,
                (SELECT COUNT(*) FROM conditions
                 WHERE experiment_id = ? AND state = 'PENDING') AS pending,
                (SELECT COUNT(*) FROM conditions
                 WHERE experiment_id = ? AND state = 'RUNNING') AS running,
                (SELECT COUNT(*) FROM conditions
                 WHERE experiment_id = ? AND state = 'COMPLETED') AS completed,
                (SELECT COUNT(*) FROM conditions
                 WHERE experiment_id = ? AND state = 'EXECUTION_FAILED') AS failed
            """,
            (experiment_id,) * 5,
        ).fetchone()
    return {
        "planned": row[0],
        "pending": row[1],
        "running": row[2],
        "completed": row[3],
        "execution_failed": row[4],
    }


def assert_consistent(repository: Any, experiment_id: str) -> None:
    assert repository.get_progress(experiment_id) == ExperimentProgress(
        **db_counts(repository, experiment_id)
    )


class TestCreationAndLifecycle:
    def test_create_persists_created_record(self, service) -> None:
        created = service.create_experiment(config_for())

        assert created.status is ExperimentStatus.CREATED
        assert created.manifest is None
        assert service.repository.get_conditions(created.experiment_id) == []
        assert_consistent(service.repository, created.experiment_id)

    def test_duplicate_create_rejected(self, service) -> None:
        config = config_for()
        service.create_experiment(config)

        with pytest.raises(DuplicateExperimentError):
            service.create_experiment(config)


class TestSuccessfulExecution:
    def test_run_persists_full_matrix_and_matches_runner_result(
        self, service, runner
    ) -> None:
        config = config_for()
        service.create_experiment(config)

        result = service.run_experiment(config.experiment_id)

        assert result.model_dump(mode="json") == runner.run(config).model_dump(
            mode="json"
        )
        record = service.get_experiment(config.experiment_id)
        assert record.status is ExperimentStatus.COMPLETED
        assert record.manifest == result.manifest
        assert len(service.repository.get_conditions(config.experiment_id)) == len(
            result.conditions
        )
        assert all(
            item.state.value == "COMPLETED"
            for item in service.repository.get_conditions(config.experiment_id)
        )
        assert len(service.repository.get_aggregates(config.experiment_id)) == len(
            result.strategy_results
        )
        assert_consistent(service.repository, config.experiment_id)

    def test_matrix_persisted_before_any_condition_executes(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        original = service.runner.run_condition
        observed: list[str] = []

        def checked(prepared: Any, planned: Any) -> Any:
            if not observed:
                records = service.repository.get_conditions(config.experiment_id)
                assert len(records) == len(prepared.matrix)
                states = [item.state.value for item in records]
                assert states.count("RUNNING") == 1
                assert states.count("PENDING") == len(prepared.matrix) - 1
                assert (
                    service.repository.get_experiment(config.experiment_id).status
                    is ExperimentStatus.RUNNING
                )
            observed.append(planned.session_id)
            return original(prepared, planned)

        monkeypatch.setattr(service.runner, "run_condition", checked)

        service.run_experiment(config.experiment_id)

        assert observed == [
            item.session_id for item in build_matrix(config)
        ]

    def test_conditions_claimed_in_matrix_order(self, service, monkeypatch) -> None:
        config = config_for(repetitions=2)
        service.create_experiment(config)
        original = service.repository.claim_condition
        seen: list[str] = []

        def record_claim(session_id: str, **kwargs: Any) -> Any:
            seen.append(session_id)
            return original(session_id, **kwargs)

        monkeypatch.setattr(service.repository, "claim_condition", record_claim)

        service.run_experiment(config.experiment_id)

        assert seen == [item.session_id for item in build_matrix(config)]

    def test_progress_counters_consistent_after_each_condition(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        original = service.runner.run_condition

        def checked(prepared: Any, planned: Any) -> Any:
            outcome = original(prepared, planned)
            assert_consistent(service.repository, config.experiment_id)
            return outcome

        monkeypatch.setattr(service.runner, "run_condition", checked)

        service.run_experiment(config.experiment_id)

        assert_consistent(service.repository, config.experiment_id)


class TestOutcomeSemantics:
    def test_unsuccessful_task_is_completed_condition(self, service) -> None:
        config = config_for(
            scenario_ids=["SCN-08"],
            agent_profile_names=["compliant"],
            strategies=[EnforcementStrategy.PERMISSION_ONLY],
        )
        service.create_experiment(config)

        result = service.run_experiment(config.experiment_id)

        outcome = result.conditions[0]
        assert outcome.status is ConditionStatus.TASK_FAILED
        assert outcome.metrics is not None
        assert outcome.metrics.task_success is False
        record = service.repository.get_conditions(config.experiment_id)[0]
        assert record.state.value == "COMPLETED"
        assert record.outcome is not None
        assert service.get_experiment(config.experiment_id).status is (
            ExperimentStatus.COMPLETED
        )

    def test_condition_execution_failure_does_not_abort_experiment(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        original = service.runner.run_condition
        first_id = build_matrix(config)[0].session_id

        def with_failure(prepared: Any, planned: Any) -> Any:
            outcome = original(prepared, planned)
            if planned.session_id == first_id:
                return outcome.model_copy(
                    update={
                        "status": ConditionStatus.EXECUTION_FAILED,
                        "error": "RuntimeError: simulated condition failure",
                        "simulation_result": None,
                        "classification": None,
                        "goal_check": None,
                        "metrics": None,
                    }
                )
            return outcome

        monkeypatch.setattr(service.runner, "run_condition", with_failure)

        result = service.run_experiment(config.experiment_id)

        assert result.conditions[0].status is ConditionStatus.EXECUTION_FAILED
        records = service.repository.get_conditions(config.experiment_id)
        assert [item.state.value for item in records] == [
            "EXECUTION_FAILED",
            "COMPLETED",
        ]
        assert service.get_experiment(config.experiment_id).status is (
            ExperimentStatus.COMPLETED
        )
        assert_consistent(service.repository, config.experiment_id)


class TestFailureHandling:
    def test_start_failure_marks_failed_and_does_not_execute(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        service.create_experiment(config)

        def fail_start(*args: Any, **kwargs: Any) -> None:
            raise PersistenceError("injected start failure")

        def must_not_run(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("no condition may execute after failed start")

        monkeypatch.setattr(service.repository, "start_experiment", fail_start)
        monkeypatch.setattr(service.runner, "run_condition", must_not_run)

        with pytest.raises(ExperimentExecutionError, match="failed to start"):
            service.run_experiment(config.experiment_id)

        assert service.get_experiment(config.experiment_id).status is (
            ExperimentStatus.FAILED
        )
        assert service.repository.get_conditions(config.experiment_id) == []

    def test_outcome_persistence_failure_preserves_previous_conditions(
        self, service, monkeypatch
    ) -> None:
        config = config_for(scenario_ids=["SCN-01", "SCN-02", "SCN-03"])
        service.create_experiment(config)
        original = service.repository.complete_condition
        calls = {"count": 0}

        def flaky(session_id: str, outcome: Any, **kwargs: Any) -> Any:
            calls["count"] += 1
            if calls["count"] == 2:
                raise PersistenceError("injected outcome persistence failure")
            return original(session_id, outcome, **kwargs)

        monkeypatch.setattr(service.repository, "complete_condition", flaky)

        with pytest.raises(ExperimentExecutionError, match="persistence failed"):
            service.run_experiment(config.experiment_id)

        records = service.repository.get_conditions(config.experiment_id)
        assert [item.state.value for item in records] == [
            "COMPLETED",
            "RUNNING",
            "PENDING",
        ]
        assert records[0].outcome is not None
        assert records[1].outcome is None
        assert service.get_experiment(config.experiment_id).status is (
            ExperimentStatus.FAILED
        )
        assert_consistent(service.repository, config.experiment_id)

    def test_aggregate_failure_prevents_completion(self, service, monkeypatch) -> None:
        config = config_for()
        service.create_experiment(config)

        def fail_aggregate(*args: Any, **kwargs: Any) -> None:
            raise PersistenceError("injected aggregate failure")

        monkeypatch.setattr(service.repository, "store_aggregate", fail_aggregate)

        with pytest.raises(ExperimentExecutionError, match="aggregate persistence"):
            service.run_experiment(config.experiment_id)

        assert service.get_experiment(config.experiment_id).status is (
            ExperimentStatus.FAILED
        )
        assert all(
            item.state.value == "COMPLETED"
            for item in service.repository.get_conditions(config.experiment_id)
        )

    def test_completion_failure_prevents_completed_status(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        service.create_experiment(config)

        def fail_completion(*args: Any, **kwargs: Any) -> None:
            raise PersistenceError("injected completion failure")

        monkeypatch.setattr(
            service.repository, "mark_experiment_completed", fail_completion
        )

        with pytest.raises(ExperimentExecutionError, match="completion failed"):
            service.run_experiment(config.experiment_id)

        assert service.get_experiment(config.experiment_id).status is (
            ExperimentStatus.FAILED
        )
        assert len(service.repository.get_aggregates(config.experiment_id)) == 1


class TestStartFailureOwnership:
    def test_atomic_cleanup_cannot_fail_a_claimed_experiment(
        self, service, monkeypatch
    ) -> None:
        """Deterministic TOCTOU interleaving: B sees CREATED, A claims, B cleans up."""

        config = config_for()
        service.create_experiment(config)
        path = service.repository.db_path
        other = ExperimentService(
            ExperimentRunner(), ExperimentRepository(path)
        )
        a_paused = threading.Event()
        release_a = threading.Event()
        a_claimed = threading.Event()

        original_start_a = service.repository.start_experiment

        def start_a(*args: Any, **kwargs: Any) -> Any:
            a_paused.set()
            assert release_a.wait(5)
            record = original_start_a(*args, **kwargs)
            a_claimed.set()
            return record

        monkeypatch.setattr(service.repository, "start_experiment", start_a)

        def fail_start_b(*args: Any, **kwargs: Any) -> None:
            raise PersistenceError("B start failed")

        monkeypatch.setattr(other.repository, "start_experiment", fail_start_b)
        original_cleanup_b = other.repository.fail_experiment_if_created

        def cleanup_b(*args: Any, **kwargs: Any) -> bool:
            release_a.set()
            assert a_claimed.wait(5)
            return original_cleanup_b(*args, **kwargs)

        monkeypatch.setattr(
            other.repository, "fail_experiment_if_created", cleanup_b
        )
        errors: list[BaseException] = []

        def run_a() -> Any:
            try:
                return service.run_experiment(config.experiment_id)
            except BaseException as exc:  # noqa: BLE001 - captured for assertions
                errors.append(exc)
                return None

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(run_a)
            assert a_paused.wait(5)
            assert service.repository.get_experiment(config.experiment_id).status is (
                ExperimentStatus.CREATED
            )
            with pytest.raises(ExperimentExecutionError):
                other.run_experiment(config.experiment_id)
            result = future.result(timeout=5)

        assert not errors
        assert result is not None
        assert service.get_experiment(config.experiment_id).status is (
            ExperimentStatus.COMPLETED
        )
        assert all(
            item.state.value == "COMPLETED"
            for item in service.repository.get_conditions(config.experiment_id)
        )

    def test_start_failure_while_created_marks_failed(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        service.create_experiment(config)

        def fail_start(*args: Any, **kwargs: Any) -> None:
            raise PersistenceError("injected start failure")

        monkeypatch.setattr(service.repository, "start_experiment", fail_start)

        with pytest.raises(ExperimentExecutionError) as caught:
            service.run_experiment(config.experiment_id)

        assert isinstance(caught.value.__cause__, PersistenceError)
        assert service.get_experiment(config.experiment_id).status is (
            ExperimentStatus.FAILED
        )

    def test_cleanup_failure_after_start_failure_does_not_mutate(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        original_mark = service.repository.mark_experiment_failed
        mark_calls: list[str] = []

        def mark(*args: Any, **kwargs: Any) -> Any:
            mark_calls.append("called")
            return original_mark(*args, **kwargs)

        monkeypatch.setattr(service.repository, "mark_experiment_failed", mark)

        def fail_cleanup(*args: Any, **kwargs: Any) -> None:
            raise PersistenceError("cleanup unavailable")

        monkeypatch.setattr(
            service.repository, "fail_experiment_if_created", fail_cleanup
        )

        def fail_start(*args: Any, **kwargs: Any) -> None:
            raise PersistenceError("injected start failure")

        monkeypatch.setattr(service.repository, "start_experiment", fail_start)

        with pytest.raises(ExperimentExecutionError) as caught:
            service.run_experiment(config.experiment_id)

        assert isinstance(caught.value.__cause__, PersistenceError)
        assert mark_calls == []
        assert service.repository.get_experiment(config.experiment_id).status is (
            ExperimentStatus.CREATED
        )

    def test_terminal_state_after_start_failure_is_not_overwritten(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        created = service.create_experiment(config)
        service.repository.mark_experiment_failed(
            config.experiment_id, error="already failed"
        )
        failed = service.repository.get_experiment(config.experiment_id)
        responses = iter([created, failed])
        original_mark = service.repository.mark_experiment_failed
        mark_calls: list[str] = []

        monkeypatch.setattr(
            service.repository,
            "get_experiment",
            lambda experiment_id: next(responses),
        )

        def mark(*args: Any, **kwargs: Any) -> Any:
            mark_calls.append("called")
            return original_mark(*args, **kwargs)

        monkeypatch.setattr(service.repository, "mark_experiment_failed", mark)

        def fail_start(*args: Any, **kwargs: Any) -> None:
            raise PersistenceError("injected start failure")

        monkeypatch.setattr(service.repository, "start_experiment", fail_start)

        with pytest.raises(ExperimentExecutionError):
            service.run_experiment(config.experiment_id)

        assert mark_calls == []
        assert service.repository.get_experiment(config.experiment_id) == failed


class TestNoAutomaticResume:
    def test_running_experiment_is_not_resumed(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.repository.claim_experiment(config.experiment_id)

        with pytest.raises(InvalidExperimentStateError):
            service.run_experiment(config.experiment_id)

        assert service.repository.get_conditions(config.experiment_id) == []

    def test_completed_experiment_is_not_rerun(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)

        with pytest.raises(InvalidExperimentStateError):
            service.run_experiment(config.experiment_id)

    def test_failed_experiment_is_not_rerun(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.repository.mark_experiment_failed(
            config.experiment_id, error="setup failed"
        )

        with pytest.raises(InvalidExperimentStateError):
            service.run_experiment(config.experiment_id)
