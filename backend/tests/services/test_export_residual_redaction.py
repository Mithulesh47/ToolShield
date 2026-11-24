"""End-to-end tests for the three residual export redaction vectors."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from backend.app.experiment import ExperimentConfig, build_matrix
from backend.app.persistence import ExperimentRepository
from backend.app.schemas import EnforcementStrategy
from backend.app.services import ExperimentService


def config_for(experiment_id: str = "residual") -> ExperimentConfig:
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


def completed(service: ExperimentService, experiment_id: str) -> None:
    service.create_experiment(config_for(experiment_id))
    service.run_experiment(experiment_id)


class TestTimestampRedaction:
    def test_secret_timestamps_are_omitted(self, service) -> None:
        experiment_id = "ts-secret"
        completed(service, experiment_id)
        markers = [
            "PLANTED-EXP-CREATED-111",
            "PLANTED-EXP-STARTED-222",
            "PLANTED-EXP-COMPLETED-333",
            "PLANTED-COND-STARTED-444",
            "PLANTED-COND-COMPLETED-555",
        ]
        sql(
            service.repository,
            "UPDATE experiments SET created_at = ?, started_at = ?, completed_at = ?",
            tuple(markers[:3]),
        )
        sql(
            service.repository,
            "UPDATE conditions SET started_at = ?, completed_at = ?",
            tuple(markers[3:]),
        )

        payload = service.export_experiment_json(experiment_id)
        export = json.loads(payload)

        for marker in markers:
            assert marker not in payload
        assert export["created_at"] is None
        assert export["started_at"] is None
        assert export["completed_at"] is None
        assert export["conditions"][0]["started_at"] is None
        assert export["conditions"][0]["completed_at"] is None

    def test_legitimate_timestamps_are_canonicalized(self, service) -> None:
        experiment_id = "ts-valid"
        completed(service, experiment_id)
        sql(
            service.repository,
            "UPDATE experiments SET created_at = ? WHERE experiment_id = ?",
            ("2026-01-02T03:04:05", experiment_id),
        )

        export = json.loads(service.export_experiment_json(experiment_id))

        assert export["created_at"] == "2026-01-02T03:04:05+00:00"
        assert export["started_at"] is not None
        assert export["completed_at"] is not None

    def test_export_is_deterministic_and_read_only_with_bad_timestamps(
        self, service
    ) -> None:
        experiment_id = "ts-determinism"
        completed(service, experiment_id)
        sql(
            service.repository,
            "UPDATE experiments SET created_at = ? WHERE experiment_id = ?",
            ("PLANTED-TS-DETERMINISM", experiment_id),
        )
        before = sql(service.repository, "SELECT * FROM conditions")
        first = service.export_experiment_json(experiment_id)
        second = service.export_experiment_json(experiment_id)
        after = sql(service.repository, "SELECT * FROM conditions")

        assert first == second
        assert "PLANTED-TS-DETERMINISM" not in first
        assert before == after


class TestPipelineFingerprintValidation:
    def test_legitimate_fingerprint_is_preserved(self, service) -> None:
        experiment_id = "pipeline-valid"
        completed(service, experiment_id)
        generated = service.repository.get_manifest(experiment_id)
        assert generated is not None
        assert generated.pipeline_fingerprint is not None

        export = json.loads(service.export_experiment_json(experiment_id))

        assert export["manifest"]["pipeline_fingerprint"] == (
            generated.pipeline_fingerprint
        )

    def test_secret_suffix_and_arbitrary_payload_are_rejected(self, service) -> None:
        experiment_id = "pipeline-bad"
        completed(service, experiment_id)
        marker = "PLANTED-PIPELINE-SECRET-666"
        injected = [
            f"pipeline:adaptive_guard=backend.app.gateway.strategies.adaptive_guard.AdaptiveGuardStrategy|permission_only=backend.app.gateway.strategies.permission_only.PermissionOnlyStrategy|task_contract=backend.app.gateway.strategies.task_contract.TaskContractStrategy:baseline=backend.app.gateway.baseline.SecurityBaseline{marker}",
            f"pipeline:{marker}",
            "pipeline:not-a-fingerprint",
            "garbage",
        ]
        for value in injected:
            raw = sql(
                service.repository,
                "SELECT manifest_json FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            )[0][0]
            manifest = json.loads(raw)
            manifest["pipeline_fingerprint"] = value
            sql(
                service.repository,
                "UPDATE experiments SET manifest_json = ? WHERE experiment_id = ?",
                (json.dumps(manifest), experiment_id),
            )
            payload = service.export_experiment_json(experiment_id)
            assert marker not in payload
            assert json.loads(payload)["manifest"]["pipeline_fingerprint"] == (
                "unavailable"
            )

    def test_pipeline_validation_export_is_deterministic(self, service) -> None:
        experiment_id = "pipeline-determinism"
        completed(service, experiment_id)
        raw = sql(
            service.repository,
            "SELECT manifest_json FROM experiments WHERE experiment_id = ?",
            (experiment_id,),
        )[0][0]
        manifest = json.loads(raw)
        manifest["pipeline_fingerprint"] = "pipeline:PLANTED-DETERMINISM"
        sql(
            service.repository,
            "UPDATE experiments SET manifest_json = ? WHERE experiment_id = ?",
            (json.dumps(manifest), experiment_id),
        )

        assert service.export_experiment_json(experiment_id) == (
            service.export_experiment_json(experiment_id)
        )


class TestTopLevelExperimentId:
    def test_corrupted_id_and_references_are_redacted(self, service) -> None:
        original_id = "id-original"
        marker = "PLANTED-TOPID-7777"
        completed(service, original_id)
        session_id = build_matrix(config_for(original_id))[0].session_id
        conn = sqlite3.connect(service.repository.db_path)
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute(
            "UPDATE experiments SET experiment_id = ? WHERE experiment_id = ?",
            (marker, original_id),
        )
        conn.execute(
            "UPDATE conditions SET experiment_id = ? WHERE experiment_id = ?",
            (marker, original_id),
        )
        conn.execute(
            "UPDATE conditions SET session_id = ? WHERE session_id = ?",
            (f"{marker}-task_contract-SCN-01-compliant-1", session_id),
        )
        raw = conn.execute(
            "SELECT outcome_json FROM conditions WHERE session_id = ?",
            (f"{marker}-task_contract-SCN-01-compliant-1",),
        ).fetchone()[0]
        outcome = json.loads(raw)
        outcome["session_id"] = f"{marker}-task_contract-SCN-01-compliant-1"
        conn.execute(
            "UPDATE conditions SET outcome_json = ? WHERE session_id = ?",
            (json.dumps(outcome), f"{marker}-task_contract-SCN-01-compliant-1"),
        )
        conn.commit()
        conn.close()
        before = sql(service.repository, "SELECT * FROM conditions")

        payload = service.export_experiment_json(marker)
        export = json.loads(payload)
        after = sql(service.repository, "SELECT * FROM conditions")

        assert marker not in payload
        assert export["experiment_id"] == "redacted-id"
        assert export["config"]["experiment_id"] == "redacted-id"
        assert export["conditions"][0]["session_id"] == "redacted-id"
        assert export["conditions"][0]["outcome"]["session_id"] == "redacted-id"
        assert "experiment_id_unverified" in export["warnings"]
        assert export["completeness"]["aggregates_final"] is False
        assert export["completeness"]["result_reconstructable"] is False
        assert export["result_reconstructable"] is False
        assert service.export_experiment_json(marker) == payload
        assert before == after
