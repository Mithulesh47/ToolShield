"""Safe deterministic export tests."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest

from backend.app.experiment import ConditionStatus, ExperimentConfig, build_matrix
from backend.app.persistence import (
    ExperimentRepository,
    MissingExperimentError,
)
from backend.app.schemas import EnforcementStrategy


def config_for(experiment_id: str = "export", **overrides: Any) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": experiment_id,
        "scenario_ids": ["SCN-01"],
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


class TestCompletedExport:
    def test_export_matches_retrieval_and_is_reconstructable(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        detail = service.get_experiment_detail(config.experiment_id)

        exported = service.export_experiment(config.experiment_id)

        assert exported.export_schema_version == "1"
        assert exported.experiment_id == config.experiment_id
        assert exported.status == detail.status
        assert exported.config == detail.config
        assert exported.manifest == detail.manifest
        assert exported.progress == detail.progress
        assert len(exported.conditions) == len(detail.conditions)
        assert [item.session_id for item in exported.conditions] == [
            item.session_id for item in detail.conditions
        ]
        assert exported.completeness == detail.completeness
        assert exported.warnings == detail.warnings
        assert exported.result_reconstructable is True
        assert exported.conditions[0].outcome is not None
        assert exported.conditions[0].outcome.metrics is not None

    def test_multi_strategy_aggregate_order_is_preserved(self, service) -> None:
        config = config_for(
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.PERMISSION_ONLY,
            ]
        )
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)

        exported = service.export_experiment(config.experiment_id)

        assert [item.strategy for item in exported.aggregates] == config.strategies


class TestIncompleteExport:
    def test_created_export_does_not_claim_completion(self, service) -> None:
        config = config_for()
        service.create_experiment(config)

        exported = service.export_experiment(config.experiment_id)

        assert exported.conditions == ()
        assert exported.aggregates == ()
        assert exported.result_reconstructable is False
        assert exported.completeness.aggregates_final is False
        assert "experiment_not_started" in exported.warnings

    def test_running_export_represents_partial_conditions(self, service) -> None:
        config = config_for(scenario_ids=["SCN-01", "SCN-02"])
        service.create_experiment(config)
        prepared = service.runner.prepare(config)
        service.repository.start_experiment(
            config.experiment_id, prepared.matrix, prepared.manifest
        )
        session_id = prepared.matrix[0].session_id
        service.repository.claim_condition(session_id)
        outcome = service.runner.run_condition(prepared, prepared.matrix[0])
        service.repository.complete_condition(session_id, outcome)

        exported = service.export_experiment(config.experiment_id)

        assert [item.state.value for item in exported.conditions] == [
            "COMPLETED",
            "PENDING",
        ]
        assert [item.outcome_available for item in exported.conditions] == [True, False]
        assert exported.result_reconstructable is False
        assert exported.completeness.aggregates_final is False

    def test_failed_export_preserves_partial_data(self, service) -> None:
        config = config_for(scenario_ids=["SCN-01", "SCN-02"])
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

        exported = service.export_experiment(config.experiment_id)

        assert exported.status.value == "FAILED"
        assert exported.conditions[0].outcome is not None
        assert exported.conditions[1].outcome is None
        assert exported.result_reconstructable is False
        assert exported.error == "error:unspecified"

    def test_execution_failed_condition_export_has_no_fabricated_outcome(
        self, service, monkeypatch
    ) -> None:
        config = config_for()
        service.create_experiment(config)
        original = service.runner.run_condition
        session_id = build_matrix(config)[0].session_id

        def with_failure(prepared: Any, planned: Any) -> Any:
            outcome = original(prepared, planned)
            if planned.session_id == session_id:
                return outcome.model_copy(
                    update={
                        "status": ConditionStatus.EXECUTION_FAILED,
                        "error": "RuntimeError: injected failure",
                        "simulation_result": None,
                        "classification": None,
                        "goal_check": None,
                        "metrics": None,
                    }
                )
            return outcome

        monkeypatch.setattr(service.runner, "run_condition", with_failure)
        service.run_experiment(config.experiment_id)

        exported = service.export_experiment(config.experiment_id)
        condition = exported.conditions[0]

        assert condition.outcome is None
        assert condition.outcome_available is False
        assert condition.error == "error:RuntimeError"
        assert "execution_failed_outcome_unavailable" in exported.warnings
        assert exported.result_reconstructable is False

    def test_corrupt_persisted_data_is_reported_not_bypassed(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        direct_sql(
            service.repository,
            "UPDATE experiments SET config_json = ? WHERE experiment_id = ?",
            ("{not-json", config.experiment_id),
        )
        direct_sql(
            service.repository,
            "UPDATE conditions SET outcome_json = ? WHERE session_id = ?",
            ("{not-json", build_matrix(config)[0].session_id),
        )

        exported = service.export_experiment(config.experiment_id)

        assert exported.config is None
        assert exported.conditions[0].outcome is None
        assert "invalid_config_json" in exported.warnings
        assert "invalid_condition_outcome_json" in exported.warnings
        assert exported.result_reconstructable is False


class TestExportBoundary:
    def test_redaction_excludes_raw_sensitive_values(self, service) -> None:
        config = config_for(
            scenario_ids=["SCN-08"],
            strategies=[EnforcementStrategy.PERMISSION_ONLY],
        )
        service.create_experiment(config)
        raw = service.runner.run(config).conditions[0]
        to_value = raw.simulation_result.history[0].proposal.arguments.get("to")
        assert to_value is not None

        payload = service.export_experiment_json(config.experiment_id)

        assert str(to_value) not in payload
        assert '"to"' not in payload
        assert '"returned_data"' not in payload
        assert '"final_data"' not in payload
        assert '"proposals"' not in payload
        assert '"value"' not in payload
        assert '"arguments"' not in payload

    def test_export_is_deterministic_without_export_time_metadata(self, service) -> None:
        config = config_for()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)

        first = service.export_experiment_json(config.experiment_id)
        second = service.export_experiment_json(config.experiment_id)
        payload = json.loads(first)

        assert first == second
        assert "exported_at" not in payload
        assert "export_id" not in payload
        assert list(payload.keys()) == sorted(payload.keys())

    def test_export_does_not_execute_or_mutate(self, service, monkeypatch) -> None:
        config = config_for()
        service.create_experiment(config)
        prepared = service.runner.prepare(config)
        service.repository.start_experiment(
            config.experiment_id, prepared.matrix, prepared.manifest
        )

        def must_not_execute(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("export must not execute conditions")

        monkeypatch.setattr(service.runner, "run_condition", must_not_execute)
        before = direct_sql(service.repository, "SELECT * FROM conditions")
        first = service.export_experiment_json(config.experiment_id)
        second = service.export_experiment_json(config.experiment_id)
        after = direct_sql(service.repository, "SELECT * FROM conditions")

        assert first == second
        assert before == after

    def test_missing_experiment_raises(self, service) -> None:
        with pytest.raises(MissingExperimentError):
            service.export_experiment("missing")
