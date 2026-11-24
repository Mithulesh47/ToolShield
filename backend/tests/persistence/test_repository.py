"""SQLite persistence core and atomic repository primitive tests."""

from __future__ import annotations

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from backend.app.experiment import (
    ConditionOutcome,
    ExperimentConfig,
    ExperimentManifest,
    ExperimentRunner,
    MatrixCondition,
    StrategyAggregate,
    build_matrix,
)
from backend.app.persistence import (
    SCHEMA_VERSION,
    ClaimConflictError,
    DuplicateAggregateError,
    DuplicateConditionError,
    DuplicateExperimentError,
    ExperimentProgress,
    ExperimentRepository,
    ExperimentStatus,
    InvalidTransitionError,
    MissingConditionError,
    MissingExperimentError,
    PersistenceError,
    SchemaVersionError,
    dump_model,
    load_model,
)
from backend.app.schemas import EnforcementStrategy


def config_for(experiment_id: str = "exp-1", **overrides: object) -> ExperimentConfig:
    values: dict[str, object] = {
        "experiment_id": experiment_id,
        "scenario_ids": ["SCN-01"],
        "agent_profile_names": ["compliant"],
        "strategies": [EnforcementStrategy.TASK_CONTRACT],
        "repetitions": 1,
    }
    values.update(overrides)
    return ExperimentConfig(**values)


@pytest.fixture(scope="module")
def sample() -> SimpleNamespace:
    """Real domain objects produced by the committed experiment runner."""

    config = config_for()
    result = ExperimentRunner().run(config)
    return SimpleNamespace(
        config=config,
        matrix=build_matrix(config),
        manifest=result.manifest,
        condition=result.conditions[0],
        aggregate=result.strategy_results[0],
    )


@pytest.fixture(scope="module")
def sample_pair() -> SimpleNamespace:
    """Two conditions, used to exercise mixed terminal/non-terminal states."""

    config = config_for(
        "exp-pair", scenario_ids=["SCN-01", "SCN-02"]
    )
    result = ExperimentRunner().run(config)
    return SimpleNamespace(
        config=config,
        matrix=build_matrix(config),
        manifest=result.manifest,
        outcomes={item.session_id: item for item in result.conditions},
    )


@pytest.fixture()
def repo(tmp_path) -> ExperimentRepository:
    return ExperimentRepository(tmp_path / "experiments.sqlite3")


def started_repo(repo: ExperimentRepository, sample: SimpleNamespace) -> ExperimentRepository:
    repo.create_experiment(sample.config)
    repo.start_experiment(
        sample.config.experiment_id, sample.matrix, sample.manifest
    )
    return repo


def db_counts(repo: ExperimentRepository, experiment_id: str) -> dict[str, int]:
    with sqlite3.connect(repo.db_path) as conn:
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


def assert_counters_match(repo: ExperimentRepository, experiment_id: str) -> None:
    assert repo.get_progress(experiment_id) == ExperimentProgress(
        **db_counts(repo, experiment_id)
    )


class TestExperimentCrud:
    def test_create_and_get_experiment(self, repo, sample) -> None:
        created = repo.create_experiment(sample.config)

        assert created.experiment_id == "exp-1"
        assert created.status is ExperimentStatus.CREATED
        assert created.config == sample.config
        assert created.manifest is None
        assert created.error is None
        assert created.completed_at is None
        assert created.schema_version == str(SCHEMA_VERSION)
        assert repo.get_experiment("exp-1") == created

    def test_config_round_trip(self, repo, sample) -> None:
        record = repo.create_experiment(sample.config)

        assert load_model(record.config_json, ExperimentConfig) == sample.config
        assert record.config.strategies == sample.config.strategies

    def test_duplicate_experiment_is_rejected(self, repo, sample) -> None:
        repo.create_experiment(sample.config)

        with pytest.raises(DuplicateExperimentError):
            repo.create_experiment(sample.config)

        assert repo.get_experiment("exp-1").status is ExperimentStatus.CREATED

    def test_missing_experiment_raises(self, repo) -> None:
        with pytest.raises(MissingExperimentError):
            repo.get_experiment("does-not-exist")

    def test_list_experiments_and_filters(self, repo) -> None:
        repo.create_experiment(config_for("exp-a"))
        repo.create_experiment(config_for("exp-b"))
        claimed = repo.claim_experiment("exp-b")

        assert [item.experiment_id for item in repo.list_experiments()] == [
            "exp-a",
            "exp-b",
        ]
        assert [
            item.experiment_id
            for item in repo.list_experiments(status=ExperimentStatus.RUNNING)
        ] == ["exp-b"]
        assert [
            item.experiment_id for item in repo.list_experiments(limit=1, offset=1)
        ] == ["exp-b"]
        assert claimed.status is ExperimentStatus.RUNNING

    def test_invalid_list_arguments_rejected(self, repo) -> None:
        with pytest.raises(ValueError):
            repo.list_experiments(limit=0)
        with pytest.raises(ValueError):
            repo.list_experiments(offset=-1)

    def test_manifest_is_none_before_start_and_stored_after(
        self, repo, sample
    ) -> None:
        repo.create_experiment(sample.config)
        assert repo.get_manifest("exp-1") is None

        repo.start_experiment("exp-1", sample.matrix, sample.manifest)

        assert repo.get_manifest("exp-1") == sample.manifest

    def test_get_progress_before_start_is_all_zero(self, repo, sample) -> None:
        repo.create_experiment(sample.config)

        assert repo.get_progress("exp-1") == ExperimentProgress(
            planned=0,
            completed=0,
            execution_failed=0,
            pending=0,
            running=0,
        )

    def test_schema_version_is_recorded(self, repo, sample) -> None:
        repo.create_experiment(sample.config)

        with sqlite3.connect(repo.db_path) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]

        assert version == SCHEMA_VERSION

    def test_reopening_database_preserves_data(self, tmp_path, sample) -> None:
        path = tmp_path / "reopen.sqlite3"
        first = ExperimentRepository(path)
        first.create_experiment(sample.config)
        first.start_experiment("exp-1", sample.matrix, sample.manifest)

        second = ExperimentRepository(path)

        assert second.get_experiment("exp-1") == first.get_experiment("exp-1")
        assert second.get_manifest("exp-1") == sample.manifest
        assert second.get_conditions("exp-1") == first.get_conditions("exp-1")

    def test_unsupported_schema_version_fails(self, tmp_path, sample) -> None:
        path = tmp_path / "future.sqlite3"
        repo = ExperimentRepository(path)
        repo.create_experiment(sample.config)

        with sqlite3.connect(path) as conn:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")

        with pytest.raises(SchemaVersionError):
            ExperimentRepository(path)

    def test_foreign_keys_are_enabled_on_repository_connections(self, repo) -> None:
        with repo._connect() as conn:
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


class TestMatrixPersistence:
    def test_start_stores_planned_matrix_in_order_as_pending(
        self, repo, sample
    ) -> None:
        started_repo(repo, sample)

        conditions = repo.get_conditions("exp-1")
        assert [item.session_id for item in conditions] == [
            item.session_id for item in sample.matrix
        ]
        assert [item.matrix_index for item in conditions] == [0]
        assert all(item.state.value == "PENDING" for item in conditions)
        assert all(item.outcome is None for item in conditions)
        assert repo.get_experiment("exp-1").status is ExperimentStatus.RUNNING
        assert_counters_match(repo, "exp-1")
        assert repo.get_progress("exp-1").planned == len(sample.matrix)

    def test_session_ids_are_unique(self, repo, sample) -> None:
        started_repo(repo, sample)

        session_ids = [item.session_id for item in repo.get_conditions("exp-1")]
        assert len(session_ids) == len(set(session_ids))

    def test_duplicate_session_id_matrix_rolls_back(
        self, repo, sample
    ) -> None:
        repo.create_experiment(sample.config)

        with pytest.raises(DuplicateConditionError):
            repo.start_experiment(
                "exp-1", [sample.matrix[0], sample.matrix[0]], sample.manifest
            )

        assert repo.get_experiment("exp-1").status is ExperimentStatus.CREATED
        assert repo.get_manifest("exp-1") is None
        assert repo.get_conditions("exp-1") == []
        assert_counters_match(repo, "exp-1")

    def test_insert_matrix_on_created_experiment(self, repo, sample) -> None:
        repo.create_experiment(sample.config)

        records = repo.insert_matrix("exp-1", sample.matrix)

        assert [item.state.value for item in records] == ["PENDING"]
        assert repo.get_experiment("exp-1").status is ExperimentStatus.CREATED
        assert_counters_match(repo, "exp-1")
        assert repo.get_progress("exp-1").planned == 1

    def test_insert_matrix_rejected_after_start(self, repo, sample) -> None:
        started_repo(repo, sample)

        with pytest.raises(InvalidTransitionError):
            repo.insert_matrix("exp-1", sample.matrix)

    def test_matrix_condition_round_trip(self, sample) -> None:
        planned = sample.matrix[0]

        assert load_model(dump_model(planned), MatrixCondition) == planned

    def test_get_condition_by_session_id(self, repo, sample) -> None:
        started_repo(repo, sample)

        condition = repo.get_condition(sample.matrix[0].session_id)

        assert condition.experiment_id == "exp-1"
        assert condition.strategy is EnforcementStrategy.TASK_CONTRACT

    def test_missing_condition_raises(self, repo) -> None:
        with pytest.raises(MissingConditionError):
            repo.get_condition("missing-session")


class TestConditionStates:
    def test_claim_condition_pending_to_running(self, repo, sample) -> None:
        started_repo(repo, sample)

        claimed = repo.claim_condition(sample.condition.session_id)

        assert claimed.state.value == "RUNNING"
        assert claimed.started_at is not None
        assert_counters_match(repo, "exp-1")
        assert repo.get_progress("exp-1").running == 1

    def test_complete_condition_persists_outcome(self, repo, sample) -> None:
        started_repo(repo, sample)
        repo.claim_condition(sample.condition.session_id)

        completed = repo.complete_condition(
            sample.condition.session_id, sample.condition
        )

        assert completed.state.value == "COMPLETED"
        assert completed.error is None
        assert completed.outcome == sample.condition
        assert completed.outcome.metrics == sample.condition.metrics
        assert_counters_match(repo, "exp-1")
        assert repo.get_progress("exp-1").completed == 1

    def test_fail_condition_persists_error(self, repo, sample) -> None:
        started_repo(repo, sample)
        repo.claim_condition(sample.condition.session_id)

        failed = repo.fail_condition(
            sample.condition.session_id, "ValueError: simulated failure"
        )

        assert failed.state.value == "EXECUTION_FAILED"
        assert failed.error == "ValueError: simulated failure"
        assert failed.outcome is None
        assert_counters_match(repo, "exp-1")
        assert repo.get_progress("exp-1").execution_failed == 1

    def test_error_text_is_bounded(self, repo, sample) -> None:
        started_repo(repo, sample)
        repo.claim_condition(sample.condition.session_id)

        failed = repo.fail_condition(sample.condition.session_id, "x" * 5000)

        assert len(failed.error) == 2000

    def test_double_claim_conflicts(self, repo, sample) -> None:
        started_repo(repo, sample)
        repo.claim_condition(sample.condition.session_id)

        with pytest.raises(ClaimConflictError):
            repo.claim_condition(sample.condition.session_id)

    def test_complete_from_pending_is_invalid(self, repo, sample) -> None:
        started_repo(repo, sample)

        with pytest.raises(InvalidTransitionError):
            repo.complete_condition(sample.condition.session_id, sample.condition)

    def test_fail_from_pending_is_invalid(self, repo, sample) -> None:
        started_repo(repo, sample)

        with pytest.raises(InvalidTransitionError):
            repo.fail_condition(sample.condition.session_id, "error")

    def test_terminal_condition_cannot_be_overwritten(self, repo, sample) -> None:
        started_repo(repo, sample)
        repo.claim_condition(sample.condition.session_id)
        repo.complete_condition(sample.condition.session_id, sample.condition)

        with pytest.raises(InvalidTransitionError):
            repo.complete_condition(sample.condition.session_id, sample.condition)
        with pytest.raises(InvalidTransitionError):
            repo.fail_condition(sample.condition.session_id, "late failure")

        assert repo.get_condition(sample.condition.session_id).outcome == sample.condition

    def test_outcome_session_id_must_match(self, repo, sample) -> None:
        started_repo(repo, sample)
        repo.claim_condition(sample.condition.session_id)

        with pytest.raises(ValueError):
            repo.complete_condition("other-session", sample.condition)

    def test_counters_match_after_each_transition(self, repo, sample) -> None:
        session_id = sample.condition.session_id
        started_repo(repo, sample)
        assert_counters_match(repo, "exp-1")

        repo.claim_condition(session_id)
        assert_counters_match(repo, "exp-1")

        repo.complete_condition(session_id, sample.condition)
        assert_counters_match(repo, "exp-1")
        assert repo.get_progress("exp-1") == ExperimentProgress(
            planned=1, completed=1, execution_failed=0, pending=0, running=0
        )


class TestExperimentStates:
    def test_claim_created_to_running(self, repo, sample) -> None:
        repo.create_experiment(sample.config)

        claimed = repo.claim_experiment("exp-1")

        assert claimed.status is ExperimentStatus.RUNNING
        assert claimed.started_at is not None

    def test_repeated_claim_conflicts(self, repo, sample) -> None:
        repo.create_experiment(sample.config)
        repo.claim_experiment("exp-1")

        with pytest.raises(ClaimConflictError):
            repo.claim_experiment("exp-1")

    def test_complete_with_all_conditions_completed(self, repo, sample_pair) -> None:
        experiment_id = sample_pair.config.experiment_id
        repo.create_experiment(sample_pair.config)
        repo.start_experiment(
            experiment_id, sample_pair.matrix, sample_pair.manifest
        )
        for planned in sample_pair.matrix:
            repo.claim_condition(planned.session_id)
            repo.complete_condition(
                planned.session_id, sample_pair.outcomes[planned.session_id]
            )

        completed = repo.mark_experiment_completed(experiment_id)

        assert completed.status is ExperimentStatus.COMPLETED
        assert completed.completed_at is not None
        assert_counters_match(repo, experiment_id)
        assert completed.progress.completed == 2

    def test_complete_with_mixed_terminal_conditions(self, repo, sample_pair) -> None:
        experiment_id = sample_pair.config.experiment_id
        repo.create_experiment(sample_pair.config)
        repo.start_experiment(
            experiment_id, sample_pair.matrix, sample_pair.manifest
        )
        first, second = (item.session_id for item in sample_pair.matrix)
        repo.claim_condition(first)
        repo.complete_condition(first, sample_pair.outcomes[first])
        repo.claim_condition(second)
        repo.fail_condition(second, "ValueError: simulated condition failure")

        completed = repo.mark_experiment_completed(experiment_id)

        assert completed.status is ExperimentStatus.COMPLETED
        assert_counters_match(repo, experiment_id)
        assert completed.progress.completed == 1
        assert completed.progress.execution_failed == 1

    def test_complete_rejected_with_pending_conditions(
        self, repo, sample_pair
    ) -> None:
        experiment_id = sample_pair.config.experiment_id
        repo.create_experiment(sample_pair.config)
        started = repo.start_experiment(
            experiment_id, sample_pair.matrix, sample_pair.manifest
        )
        before = repo.get_conditions(experiment_id)

        with pytest.raises(InvalidTransitionError, match="non-terminal"):
            repo.mark_experiment_completed(experiment_id)

        after = repo.get_experiment(experiment_id)
        assert after.status is ExperimentStatus.RUNNING
        assert after.completed_at is None
        assert after.started_at == started.started_at
        assert repo.get_conditions(experiment_id) == before
        assert_counters_match(repo, experiment_id)
        assert after.progress.pending == 2
        assert after.progress.completed == 0

    def test_complete_rejected_with_running_condition(
        self, repo, sample_pair
    ) -> None:
        experiment_id = sample_pair.config.experiment_id
        repo.create_experiment(sample_pair.config)
        repo.start_experiment(
            experiment_id, sample_pair.matrix, sample_pair.manifest
        )
        claimed = repo.claim_condition(sample_pair.matrix[0].session_id)

        with pytest.raises(InvalidTransitionError, match="non-terminal"):
            repo.mark_experiment_completed(experiment_id)

        after = repo.get_experiment(experiment_id)
        assert after.status is ExperimentStatus.RUNNING
        assert after.completed_at is None
        assert repo.get_condition(claimed.session_id) == claimed
        assert_counters_match(repo, experiment_id)
        assert after.progress.running == 1
        assert after.progress.pending == 1

    def test_complete_rejected_with_zero_conditions(self, repo, sample) -> None:
        repo.create_experiment(sample.config)
        repo.claim_experiment("exp-1")

        with pytest.raises(InvalidTransitionError, match="planned matrix"):
            repo.mark_experiment_completed("exp-1")

        after = repo.get_experiment("exp-1")
        assert after.status is ExperimentStatus.RUNNING
        assert after.completed_at is None
        assert_counters_match(repo, "exp-1")

    def test_complete_from_created_is_invalid(self, repo, sample) -> None:
        repo.create_experiment(sample.config)

        with pytest.raises(InvalidTransitionError):
            repo.mark_experiment_completed("exp-1")

    def test_mark_failed_and_update_failure(self, repo, sample) -> None:
        started_repo(repo, sample)

        failed = repo.mark_experiment_failed("exp-1", error="runner aborted")
        assert failed.status is ExperimentStatus.FAILED
        assert failed.error == "runner aborted"

        other = repo.create_experiment(config_for("exp-2"))
        updated = repo.update_experiment_failure("exp-2", error="setup failed")
        assert other.status is ExperimentStatus.CREATED
        assert updated.status is ExperimentStatus.FAILED
        assert updated.error == "setup failed"

    def test_failed_experiment_is_terminal(self, repo, sample) -> None:
        started_repo(repo, sample)
        repo.mark_experiment_failed("exp-1", error="stopped")

        with pytest.raises(InvalidTransitionError):
            repo.claim_experiment("exp-1")
        with pytest.raises(InvalidTransitionError):
            repo.mark_experiment_failed("exp-1", error="again")

    def test_fail_if_created_is_atomic_and_single_use(self, repo, sample) -> None:
        repo.create_experiment(sample.config)

        assert repo.fail_experiment_if_created("exp-1", error="setup failed") is True
        assert repo.get_experiment("exp-1").status is ExperimentStatus.FAILED
        assert repo.fail_experiment_if_created("exp-1", error="again") is False
        assert repo.get_experiment("exp-1").error == "setup failed"

    def test_fail_if_created_rejects_running_experiment(self, repo, sample) -> None:
        started_repo(repo, sample)

        assert repo.fail_experiment_if_created("exp-1", error="late cleanup") is False
        assert repo.get_experiment("exp-1").status is ExperimentStatus.RUNNING
        assert repo.get_experiment("exp-1").error is None

    def test_fail_if_created_rejects_missing_experiment(self, repo) -> None:
        assert repo.fail_experiment_if_created("missing") is False


class TestAtomicityAndConcurrency:
    def test_start_rolls_back_on_matrix_insertion_failure(
        self, repo, sample, monkeypatch
    ) -> None:
        repo.create_experiment(sample.config)

        def fail_insert(*args: object, **kwargs: object) -> None:
            raise RuntimeError("injected matrix failure")

        monkeypatch.setattr(repo, "_insert_matrix", fail_insert)

        with pytest.raises(RuntimeError, match="injected matrix failure"):
            repo.start_experiment("exp-1", sample.matrix, sample.manifest)

        state = repo.get_experiment("exp-1")
        assert state.status is ExperimentStatus.CREATED
        assert state.manifest is None
        assert state.started_at is None
        assert repo.get_conditions("exp-1") == []
        assert_counters_match(repo, "exp-1")

    def test_concurrent_experiment_claim_has_one_winner(
        self, tmp_path, sample
    ) -> None:
        path = tmp_path / "race-experiment.sqlite3"
        first = ExperimentRepository(path)
        second = ExperimentRepository(path)
        first.create_experiment(sample.config)

        barrier = threading.Barrier(2)

        def claim(repo: ExperimentRepository):
            barrier.wait(timeout=5)
            return repo.claim_experiment("exp-1")

        def run(repo: ExperimentRepository):
            try:
                return claim(repo), None
            except BaseException as exc:  # noqa: BLE001
                return None, exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(run, (first, second)))

        successes = [item for item, error in outcomes if error is None]
        errors = [error for _, error in outcomes if error is not None]
        assert len(successes) == 1
        assert len(errors) == 1
        assert isinstance(errors[0], ClaimConflictError)
        final = first.get_experiment("exp-1")
        assert final.status is ExperimentStatus.RUNNING
        assert final.started_at is not None
        assert second.get_experiment("exp-1") == final
        assert_counters_match(first, "exp-1")

    def test_concurrent_condition_claim_has_one_winner(
        self, tmp_path, sample
    ) -> None:
        path = tmp_path / "race-condition.sqlite3"
        first = ExperimentRepository(path)
        second = ExperimentRepository(path)
        first.create_experiment(sample.config)
        first.start_experiment("exp-1", sample.matrix, sample.manifest)
        session_id = sample.condition.session_id

        barrier = threading.Barrier(2)

        def run(repo: ExperimentRepository):
            barrier.wait(timeout=5)
            try:
                return repo.claim_condition(session_id), None
            except BaseException as exc:  # noqa: BLE001
                return None, exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(run, (first, second)))

        successes = [item for item, error in outcomes if error is None]
        errors = [error for _, error in outcomes if error is not None]
        assert len(successes) == 1
        assert len(errors) == 1
        assert isinstance(errors[0], ClaimConflictError)
        conditions = first.get_conditions("exp-1")
        assert sum(item.state.value == "RUNNING" for item in conditions) == 1
        assert sum(item.state.value == "PENDING" for item in conditions) == 0
        assert first.get_experiment("exp-1").status is ExperimentStatus.RUNNING
        assert_counters_match(first, "exp-1")

    def test_condition_claim_rolls_back_after_post_update_failure(
        self, repo, sample, monkeypatch
    ) -> None:
        started_repo(repo, sample)
        session_id = sample.condition.session_id
        before = repo.get_condition(session_id)

        def fail_refresh(*args: object, **kwargs: object) -> None:
            raise RuntimeError("injected counter failure")

        monkeypatch.setattr(repo, "_refresh_counters", fail_refresh)

        with pytest.raises(RuntimeError, match="injected counter failure"):
            repo.claim_condition(session_id)

        after = repo.get_condition(session_id)
        assert after.state == before.state
        assert after.started_at == before.started_at
        assert_counters_match(repo, "exp-1")
        assert repo.get_progress("exp-1").pending == 1

    def test_condition_completion_rolls_back_after_post_update_failure(
        self, repo, sample, monkeypatch
    ) -> None:
        started_repo(repo, sample)
        session_id = sample.condition.session_id
        repo.claim_condition(session_id)
        before = repo.get_condition(session_id)

        def fail_refresh(*args: object, **kwargs: object) -> None:
            raise RuntimeError("injected counter failure")

        monkeypatch.setattr(repo, "_refresh_counters", fail_refresh)

        with pytest.raises(RuntimeError, match="injected counter failure"):
            repo.complete_condition(session_id, sample.condition)

        after = repo.get_condition(session_id)
        assert after.state == before.state
        assert after.outcome is None
        assert_counters_match(repo, "exp-1")
        assert repo.get_progress("exp-1").running == 1


class TestAggregates:
    def test_store_and_retrieve_aggregate(self, repo, sample) -> None:
        started_repo(repo, sample)

        stored = repo.store_aggregate("exp-1", sample.aggregate)

        assert stored.aggregate == sample.aggregate
        assert repo.get_aggregates("exp-1") == [stored]
        assert repo.get_aggregate("exp-1", EnforcementStrategy.TASK_CONTRACT) == stored

    def test_duplicate_aggregate_is_rejected(self, repo, sample) -> None:
        started_repo(repo, sample)
        repo.store_aggregate("exp-1", sample.aggregate)

        with pytest.raises(DuplicateAggregateError):
            repo.store_aggregate("exp-1", sample.aggregate)

    def test_aggregate_round_trip(self, sample) -> None:
        aggregate = sample.aggregate

        assert load_model(dump_model(aggregate), StrategyAggregate) == aggregate

    def test_missing_aggregate_raises(self, repo) -> None:
        with pytest.raises(PersistenceError):
            repo.get_aggregate("exp-1", EnforcementStrategy.TASK_CONTRACT)


class TestDomainSerialization:
    def test_config_round_trip(self, sample) -> None:
        assert load_model(dump_model(sample.config), ExperimentConfig) == sample.config

    def test_manifest_round_trip(self, sample) -> None:
        manifest = sample.manifest

        assert load_model(dump_model(manifest), ExperimentManifest) == manifest

    def test_condition_outcome_round_trip(self, sample) -> None:
        condition = sample.condition

        assert load_model(dump_model(condition), ConditionOutcome) == condition

    def test_computed_fields_are_excluded_from_payloads(self, sample) -> None:
        payload = dump_model(sample.matrix[0])

        assert "session_id" not in payload
        condition_payload = json.loads(dump_model(sample.condition))
        assert "proposals" not in condition_payload["simulation_result"]
        assert "decisions" not in condition_payload["simulation_result"]
        assert "executed_tools" not in condition_payload["simulation_result"]
