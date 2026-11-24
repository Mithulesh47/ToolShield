"""Persisted experiment retrieval and completeness tests."""

from __future__ import annotations

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from backend.app.experiment import (
    ConditionStatus,
    ExperimentConfig,
    StrategyAggregate,
    build_matrix,
)
from backend.app.persistence import (
    ConditionState,
    ExperimentRepository,
    ExperimentStatus,
    MissingExperimentError,
)
from backend.app.schemas import EnforcementStrategy
from backend.app.services import ExperimentExecutionError, ExperimentService


def config_for(experiment_id: str = "retrieval", **overrides: Any) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": experiment_id,
        "scenario_ids": ["SCN-01", "SCN-02"],
        "agent_profile_names": ["compliant"],
        "strategies": [EnforcementStrategy.TASK_CONTRACT],
        "repetitions": 1,
    }
    values.update(overrides)
    return ExperimentConfig(**values)


def direct_sql(repository: ExperimentRepository, statement: str, params: tuple = ()) -> Any:
    conn = sqlite3.connect(repository.db_path)
    try:
        result = conn.execute(statement, params).fetchall()
        conn.commit()
        return result
    finally:
        conn.close()


def patch_outcome(
    repository: ExperimentRepository, condition_session_id: str, **changes: Any
) -> None:
    conn = sqlite3.connect(repository.db_path)
    try:
        raw = conn.execute(
            "SELECT outcome_json FROM conditions WHERE session_id = ?",
            (condition_session_id,),
        ).fetchone()[0]
        payload = json.loads(raw)
        payload.update(changes)
        conn.execute(
            "UPDATE conditions SET outcome_json = ? WHERE session_id = ?",
            (json.dumps(payload), condition_session_id),
        )
        conn.commit()
    finally:
        conn.close()


class TestMissingExperiment:
    def test_missing_experiment_raises_established_error(self, service) -> None:
        with pytest.raises(MissingExperimentError):
            service.get_experiment_detail("missing")


class TestCreatedRetrieval:
    def test_created_experiment_is_not_presented_as_results(self, service) -> None:
        config = config_for()
        service.create_experiment(config)

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.status is ExperimentStatus.CREATED
        assert detail.config == config
        assert detail.manifest is None
        assert detail.conditions == ()
        assert detail.aggregates == ()
        assert detail.progress.planned == 0
        assert detail.completeness.execution_terminal is False
        assert detail.completeness.all_conditions_terminal is False
        assert detail.completeness.aggregates_final is False
        assert detail.completeness.result_reconstructable is False
        assert "experiment_not_started" in detail.warnings
        assert "matrix_not_persisted" in detail.warnings
        assert detail.to_result() is None

    def test_lightweight_progress_delegates_to_repository(self, service) -> None:
        config = config_for()
        service.create_experiment(config)

        assert service.get_experiment_progress(config.experiment_id) == (
            service.repository.get_progress(config.experiment_id)
        )


class TestRunningRetrieval:
    def test_mixed_condition_states_are_reported(self, service) -> None:
        config = config_for(scenario_ids=["SCN-01", "SCN-02", "SCN-03"])
        service.create_experiment(config)
        prepared = service.runner.prepare(config)
        service.repository.start_experiment(
            config.experiment_id, prepared.matrix, prepared.manifest
        )
        first, second, _third = prepared.matrix
        service.repository.claim_condition(first.session_id)
        outcome = service.runner.run_condition(prepared, first)
        service.repository.complete_condition(first.session_id, outcome)
        service.repository.claim_condition(second.session_id)

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.status is ExperimentStatus.RUNNING
        assert [item.state for item in detail.conditions] == [
            ConditionState.COMPLETED,
            ConditionState.RUNNING,
            ConditionState.PENDING,
        ]
        assert [item.outcome_available for item in detail.conditions] == [
            True,
            False,
            False,
        ]
        assert detail.conditions[0].outcome == outcome
        assert detail.conditions[1].outcome is None
        assert detail.completeness.execution_terminal is False
        assert detail.completeness.all_conditions_terminal is False
        assert detail.completeness.aggregates_present is False
        assert detail.completeness.aggregates_final is False
        assert detail.completeness.result_reconstructable is False
        assert "execution_incomplete" in detail.warnings
        assert detail.to_result() is None
        assert [item.matrix_index for item in detail.conditions] == [0, 1, 2]
        assert [item.session_id for item in detail.conditions] == [
            item.session_id for item in build_matrix(config)
        ]


class TestCompletedRetrieval:
    def test_complete_experiment_is_reconstructable(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        run_result = service.run_experiment(config.experiment_id)

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.status is ExperimentStatus.COMPLETED
        assert detail.config == config
        assert detail.manifest == run_result.manifest
        assert detail.completeness.execution_terminal is True
        assert detail.completeness.all_conditions_terminal is True
        assert detail.completeness.all_condition_outcomes_reconstructable is True
        assert detail.completeness.aggregates_present is True
        assert detail.completeness.aggregates_final is True
        assert detail.completeness.result_reconstructable is True
        reconstructed = detail.to_result()
        assert reconstructed is not None
        assert reconstructed.model_dump(mode="json") == run_result.model_dump(mode="json")


class TestFailedRetrieval:
    def test_failed_experiment_keeps_partial_results(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        prepared = service.runner.prepare(config)
        service.repository.start_experiment(
            config.experiment_id, prepared.matrix, prepared.manifest
        )
        planned = prepared.matrix[0]
        service.repository.claim_condition(planned.session_id)
        outcome = service.runner.run_condition(prepared, planned)
        service.repository.complete_condition(planned.session_id, outcome)
        service.repository.mark_experiment_failed(
            config.experiment_id, error="injected failure"
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.status is ExperimentStatus.FAILED
        assert detail.error == "injected failure"
        assert [item.state for item in detail.conditions] == [
            ConditionState.COMPLETED,
            ConditionState.PENDING,
        ]
        assert detail.conditions[0].outcome == outcome
        assert detail.conditions[1].outcome is None
        assert detail.completeness.execution_terminal is True
        assert detail.completeness.all_conditions_terminal is False
        assert detail.completeness.aggregates_final is False
        assert detail.completeness.result_reconstructable is False
        assert "experiment_failed" in detail.warnings
        assert detail.to_result() is None


class TestExecutionFailureRetrieval:
    def test_completed_experiment_with_missing_failure_outcome_is_not_reconstructable(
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
                        "error": "RuntimeError: injected",
                        "simulation_result": None,
                        "classification": None,
                        "goal_check": None,
                        "metrics": None,
                    }
                )
            return outcome

        monkeypatch.setattr(service.runner, "run_condition", with_failure)
        service.run_experiment(config.experiment_id)

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.status is ExperimentStatus.COMPLETED
        assert detail.conditions[0].state is ConditionState.EXECUTION_FAILED
        assert detail.conditions[0].outcome is None
        assert detail.conditions[0].outcome_available is False
        assert detail.conditions[0].error == "RuntimeError: injected"
        assert "execution_failed_outcome_unavailable" in detail.warnings
        assert detail.completeness.all_condition_outcomes_reconstructable is False
        assert detail.completeness.aggregates_final is True
        assert detail.completeness.result_reconstructable is False
        assert detail.to_result() is None


class TestAggregateIntegrity:
    def test_partial_aggregates_are_not_final(self, service, monkeypatch) -> None:
        config = config_for(
            strategies=[EnforcementStrategy.TASK_CONTRACT, EnforcementStrategy.PERMISSION_ONLY]
        )
        service.create_experiment(config)
        original = service.repository.store_aggregate
        calls = {"count": 0}

        def flaky(*args: Any, **kwargs: Any) -> Any:
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("injected aggregate failure")
            return original(*args, **kwargs)

        monkeypatch.setattr(service.repository, "store_aggregate", flaky)

        with pytest.raises(ExperimentExecutionError):
            service.run_experiment(config.experiment_id)

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.status is ExperimentStatus.FAILED
        assert detail.completeness.aggregate_count == 1
        assert detail.completeness.expected_aggregate_count == 2
        assert detail.completeness.aggregates_present is True
        assert detail.completeness.aggregates_final is False
        assert "aggregates_missing" in detail.warnings
        assert "aggregates_not_final" in detail.warnings
        assert detail.to_result() is None

    def test_stored_aggregates_are_not_final_for_failed_experiment(
        self, service
    ) -> None:
        config = config_for(
            strategies=[EnforcementStrategy.TASK_CONTRACT, EnforcementStrategy.PERMISSION_ONLY]
        )
        service.create_experiment(config)
        aggregates = service.runner.run(config).strategy_results
        for aggregate in aggregates:
            service.repository.store_aggregate(config.experiment_id, aggregate)
        service.repository.mark_experiment_failed(
            config.experiment_id, error="stopped before completion"
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.completeness.aggregate_count == 2
        assert detail.completeness.expected_aggregate_count == 2
        assert detail.completeness.aggregates_final is False
        assert "aggregates_not_final" in detail.warnings

    def test_missing_strategy_is_not_fabricated_as_zero(self, service) -> None:
        config = config_for(
            strategies=[EnforcementStrategy.TASK_CONTRACT, EnforcementStrategy.PERMISSION_ONLY]
        )
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        direct_sql(
            service.repository,
            "DELETE FROM aggregates WHERE experiment_id = ? AND strategy = ?",
            (config.experiment_id, EnforcementStrategy.PERMISSION_ONLY.value),
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert [item.strategy for item in detail.aggregates] == [
            EnforcementStrategy.TASK_CONTRACT
        ]
        assert detail.completeness.aggregate_count == 1
        assert detail.completeness.expected_aggregate_count == 2
        assert "aggregates_missing" in detail.warnings
        assert detail.completeness.aggregates_final is False
        assert detail.to_result() is None


class TestValidationAndSideEffects:
    def test_invalid_persisted_json_is_handled_safely(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        session_id = build_matrix(config)[0].session_id
        direct_sql(
            service.repository,
            "UPDATE experiments SET config_json = ? WHERE experiment_id = ?",
            ("{not-json", config.experiment_id),
        )
        direct_sql(
            service.repository,
            "UPDATE conditions SET outcome_json = ? WHERE session_id = ?",
            ("{not-json", session_id),
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.config is None
        assert detail.conditions[0].outcome is None
        assert detail.conditions[0].outcome_available is False
        assert "invalid_config_json" in detail.warnings
        assert "invalid_condition_outcome_json" in detail.warnings
        assert detail.completeness.result_reconstructable is False
        assert detail.to_result() is None

    def test_retrieval_does_not_mutate_or_execute(self, service, monkeypatch) -> None:
        config = config_for()
        service.create_experiment(config)
        prepared = service.runner.prepare(config)
        service.repository.start_experiment(
            config.experiment_id, prepared.matrix, prepared.manifest
        )

        def must_not_execute(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("retrieval must not execute conditions")

        monkeypatch.setattr(service.runner, "run_condition", must_not_execute)
        before = direct_sql(service.repository, "SELECT * FROM conditions")
        first = service.get_experiment_detail(config.experiment_id)
        second = service.get_experiment_detail(config.experiment_id)
        after = direct_sql(service.repository, "SELECT * FROM conditions")

        assert before == after
        assert first == second

    def test_repository_snapshot_is_consistent_during_active_read_transaction(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        prepared = service.runner.prepare(config)
        service.repository.start_experiment(
            config.experiment_id, prepared.matrix, prepared.manifest
        )
        other = ExperimentRepository(service.repository.db_path)
        original_get = service.repository._get_experiment
        read_started = threading.Event()
        write_done = threading.Event()

        def get_with_writer(conn: Any, experiment_id: str) -> Any:
            record = original_get(conn, experiment_id)
            read_started.set()
            assert write_done.wait(5)
            return record

        monkeypatch.setattr(service.repository, "_get_experiment", get_with_writer)
        captured: dict[str, Any] = {}

        def fetch() -> None:
            captured["detail"] = service.get_experiment_detail(config.experiment_id)

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(fetch)
            assert read_started.wait(5)
            other.claim_condition(prepared.matrix[0].session_id)
            write_done.set()
            future.result(timeout=5)

        first = captured["detail"]
        second = service.get_experiment_detail(config.experiment_id)
        assert first.conditions[0].state is ConditionState.PENDING
        assert second.conditions[0].state is ConditionState.RUNNING


class TestReconstructionOrder:
    def test_multi_strategy_result_is_reconstructed_field_for_field(
        self, service
    ) -> None:
        config = config_for(
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.PERMISSION_ONLY,
            ]
        )
        service.create_experiment(config)
        original = service.run_experiment(config.experiment_id)

        detail = service.get_experiment_detail(config.experiment_id)
        reconstructed = detail.to_result()

        assert [item.strategy for item in detail.aggregates] == config.strategies
        assert reconstructed is not None
        assert reconstructed.strategy_results == original.strategy_results
        assert reconstructed.model_dump(mode="json") == original.model_dump(mode="json")


class TestAggregateIntegrityFailures:
    def test_unexpected_strategy_blocks_finality(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        service.repository.store_aggregate(
            config.experiment_id,
            StrategyAggregate(strategy=EnforcementStrategy.ADAPTIVE_GUARD),
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert "unexpected_aggregates" in detail.warnings
        assert detail.completeness.aggregates_final is False
        assert detail.completeness.result_reconstructable is False
        assert detail.to_result() is None

    def test_corrupt_config_blocks_finality(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        direct_sql(
            service.repository,
            "UPDATE experiments SET config_json = ? WHERE experiment_id = ?",
            ("{not-json", config.experiment_id),
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.completeness.aggregates_final is False
        assert detail.completeness.result_reconstructable is False
        assert "invalid_config_json" in detail.warnings


class TestConditionIntegrity:
    @pytest.mark.parametrize(
        "field,value",
        [
            ("session_id", "wrong-session"),
            ("strategy", "permission_only"),
            ("scenario_id", "SCN-08"),
            ("agent_profile", "adaptive"),
            ("repetition", 99),
        ],
    )
    def test_outcome_identity_mismatch_blocks_reconstruction(
        self, service, field: str, value: Any
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        session_id = build_matrix(config)[0].session_id
        patch_outcome(service.repository, session_id, **{field: value})

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.conditions[0].outcome is None
        assert detail.conditions[0].outcome_available is False
        assert "condition_outcome_identity_mismatch" in detail.warnings
        assert detail.completeness.result_reconstructable is False
        assert detail.completeness.aggregates_final is False
        assert detail.to_result() is None

    def test_completed_condition_with_execution_failed_outcome_blocks_reconstruction(
        self, service
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        session_id = build_matrix(config)[0].session_id
        patch_outcome(
            service.repository, session_id, status="execution_failed", error="injected"
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert "condition_outcome_state_mismatch" in detail.warnings
        assert detail.conditions[0].outcome is None
        assert detail.completeness.result_reconstructable is False
        assert detail.completeness.aggregates_final is False

    def test_execution_failed_condition_with_outcome_json_blocks_reconstruction(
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
                        "error": "RuntimeError: injected",
                        "simulation_result": None,
                        "classification": None,
                        "goal_check": None,
                        "metrics": None,
                    }
                )
            return outcome

        monkeypatch.setattr(service.runner, "run_condition", with_failure)
        service.run_experiment(config.experiment_id)
        raw = direct_sql(
            service.repository,
            "SELECT outcome_json FROM conditions WHERE session_id = ?",
            (first_id,),
        )[0][0]
        assert raw is None
        # Simulate a contradictory stored outcome on an execution-failed row.
        other_id = build_matrix(config)[1].session_id
        other_raw = direct_sql(
            service.repository,
            "SELECT outcome_json FROM conditions WHERE session_id = ?",
            (other_id,),
        )[0][0]
        row = direct_sql(
            service.repository,
            "SELECT strategy, scenario_id, agent_profile, repetition "
            "FROM conditions WHERE session_id = ?",
            (first_id,),
        )[0]
        payload = json.loads(other_raw)
        payload.update(
            session_id=first_id,
            strategy=row[0],
            scenario_id=row[1],
            agent_profile=row[2],
            repetition=row[3],
        )
        direct_sql(
            service.repository,
            "UPDATE conditions SET outcome_json = ? WHERE session_id = ?",
            (json.dumps(payload), first_id),
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert "condition_outcome_state_mismatch" in detail.warnings
        assert detail.conditions[0].outcome is None
        assert detail.completeness.result_reconstructable is False
        assert detail.completeness.aggregates_final is False


class TestManifestAndCompletionIntegrity:
    def test_manifest_strategy_mismatch_blocks_finality(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        manifest = service.repository.get_manifest(config.experiment_id)
        assert manifest is not None
        payload = manifest.model_dump(mode="json")
        payload["strategies"] = ["permission_only"]
        direct_sql(
            service.repository,
            "UPDATE experiments SET manifest_json = ? WHERE experiment_id = ?",
            (json.dumps(payload), config.experiment_id),
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert "strategy_selection_mismatch" in detail.warnings
        assert detail.completeness.aggregates_final is False
        assert detail.completeness.result_reconstructable is False
        assert detail.to_result() is None

    @pytest.mark.parametrize("manifest_value", ["{not-json", None])
    def test_invalid_or_missing_manifest_blocks_finality(
        self, service, manifest_value: Any
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        direct_sql(
            service.repository,
            "UPDATE experiments SET manifest_json = ? WHERE experiment_id = ?",
            (manifest_value, config.experiment_id),
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.manifest is None
        assert detail.completeness.aggregates_final is False
        assert detail.completeness.result_reconstructable is False

    def test_completed_with_nonterminal_condition_blocks_finality(
        self, service
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        session_id = build_matrix(config)[0].session_id
        direct_sql(
            service.repository,
            "UPDATE conditions SET state = ? WHERE session_id = ?",
            ("PENDING", session_id),
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.completeness.all_conditions_terminal is False
        assert "completed_with_nonterminal_conditions" in detail.warnings
        assert detail.completeness.aggregates_final is False
        assert detail.completeness.result_reconstructable is False
