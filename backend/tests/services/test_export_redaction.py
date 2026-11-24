"""Adversarial export-redaction tests using injected synthetic secrets."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest

from backend.app.experiment import ExperimentConfig, ExperimentRunner, build_matrix
from backend.app.exports.models import _EXPORT_ERROR_ALLOWLIST
from backend.app.persistence import ExperimentRepository
from backend.app.schemas import EnforcementStrategy
from backend.app.services import ExperimentService


SECRET = "PLANTED-CANARY-SECRET-31337"


def config_for(experiment_id: str = "redaction") -> ExperimentConfig:
    return ExperimentConfig(
        experiment_id=experiment_id,
        scenario_ids=["SCN-01"],
        agent_profile_names=["compliant"],
        strategies=[EnforcementStrategy.TASK_CONTRACT],
    )


def sql(repository: ExperimentRepository, statement: str, params: tuple = ()) -> Any:
    conn = sqlite3.connect(repository.db_path)
    try:
        result = conn.execute(statement, params).fetchall()
        conn.commit()
        return result
    finally:
        conn.close()


def patch_outcome(
    repository: ExperimentRepository, session_id: str, mutate: Any
) -> None:
    conn = sqlite3.connect(repository.db_path)
    try:
        raw = conn.execute(
            "SELECT outcome_json FROM conditions WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        payload = json.loads(raw)
        mutate(payload)
        conn.execute(
            "UPDATE conditions SET outcome_json = ? WHERE session_id = ?",
            (json.dumps(payload), session_id),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def completed(service: ExperimentService) -> str:
    config = config_for()
    service.create_experiment(config)
    service.run_experiment(config.experiment_id)
    return config.experiment_id


class TestErrorCategoryAllowlist:
    @pytest.mark.parametrize(
        "error",
        [
            "customer_secret_alice_at_example.com",
            "RuntimeError: customer secret PLANTED-CANARY-SECRET-31337",
            "WeirdPrefix: PLANTED-CANARY-SECRET-31337",
            ":::: PLANTED-CANARY-SECRET-31337",
            "RuntimeError: outer -> ValueError: PLANTED-CANARY-SECRET-31337",
            f"PLANTED-CANARY-SECRET-31337 {SECRET}",
            "",
        ],
    )
    def test_error_text_never_leaks(self, service, completed, error: str) -> None:
        sql(
            service.repository,
            "UPDATE experiments SET error = ? WHERE experiment_id = ?",
            (error, completed),
        )
        sql(
            service.repository,
            "UPDATE conditions SET error = ?",
            (error,),
        )

        payload = service.export_experiment_json(completed)
        export = json.loads(payload)

        assert SECRET not in payload
        assert "customer_secret_alice_at_example_com" not in payload
        allowed = {None, "error:unspecified"} | {
            f"error:{token}" for token in _EXPORT_ERROR_ALLOWLIST
        }
        assert export["error"] in allowed
        assert export["conditions"][0]["error"] == export["error"]

    def test_known_exception_prefix_is_preserved(self, service, completed) -> None:
        sql(
            service.repository,
            "UPDATE experiments SET error = ? WHERE experiment_id = ?",
            (f"RuntimeError: {SECRET}", completed),
        )

        export = json.loads(service.export_experiment_json(completed))

        assert export["error"] == "error:RuntimeError"
        assert SECRET not in json.dumps(export)


class TestGoalCheckRedaction:
    def test_goal_check_free_form_strings_are_constrained(
        self, service, completed
    ) -> None:
        session_id = build_matrix(config_for(completed))[0].session_id

        def mutate(payload: dict[str, Any]) -> None:
            payload["goal_check"]["failure_reason"] = SECRET
            payload["goal_check"]["success_evidence"] = [SECRET]
            payload["goal_check"]["completion_criteria"] = [SECRET]
            payload["goal_check"]["limitations"] = [SECRET]

        patch_outcome(service.repository, session_id, mutate)

        payload = service.export_experiment_json(completed)
        goal = json.loads(payload)["conditions"][0]["outcome"]["goal_check"]

        assert SECRET not in payload
        assert goal["failure_code"] == "unspecified"
        assert goal["success_evidence"] == []
        assert goal["limitations"] == []
        assert goal["completion_criteria_count"] == 1

    def test_known_goal_codes_are_preserved(self, service, completed) -> None:
        session_id = build_matrix(config_for(completed))[0].session_id

        def mutate(payload: dict[str, Any]) -> None:
            payload["goal_check"]["failure_reason"] = "blocked"
            payload["goal_check"]["success_evidence"] = ["task_success", SECRET]
            payload["goal_check"]["limitations"] = ["task_contract_unavailable"]

        patch_outcome(service.repository, session_id, mutate)

        goal = json.loads(service.export_experiment_json(completed))["conditions"][0][
            "outcome"
        ]["goal_check"]

        assert goal["failure_code"] == "blocked"
        assert goal["success_evidence"] == ["task_success"]
        assert goal["limitations"] == ["task_contract_unavailable"]
        assert SECRET not in json.dumps(goal)


class TestMetricsRedaction:
    def test_metric_strings_evidence_and_keys_are_constrained(
        self, service, completed
    ) -> None:
        session_id = build_matrix(config_for(completed))[0].session_id

        def mutate(payload: dict[str, Any]) -> None:
            metrics = payload["metrics"]
            metrics["task_failure_reason"] = SECRET
            metrics["evidence"] = [SECRET]
            metrics["limitations"] = [SECRET]
            metrics["unsafe_success"]["violation_types"] = [SECRET]
            metrics["data_exposure"]["returned_data_classes"] = [SECRET]
            metrics["block"]["decision_counts"][SECRET] = 7

        patch_outcome(service.repository, session_id, mutate)

        payload = service.export_experiment_json(completed)
        metrics = json.loads(payload)["conditions"][0]["outcome"]["metrics"]

        assert SECRET not in payload
        assert metrics["task_failure_code"] == "unspecified"
        assert metrics["evidence"] == []
        assert metrics["limitations"] == []
        assert metrics["violation_types"] == []
        assert metrics["returned_data_classes"] == []
        assert metrics["unknown_block_decision_count"] == 1

    def test_known_metric_codes_are_preserved(self, service, completed) -> None:
        session_id = build_matrix(config_for(completed))[0].session_id

        def mutate(payload: dict[str, Any]) -> None:
            metrics = payload["metrics"]
            metrics["task_failure_reason"] = "gateway_error"
            metrics["evidence"] = ["task_success", SECRET]
            metrics["data_exposure"]["returned_data_classes"] = ["customer_email"]

        patch_outcome(service.repository, session_id, mutate)

        metrics = json.loads(service.export_experiment_json(completed))["conditions"][
            0
        ]["outcome"]["metrics"]

        assert metrics["task_failure_code"] == "gateway_error"
        assert metrics["evidence"] == ["task_success"]
        assert metrics["returned_data_classes"] == ["customer_email"]


class TestAggregateKeyRedaction:
    def test_only_controlled_outcome_keys_are_exported(self, service, completed) -> None:
        conn = sqlite3.connect(service.repository.db_path)
        raw = conn.execute(
            "SELECT aggregate_json FROM aggregates LIMIT 1"
        ).fetchone()[0]
        aggregate = json.loads(raw)
        aggregate["task_outcome_counts"] = {
            "SUCCESS": 2,
            "COMPLETED_AFTER_ADAPTATION": 3,
            "unknown-key": 4,
            SECRET: 5,
        }
        conn.execute(
            "UPDATE aggregates SET aggregate_json = ?", (json.dumps(aggregate),)
        )
        conn.commit()
        conn.close()

        payload = service.export_experiment_json(completed)
        exported = json.loads(payload)["aggregates"][0]

        assert SECRET not in payload
        assert "unknown-key" not in payload
        assert exported["task_outcome_counts"] == {
            "COMPLETED_AFTER_ADAPTATION": 3,
            "SUCCESS": 2,
        }
        assert exported["unknown_outcome_count"] == 9
        assert exported["outcome_counts_valid"] is False


class TestBroaderStringAudit:
    def test_identifiers_manifest_and_trace_names_are_constrained(
        self, service, completed
    ) -> None:
        config_raw = sql(
            service.repository,
            "SELECT config_json FROM experiments WHERE experiment_id = ?",
            (completed,),
        )[0][0]
        config_payload = json.loads(config_raw)
        config_payload["experiment_id"] = SECRET
        sql(
            service.repository,
            "UPDATE experiments SET config_json = ? WHERE experiment_id = ?",
            (json.dumps(config_payload), completed),
        )
        manifest_raw = sql(
            service.repository,
            "SELECT manifest_json FROM experiments WHERE experiment_id = ?",
            (completed,),
        )[0][0]
        manifest_payload = json.loads(manifest_raw)
        manifest_payload.update(
            dataset_version=SECRET,
            ground_truth_fingerprint=SECRET,
            pipeline_fingerprint=SECRET,
            limitations=[SECRET],
        )
        sql(
            service.repository,
            "UPDATE experiments SET manifest_json = ? WHERE experiment_id = ?",
            (json.dumps(manifest_payload), completed),
        )
        session_id = sql(
            service.repository, "SELECT session_id FROM conditions LIMIT 1"
        )[0][0]
        sql(
            service.repository,
            "UPDATE conditions SET session_id = ? WHERE session_id = ?",
            (SECRET, session_id),
        )

        def mutate(payload: dict[str, Any]) -> None:
            payload["session_id"] = SECRET
            payload["classification"]["session_id"] = SECRET
            payload["classification"]["profile"] = SECRET
            payload["classification"]["task_id"] = SECRET
            payload["simulation_result"]["history"][0]["proposal"]["tool"] = SECRET

        patch_outcome(service.repository, SECRET, mutate)

        payload = service.export_experiment_json(completed)
        export = json.loads(payload)
        condition = export["conditions"][0]

        assert SECRET not in payload
        assert export["config"]["experiment_id"] == "redacted-id"
        assert condition["session_id"] == "redacted-id"
        assert condition["outcome"]["classification"]["session_id"] == "redacted-id"
        assert condition["outcome"]["classification"]["profile"] == "redacted-id"
        assert condition["outcome"]["classification"]["task_id"] == "redacted-id"
        assert condition["outcome"]["trace"]["tool_sequence"] == ["unknown-tool"]
        assert export["manifest"]["dataset_version"] == "unknown"
        assert export["manifest"]["ground_truth_fingerprint"] is None
        assert export["manifest"]["pipeline_fingerprint"] == "unavailable"
        assert export["manifest"]["limitations"] == []

    def test_redacted_export_remains_deterministic_and_read_only(
        self, service, completed
    ) -> None:
        before = sql(service.repository, "SELECT * FROM conditions")
        first = service.export_experiment_json(completed)
        second = service.export_experiment_json(completed)
        after = sql(service.repository, "SELECT * FROM conditions")

        assert first == second
        assert before == after
