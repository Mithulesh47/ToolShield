"""SQLite persistence core and atomic repository primitive tests."""

from __future__ import annotations

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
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
from backend.app.integrations.flagsmith.models import (
    AssignmentRequest,
    AssignmentSource,
    FlagAssignment,
    compute_assignment_fingerprint,
    compute_environment_fingerprint,
)
from backend.app.persistence import (
    DuplicateAssignmentError,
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


class TestMigration:
    def test_fresh_database_initializes_at_schema_v2(
        self, repo: ExperimentRepository
    ) -> None:
        with sqlite3.connect(repo.db_path) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]

        assert version == SCHEMA_VERSION

    def test_fresh_database_has_assignment_json_column(
        self, repo: ExperimentRepository
    ) -> None:
        with sqlite3.connect(repo.db_path) as conn:
            columns = [
                row[1]
                for row in conn.execute("PRAGMA table_info(experiments)").fetchall()
            ]

        assert "assignment_json" in columns

    def test_v1_database_migrates_to_v2(
        self, tmp_path: Path, sample: SimpleNamespace
    ) -> None:
        path = tmp_path / "v1.sqlite3"
        old_repo = ExperimentRepository(path)

        # Create an experiment under v1 schema
        old_repo.create_experiment(sample.config)

        # Manually downgrade the schema version to simulate a v1 database
        with sqlite3.connect(path) as conn:
            conn.execute("PRAGMA user_version = 1")

        # Reopening should trigger migration to v2
        new_repo = ExperimentRepository(path)

        with sqlite3.connect(path) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            columns = [
                row[1]
                for row in conn.execute("PRAGMA table_info(experiments)").fetchall()
            ]

        assert version == SCHEMA_VERSION
        assert "assignment_json" in columns
        assert new_repo.get_experiment(sample.config.experiment_id) is not None

    def test_migration_preserves_existing_data(
        self, tmp_path: Path, sample: SimpleNamespace
    ) -> None:
        path = tmp_path / "migrate.sqlite3"
        old_repo = ExperimentRepository(path)
        old_repo.create_experiment(sample.config)
        old_repo.insert_matrix(sample.config.experiment_id, sample.matrix)
        old_repo.store_aggregate(sample.config.experiment_id, sample.aggregate)

        # Get condition data before migration
        conditions_before = old_repo.get_conditions(sample.config.experiment_id)
        experiment_before = old_repo.get_experiment(sample.config.experiment_id)
        aggregates_before = old_repo.get_aggregates(sample.config.experiment_id)

        # Simulate v1 database
        with sqlite3.connect(path) as conn:
            conn.execute("PRAGMA user_version = 1")

        # Reopen with v2 migration
        new_repo = ExperimentRepository(path)

        # Verify all data is preserved
        conditions_after = new_repo.get_conditions(sample.config.experiment_id)
        experiment_after = new_repo.get_experiment(sample.config.experiment_id)
        aggregates_after = new_repo.get_aggregates(sample.config.experiment_id)

        assert len(conditions_before) == len(conditions_after)
        assert conditions_before == conditions_after
        assert experiment_before == experiment_after
        assert aggregates_before == aggregates_after

    def test_migration_is_idempotent(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        # Reopening the repository should not fail or corrupt data
        repo.create_experiment(sample.config)
        repo2 = ExperimentRepository(repo.db_path)
        assert repo2.get_experiment(sample.config.experiment_id) is not None

        with sqlite3.connect(repo.db_path) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == SCHEMA_VERSION

    def test_unsupported_future_schema_version_fails(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "future.sqlite3"
        repo = ExperimentRepository(path)

        # Simulate a future schema version
        with sqlite3.connect(path) as conn:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")

        with pytest.raises(SchemaVersionError):
            ExperimentRepository(path)

    def test_migration_failure_rolls_back(
        self, tmp_path: Path, sample: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "rollback.sqlite3"
        repo = ExperimentRepository(path)
        repo.create_experiment(sample.config)

        # Simulate a genuine v1 database: the assignment column does not exist yet.
        with sqlite3.connect(path) as conn:
            conn.execute("PRAGMA user_version = 1")
            conn.execute("ALTER TABLE experiments DROP COLUMN assignment_json")

        def fail_migration(self: ExperimentRepository, conn: sqlite3.Connection) -> None:
            conn.execute("ALTER TABLE experiments ADD COLUMN assignment_json TEXT NULL")
            raise RuntimeError("injected migration failure")

        monkeypatch.setattr(ExperimentRepository, "_migrate_v1", fail_migration)

        # The migration failure must propagate and leave the database untouched
        with pytest.raises(RuntimeError, match="injected migration failure"):
            ExperimentRepository(path)

        with sqlite3.connect(path) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            columns = [
                row[1]
                for row in conn.execute("PRAGMA table_info(experiments)").fetchall()
            ]

        # The rolled-back migration must not have applied the column or bumped
        # the schema version.
        assert version == 1
        assert "assignment_json" not in columns

        # The pre-existing experiment data must survive the failed migration.
        assert repo.get_experiment(sample.config.experiment_id) is not None


class TestAssignmentPersistence:
    def test_missing_assignment_returns_none(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)

        assert repo.get_assignment(sample.config.experiment_id) is None

    def test_get_assignment_raises_for_missing_experiment(
        self, repo: ExperimentRepository
    ) -> None:
        with pytest.raises(MissingExperimentError):
            repo.get_assignment("nonexistent")

    def test_store_and_retrieve_assignment(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)
        assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )

        stored = repo.store_assignment(sample.config.experiment_id, assignment)

        assert stored == assignment
        retrieved = repo.get_assignment(sample.config.experiment_id)
        assert retrieved == assignment

    def test_store_assignment_round_trip(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)
        assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.PERMISSION_ONLY,
            source=AssignmentSource.FLAGSMITH,
            environment_fingerprint=compute_environment_fingerprint("staging"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-02-02T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.PERMISSION_ONLY,
                AssignmentSource.FLAGSMITH,
                compute_environment_fingerprint("staging"),
                sample.config.experiment_id,
            ),
            resolver_version="flagsmith:1",
        )

        stored = repo.store_assignment(sample.config.experiment_id, assignment)
        retrieved = repo.get_assignment(sample.config.experiment_id)

        assert stored == retrieved == assignment

    def test_identical_assignment_is_idempotent(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)
        assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )

        first = repo.store_assignment(sample.config.experiment_id, assignment)
        second = repo.store_assignment(sample.config.experiment_id, assignment)

        assert first == second == assignment
        assert repo.get_assignment(sample.config.experiment_id) == assignment

    def test_conflicting_assignment_is_rejected(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)
        first_assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )
        conflicting_assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.PERMISSION_ONLY,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.PERMISSION_ONLY,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )

        repo.store_assignment(sample.config.experiment_id, first_assignment)

        with pytest.raises(DuplicateAssignmentError):
            repo.store_assignment(sample.config.experiment_id, conflicting_assignment)

        # Original assignment must be preserved
        retrieved = repo.get_assignment(sample.config.experiment_id)
        assert retrieved == first_assignment

    def test_invalid_assignment_json_raises(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)

        with sqlite3.connect(repo.db_path) as conn:
            conn.execute(
                "UPDATE experiments SET assignment_json = ? WHERE experiment_id = ?",
                ("{not-json", sample.config.experiment_id),
            )
            conn.commit()

        with pytest.raises(PersistenceError):
            repo.get_assignment(sample.config.experiment_id)

    def test_corrupted_assignment_does_not_affect_experiment(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)

        with sqlite3.connect(repo.db_path) as conn:
            conn.execute(
                "UPDATE experiments SET assignment_json = ? WHERE experiment_id = ?",
                ("{not-json", sample.config.experiment_id),
            )
            conn.commit()

        # Experiment record should still be retrievable
        record = repo.get_experiment(sample.config.experiment_id)
        assert record.experiment_id == sample.config.experiment_id

        # But getting the assignment should fail
        with pytest.raises(PersistenceError):
            repo.get_assignment(sample.config.experiment_id)

    def test_assignment_retrieved_from_experiment_record(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)
        assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )

        repo.store_assignment(sample.config.experiment_id, assignment)

        assert repo.get_experiment(sample.config.experiment_id).assignment == assignment

    def test_store_assignment_rejects_non_assignment_type(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)

        with pytest.raises(TypeError, match="assignment must be a FlagAssignment"):
            repo.store_assignment(  # type: ignore[arg-type]
                sample.config.experiment_id, {"flag_name": "flag"}
            )

    def test_assignment_serialization_is_deterministic(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)
        assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )

        assert dump_model(assignment) == dump_model(assignment)
        assert json.loads(dump_model(assignment))["fingerprint"] == assignment.fingerprint

        stored = repo.store_assignment(sample.config.experiment_id, assignment)

        with sqlite3.connect(repo.db_path) as conn:
            stored_json = conn.execute(
                "SELECT assignment_json FROM experiments WHERE experiment_id = ?",
                (sample.config.experiment_id,),
            ).fetchone()[0]
        assert stored_json == dump_model(assignment)

        retrieved = repo.get_assignment(sample.config.experiment_id)
        assert retrieved == stored == assignment
        assert load_model(dump_model(retrieved), FlagAssignment) == retrieved

    def test_store_assignment_independent_of_lifecycle_state(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        started_repo(repo, sample)
        assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )

        stored = repo.store_assignment(sample.config.experiment_id, assignment)

        assert stored == assignment
        assert repo.get_assignment(sample.config.experiment_id) == assignment
        assert repo.get_experiment(sample.config.experiment_id).status is ExperimentStatus.RUNNING

    def test_store_assignment_with_corrupted_existing_data_raises(
        self, repo: ExperimentRepository, sample: SimpleNamespace
    ) -> None:
        repo.create_experiment(sample.config)
        assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )
        repo.store_assignment(sample.config.experiment_id, assignment)

        with sqlite3.connect(repo.db_path) as conn:
            conn.execute(
                "UPDATE experiments SET assignment_json = ? WHERE experiment_id = ?",
                ("{not-json", sample.config.experiment_id),
            )
            conn.commit()

        with pytest.raises(PersistenceError):
            repo.store_assignment(sample.config.experiment_id, assignment)

        # The corrupted payload must not be silently replaced.
        with sqlite3.connect(repo.db_path) as conn:
            stored_json = conn.execute(
                "SELECT assignment_json FROM experiments WHERE experiment_id = ?",
                (sample.config.experiment_id,),
            ).fetchone()[0]
        assert stored_json == "{not-json"


class TestAssignmentConcurrency:
    def test_concurrent_identical_assignments_have_one_winner(
        self, tmp_path: Path, sample: SimpleNamespace
    ) -> None:
        path = tmp_path / "assign-identical.sqlite3"
        first = ExperimentRepository(path)
        second = ExperimentRepository(path)
        first.create_experiment(sample.config)

        assignment = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )

        barrier = threading.Barrier(2)

        def store(repo: ExperimentRepository):
            barrier.wait(timeout=5)
            try:
                return repo.store_assignment(sample.config.experiment_id, assignment), None
            except BaseException as exc:  # noqa: BLE001
                return None, exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(store, (first, second)))

        successes = [item for item, error in outcomes if error is None]
        errors = [error for _, error in outcomes if error is not None]

        # Both identical stores should succeed (idempotent)
        assert len(successes) == 2
        assert len(errors) == 0

        # Both repositories should see the same stored assignment
        assert first.get_assignment(sample.config.experiment_id) == assignment
        assert second.get_assignment(sample.config.experiment_id) == assignment

    def test_concurrent_conflicting_assignments_have_one_winner(
        self, tmp_path: Path, sample: SimpleNamespace
    ) -> None:
        path = tmp_path / "assign-conflicting.sqlite3"
        first = ExperimentRepository(path)
        second = ExperimentRepository(path)
        first.create_experiment(sample.config)

        assignment_a = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )
        assignment_b = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.PERMISSION_ONLY,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.PERMISSION_ONLY,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )

        # Store first assignment, then try a conflicting one
        first.store_assignment(sample.config.experiment_id, assignment_a)

        with pytest.raises(DuplicateAssignmentError):
            first.store_assignment(sample.config.experiment_id, assignment_b)

        # The first stored assignment must remain authoritative
        stored = first.get_assignment(sample.config.experiment_id)
        assert stored == assignment_a

        # Experiment lifecycle state must be unchanged
        record = first.get_experiment(sample.config.experiment_id)
        assert record.status is ExperimentStatus.CREATED
        assert_counters_match(first, sample.config.experiment_id)

    def test_concurrent_conflicting_assignments_first_persisted_wins(
        self, tmp_path: Path, sample: SimpleNamespace
    ) -> None:
        path = tmp_path / "assign-conflicting-race.sqlite3"
        first = ExperimentRepository(path)
        second = ExperimentRepository(path)
        first.create_experiment(sample.config)

        assignment_a = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )
        assignment_b = FlagAssignment(
            flag_name="toolshield_enforcement_strategy",
            variant=EnforcementStrategy.PERMISSION_ONLY,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=compute_environment_fingerprint("production"),
            identity_key=sample.config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                "toolshield_enforcement_strategy",
                EnforcementStrategy.PERMISSION_ONLY,
                AssignmentSource.LOCAL,
                compute_environment_fingerprint("production"),
                sample.config.experiment_id,
            ),
            resolver_version="local:1",
        )

        barrier = threading.Barrier(2)

        def store(
            repo: ExperimentRepository, assignment: FlagAssignment
        ) -> tuple[FlagAssignment | None, BaseException | None]:
            barrier.wait(timeout=5)
            try:
                return repo.store_assignment(sample.config.experiment_id, assignment), None
            except BaseException as exc:  # noqa: BLE001
                return None, exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(
                executor.map(store, (first, second), (assignment_a, assignment_b))
            )

        stored_results = [assignment for assignment, error in outcomes if error is None]
        errors = [error for _, error in outcomes if error is not None]

        # Exactly one writer wins; the other observes the persisted assignment.
        assert len(stored_results) == 1
        assert len(errors) == 1
        assert isinstance(errors[0], DuplicateAssignmentError)

        winner = stored_results[0]
        assert winner is not None
        authoritative = first.get_assignment(sample.config.experiment_id)
        assert authoritative == winner

        # The losing assignment must not have replaced the winner.
        assert authoritative in (assignment_a, assignment_b)

        # The experiment lifecycle state must be unchanged by assignment writes.
        record = first.get_experiment(sample.config.experiment_id)
        assert record.status is ExperimentStatus.CREATED
        assert_counters_match(first, sample.config.experiment_id)
        assert first.get_aggregates(sample.config.experiment_id) == []
