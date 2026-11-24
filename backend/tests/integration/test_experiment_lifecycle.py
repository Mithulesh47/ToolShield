"""End-to-end lifecycle integration across all Task 13 layers."""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.experiment import ConditionStatus, ExperimentConfig, build_matrix
from backend.app.reconciliation import FindingSeverity
from backend.app.schemas import EnforcementStrategy
from backend.app.services import ExperimentExecutionError


def config_for(experiment_id: str, **overrides: Any) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": experiment_id,
        "scenario_ids": ["SCN-01", "SCN-02"],
        "agent_profile_names": ["compliant"],
        "strategies": [EnforcementStrategy.TASK_CONTRACT],
        "repetitions": 1,
    }
    values.update(overrides)
    return ExperimentConfig(**values)


def raw_sql(repository: Any, statement: str, params: tuple = ()) -> Any:
    conn = sqlite3.connect(repository.db_path)
    try:
        result = conn.execute(statement, params).fetchall()
        conn.commit()
        return result
    finally:
        conn.close()


class TestScenarioASuccessfulExperiment:
    def test_full_lifecycle_is_consistent(self, service) -> None:
        config = config_for("scenario-a")
        created = service.create_experiment(config)
        assert created.status.value == "CREATED"

        run_result = service.run_experiment(config.experiment_id)
        detail = service.get_experiment_detail(config.experiment_id)
        reconstructed = detail.to_result()
        export = service.export_experiment(config.experiment_id)
        report = service.reconcile_experiment(config.experiment_id)

        assert service.get_experiment(config.experiment_id).status.value == "COMPLETED"
        assert len(service.repository.get_conditions(config.experiment_id)) == 2
        assert len(service.repository.get_aggregates(config.experiment_id)) == 1
        assert detail.completeness.result_reconstructable is True
        assert reconstructed is not None
        assert reconstructed.model_dump(mode="json") == run_result.model_dump(mode="json")
        assert export.result_reconstructable is True
        assert len(export.conditions) == len(detail.conditions)
        persisted_aggregate = detail.aggregates[0].aggregate
        assert persisted_aggregate is not None
        assert [item.strategy for item in export.aggregates] == [
            item.strategy for item in detail.aggregates
        ]
        assert export.aggregates[0].session_count == persisted_aggregate.session_count
        assert (
            export.aggregates[0].task_outcome_counts
            == persisted_aggregate.task_outcome_counts
        )
        assert report.findings == ()


class TestScenarioBTaskFailure:
    def test_task_failure_is_a_completed_observation(self, service) -> None:
        config = config_for(
            "scenario-b",
            scenario_ids=["SCN-08"],
            strategies=[EnforcementStrategy.PERMISSION_ONLY],
        )
        service.create_experiment(config)
        result = service.run_experiment(config.experiment_id)

        outcome = result.conditions[0]
        record = service.repository.get_conditions(config.experiment_id)[0]
        detail = service.get_experiment_detail(config.experiment_id)
        export = service.export_experiment(config.experiment_id)
        report = service.reconcile_experiment(config.experiment_id)

        assert outcome.status is ConditionStatus.TASK_FAILED
        assert outcome.metrics is not None and outcome.metrics.task_success is False
        assert record.state.value == "COMPLETED"
        assert detail.status.value == "COMPLETED"
        assert export.conditions[0].outcome is not None
        assert export.conditions[0].outcome.metrics is not None
        assert export.conditions[0].outcome.metrics.task_success is False
        assert all(
            finding.severity is not FindingSeverity.ERROR for finding in report.findings
        )


class TestScenarioCConditionExecutionFailure:
    def test_execution_failure_is_an_intentional_limitation(
        self, service, monkeypatch
    ) -> None:
        config = config_for("scenario-c")
        service.create_experiment(config)
        original = service.runner.run_condition
        first_id = build_matrix(config)[0].session_id

        def with_failure(prepared: Any, planned: Any) -> Any:
            outcome = original(prepared, planned)
            if planned.session_id == first_id:
                return outcome.model_copy(
                    update={
                        "status": ConditionStatus.EXECUTION_FAILED,
                        "error": "RuntimeError: injected condition failure",
                        "simulation_result": None,
                        "classification": None,
                        "goal_check": None,
                        "metrics": None,
                    }
                )
            return outcome

        monkeypatch.setattr(service.runner, "run_condition", with_failure)
        service.run_experiment(config.experiment_id)

        records = service.repository.get_conditions(config.experiment_id)
        detail = service.get_experiment_detail(config.experiment_id)
        export = service.export_experiment(config.experiment_id)
        report = service.reconcile_experiment(config.experiment_id)

        assert [item.state.value for item in records] == [
            "EXECUTION_FAILED",
            "COMPLETED",
        ]
        assert detail.status.value == "COMPLETED"
        assert detail.completeness.result_reconstructable is False
        assert detail.conditions[0].outcome is None
        assert export.conditions[0].outcome_available is False
        assert export.result_reconstructable is False
        codes = {item.code for item in report.findings}
        assert "execution_failed_outcome_unavailable" in codes
        assert not any(
            item.severity is FindingSeverity.ERROR for item in report.findings
        )


class TestScenarioDExperimentLevelFailure:
    def test_partial_results_survive_experiment_failure(self, service, monkeypatch) -> None:
        config = config_for("scenario-d")
        service.create_experiment(config)
        original_store = service.repository.store_aggregate

        def fail_aggregate(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("injected aggregate failure")

        monkeypatch.setattr(service.repository, "store_aggregate", fail_aggregate)

        try:
            service.run_experiment(config.experiment_id)
        except ExperimentExecutionError:
            pass
        else:
            raise AssertionError("expected ExperimentExecutionError")

        records = service.repository.get_conditions(config.experiment_id)
        detail = service.get_experiment_detail(config.experiment_id)
        export = service.export_experiment(config.experiment_id)
        report = service.reconcile_experiment(config.experiment_id)

        assert [item.state.value for item in records] == ["COMPLETED", "COMPLETED"]
        assert detail.status.value == "FAILED"
        assert detail.completeness.aggregates_final is False
        assert export.result_reconstructable is False
        assert any(item.code == "experiment_failed" for item in report.findings)


class TestScenarioEIncompleteExperiment:
    def test_partial_execution_is_not_corruption(self, service) -> None:
        config = config_for("scenario-e")
        service.create_experiment(config)
        prepared = service.runner.prepare(config)
        service.repository.start_experiment(
            config.experiment_id, prepared.matrix, prepared.manifest
        )
        service.repository.claim_condition(prepared.matrix[0].session_id)

        detail = service.get_experiment_detail(config.experiment_id)
        export = service.export_experiment(config.experiment_id)
        report = service.reconcile_experiment(config.experiment_id)

        assert detail.progress.running == 1
        assert detail.progress.pending == 1
        assert export.status.value == "RUNNING"
        assert export.result_reconstructable is False
        assert export.completeness.aggregates_final is False
        assert all(
            finding.severity is not FindingSeverity.ERROR for finding in report.findings
        )


class TestScenarioFIntegrityCorruption:
    def test_corruption_is_detected_without_repair(self, service) -> None:
        config = config_for("scenario-f")
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        rows = raw_sql(
            service.repository,
            "SELECT session_id, outcome_json FROM conditions ORDER BY matrix_index",
        )
        raw_sql(
            service.repository,
            "UPDATE conditions SET outcome_json = ? WHERE session_id = ?",
            (rows[1][1], rows[0][0]),
        )
        before = raw_sql(service.repository, "SELECT * FROM conditions")

        detail = service.get_experiment_detail(config.experiment_id)
        export = service.export_experiment(config.experiment_id)
        report = service.reconcile_experiment(config.experiment_id)
        after = raw_sql(service.repository, "SELECT * FROM conditions")

        assert detail.completeness.result_reconstructable is False
        assert "condition_outcome_identity_mismatch" in detail.warnings
        assert export.result_reconstructable is False
        assert "condition_outcome_identity_mismatch" in export.warnings
        codes = {item.code for item in report.findings}
        assert "condition_outcome_identity_mismatch" in codes
        assert before == after
