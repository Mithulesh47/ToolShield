"""Read-only reconciliation tests."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest

from backend.app.experiment import ConditionStatus, ExperimentConfig, build_matrix
from backend.app.persistence import ExperimentRepository, MissingExperimentError
from backend.app.reconciliation import FindingSeverity
from backend.app.schemas import EnforcementStrategy


def config_for(experiment_id: str = "reconcile", **overrides: Any) -> ExperimentConfig:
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


def codes(report: Any) -> set[str]:
    return {item.code for item in report.findings}


class TestReconciliationLifecycle:
    def test_missing_experiment_raises(self, service) -> None:
        with pytest.raises(MissingExperimentError):
            service.reconcile_experiment("missing")

    def test_successful_experiment_has_no_findings(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)

        report = service.reconcile_experiment(config.experiment_id)

        assert report.experiment_id == config.experiment_id
        assert report.findings == ()

    def test_created_experiment_reports_expected_partial_state(self, service) -> None:
        config = config_for()
        service.create_experiment(config)

        report = service.reconcile_experiment(config.experiment_id)

        assert codes(report) == {
            "experiment_not_started",
            "matrix_not_persisted",
            "manifest_unavailable",
            "aggregates_missing",
        }
        assert all(
            item.severity is FindingSeverity.INFO for item in report.findings
        )

    def test_running_partial_execution_is_not_corruption(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        prepared = service.runner.prepare(config)
        service.repository.start_experiment(
            config.experiment_id, prepared.matrix, prepared.manifest
        )
        session_id = prepared.matrix[0].session_id
        service.repository.claim_condition(session_id)
        outcome = service.runner.run_condition(prepared, prepared.matrix[0])
        service.repository.complete_condition(session_id, outcome)

        report = service.reconcile_experiment(config.experiment_id)

        assert "execution_incomplete" in codes(report)
        assert not any(
            item.severity is FindingSeverity.ERROR for item in report.findings
        )

    def test_failed_experiment_partial_data_is_informational(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        prepared = service.runner.prepare(config)
        service.repository.start_experiment(
            config.experiment_id, prepared.matrix, prepared.manifest
        )
        session_id = prepared.matrix[0].session_id
        service.repository.claim_condition(session_id)
        outcome = service.runner.run_condition(prepared, prepared.matrix[0])
        service.repository.complete_condition(session_id, outcome)
        service.repository.mark_experiment_failed(
            config.experiment_id, error="injected failure"
        )

        report = service.reconcile_experiment(config.experiment_id)

        assert "experiment_failed" in codes(report)
        assert "failed_with_partial_data" in codes(report)
        assert all(
            item.severity is not FindingSeverity.ERROR for item in report.findings
        )

    def test_execution_failure_limitation_is_not_corruption(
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

        report = service.reconcile_experiment(config.experiment_id)

        assert "execution_failed_outcome_unavailable" in codes(report)
        assert not any(
            item.severity is FindingSeverity.ERROR for item in report.findings
        )


class TestReconciliationCorruption:
    def test_corrupt_config_blocks_reconstruction_and_finality(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        direct_sql(
            service.repository,
            "UPDATE experiments SET config_json = ? WHERE experiment_id = ?",
            ("{not-json", config.experiment_id),
        )

        report = service.reconcile_experiment(config.experiment_id)
        findings = {item.code: item for item in report.findings}

        assert "invalid_config_json" in findings
        assert "config_unavailable" in findings
        assert findings["invalid_config_json"].severity is FindingSeverity.ERROR
        assert findings["invalid_config_json"].blocks_reconstruction is True
        assert findings["invalid_config_json"].blocks_aggregate_finality is True

    def test_outcome_identity_mismatch_is_detected(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        rows = direct_sql(
            service.repository,
            "SELECT session_id, outcome_json FROM conditions ORDER BY matrix_index",
        )
        direct_sql(
            service.repository,
            "UPDATE conditions SET outcome_json = ? WHERE session_id = ?",
            (rows[1][1], rows[0][0]),
        )

        report = service.reconcile_experiment(config.experiment_id)
        finding = next(
            item
            for item in report.findings
            if item.code == "condition_outcome_identity_mismatch"
        )

        assert finding.severity is FindingSeverity.ERROR
        assert finding.blocks_reconstruction is True

    def test_manifest_strategy_mismatch_is_detected(self, service) -> None:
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

        report = service.reconcile_experiment(config.experiment_id)

        assert "strategy_selection_mismatch" in codes(report)

    def test_completed_with_nonterminal_condition_is_detected(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        direct_sql(
            service.repository,
            "UPDATE conditions SET state = ? WHERE session_id = ?",
            ("PENDING", build_matrix(config)[0].session_id),
        )

        report = service.reconcile_experiment(config.experiment_id)

        assert "completed_with_nonterminal_conditions" in codes(report)
        assert "condition_outcome_state_mismatch" in codes(report)

    def test_running_with_terminal_conditions_is_detected(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        direct_sql(
            service.repository,
            "UPDATE experiments SET status = ? WHERE experiment_id = ?",
            ("RUNNING", config.experiment_id),
        )

        report = service.reconcile_experiment(config.experiment_id)

        assert "running_with_terminal_conditions" in codes(report)

    def test_reconciliation_is_deterministic_and_read_only(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        before = direct_sql(service.repository, "SELECT * FROM experiments")
        first = service.reconcile_experiment(config.experiment_id)
        second = service.reconcile_experiment(config.experiment_id)
        after = direct_sql(service.repository, "SELECT * FROM experiments")

        assert first == second
        assert before == after
