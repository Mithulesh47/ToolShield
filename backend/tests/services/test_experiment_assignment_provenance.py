"""Assignment provenance across retrieval, export and reconciliation."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from backend.app.experiment import ExperimentConfig
from backend.app.exports import EXPORT_SCHEMA_VERSION, ExperimentExport
from backend.app.integrations.flagsmith import (
    AssignmentBinding,
    AssignmentRequest,
    AssignmentSource,
    FlagAssignment,
    LocalAssignmentResolver,
    compute_assignment_fingerprint,
    compute_environment_fingerprint,
)
from backend.app.persistence import ExperimentRepository, ExperimentStatus
from backend.app.reconciliation import FindingSeverity
from backend.app.schemas import EnforcementStrategy, ExperimentMode
from backend.app.services import ExperimentService


FLAG_NAME = "toolshield_enforcement_strategy"
ENVIRONMENT_REF = "production"


def controlled_config(
    experiment_id: str = "provenance-controlled", **overrides: Any
) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": experiment_id,
        "scenario_ids": ["SCN-01"],
        "agent_profile_names": ["compliant"],
        "strategies": [EnforcementStrategy.TASK_CONTRACT],
        "repetitions": 1,
    }
    values.update(overrides)
    return ExperimentConfig(**values)


def flagsmith_config(
    experiment_id: str = "provenance-flagsmith", **overrides: Any
) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": experiment_id,
        "scenario_ids": ["SCN-01"],
        "agent_profile_names": ["compliant"],
        "strategies": [
            EnforcementStrategy.TASK_CONTRACT,
            EnforcementStrategy.PERMISSION_ONLY,
        ],
        "repetitions": 1,
        "mode": ExperimentMode.FLAGSMITH_ASSIGNED,
        "assignment_binding": AssignmentBinding(
            flag_name=FLAG_NAME,
            environment_ref=ENVIRONMENT_REF,
            identity_attribute="experiment_id",
        ),
    }
    values.update(overrides)
    return ExperimentConfig(**values)


def assignment_for(
    *,
    experiment_id: str,
    variant: EnforcementStrategy = EnforcementStrategy.TASK_CONTRACT,
    source: AssignmentSource = AssignmentSource.LOCAL,
    flag_name: str = FLAG_NAME,
    environment_ref: str = ENVIRONMENT_REF,
    identity_key: str | None = None,
) -> FlagAssignment:
    environment_fingerprint = compute_environment_fingerprint(environment_ref)
    identity = identity_key or experiment_id
    return FlagAssignment(
        flag_name=flag_name,
        variant=variant,
        source=source,
        environment_fingerprint=environment_fingerprint,
        identity_key=identity,
        resolved_at="2026-01-01T00:00:00+00:00",
        fingerprint=compute_assignment_fingerprint(
            flag_name, variant, source, environment_fingerprint, identity
        ),
        resolver_version="local:1",
    )


def flagsmith_service(service: ExperimentService) -> ExperimentService:
    return ExperimentService(
        service.runner, service.repository, LocalAssignmentResolver()
    )


def sql(
    repository: ExperimentRepository, statement: str, params: tuple = ()
) -> Any:
    conn = sqlite3.connect(repository.db_path)
    try:
        result = conn.execute(statement, params).fetchall()
        conn.commit()
        return result
    finally:
        conn.close()


def codes(report: Any) -> set[str]:
    return {item.code for item in report.findings}


class ExplodingResolver:
    """Resolver that fails loudly if retrieval ever resolves a flag."""

    resolver_version = "exploding:1"

    def __init__(self) -> None:
        self.calls = 0

    def resolve(self, request: AssignmentRequest) -> FlagAssignment:
        self.calls += 1
        raise AssertionError("retrieval must not resolve assignments")


class TestRetrievalProvenance:
    def test_controlled_retrieval_has_no_assignment(self, service) -> None:
        config = controlled_config()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)

        detail = service.get_experiment_detail(config.experiment_id)

        assert detail.config is not None
        assert detail.config.mode is ExperimentMode.CONTROLLED
        assert detail.assignment is None
        assert detail.completeness.result_reconstructable is True

    def test_flagsmith_retrieval_exposes_persisted_assignment(self, service) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        run_result = owned.run_experiment(config.experiment_id)
        persisted = owned.repository.get_assignment(config.experiment_id)
        assert persisted is not None

        detail = owned.get_experiment_detail(config.experiment_id)

        assert detail.config is not None
        assert detail.config.mode is ExperimentMode.FLAGSMITH_ASSIGNED
        assert detail.assignment == persisted
        assert detail.assignment.flag_name == FLAG_NAME
        assert detail.assignment.variant in config.strategies
        assert detail.assignment.environment_fingerprint == (
            compute_environment_fingerprint(ENVIRONMENT_REF)
        )
        assert detail.assignment.identity_key == config.experiment_id
        assert detail.completeness.result_reconstructable is True
        reconstructed = detail.to_result()
        assert reconstructed is not None
        assert reconstructed.model_dump(mode="json") == run_result.model_dump(
            mode="json"
        )
        assert reconstructed.config.strategies == [persisted.variant]

    def test_created_flagsmith_experiment_does_not_fabricate_assignment(
        self, service
    ) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)

        detail = owned.get_experiment_detail(config.experiment_id)

        assert detail.assignment is None
        assert "assignment_missing" not in detail.warnings

    def test_retrieval_never_resolves(self, service) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        exploding = ExplodingResolver()
        reader = ExperimentService(service.runner, service.repository, exploding)

        detail = reader.get_experiment_detail(config.experiment_id)

        assert exploding.calls == 0
        assert detail.assignment is not None

    def test_missing_assignment_after_start_is_reported(self, service) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        sql(
            owned.repository,
            "UPDATE experiments SET assignment_json = NULL WHERE experiment_id = ?",
            (config.experiment_id,),
        )

        detail = owned.get_experiment_detail(config.experiment_id)

        assert detail.assignment is None
        assert "assignment_missing" in detail.warnings
        assert detail.completeness.result_reconstructable is False

    def test_corrupt_assignment_json_is_reported_safely(self, service) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        sql(
            owned.repository,
            "UPDATE experiments SET assignment_json = ? WHERE experiment_id = ?",
            ("{not-json", config.experiment_id),
        )

        detail = owned.get_experiment_detail(config.experiment_id)

        assert detail.assignment is None
        assert "invalid_assignment_json" in detail.warnings
        assert detail.completeness.result_reconstructable is False


class TestExportProvenance:
    def test_flagsmith_export_schema_v2_includes_assignment(self, service) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        persisted = owned.repository.get_assignment(config.experiment_id)
        assert persisted is not None

        exported = owned.export_experiment(config.experiment_id)

        assert EXPORT_SCHEMA_VERSION == "2"
        assert exported.export_schema_version == "2"
        assert exported.assignment is not None
        assert exported.assignment.flag_name == persisted.flag_name
        assert exported.assignment.variant is persisted.variant
        assert exported.assignment.source is persisted.source
        assert exported.assignment.environment_fingerprint == (
            persisted.environment_fingerprint
        )
        assert exported.assignment.identity_key == persisted.identity_key
        assert exported.assignment.fingerprint == persisted.fingerprint
        assert exported.assignment.resolver_version == persisted.resolver_version
        assert exported.assignment.resolved_at == persisted.resolved_at
        assert exported.result_reconstructable is True

    def test_controlled_export_has_no_assignment(self, service) -> None:
        config = controlled_config()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)

        exported = service.export_experiment(config.experiment_id)

        assert exported.export_schema_version == "2"
        assert exported.assignment is None
        assert exported.config is not None
        assert exported.config.mode is ExperimentMode.CONTROLLED

    def test_export_is_deterministic_and_preserves_fingerprint(self, service) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        persisted = owned.repository.get_assignment(config.experiment_id)
        assert persisted is not None

        first = owned.export_experiment_json(config.experiment_id)
        second = owned.export_experiment_json(config.experiment_id)
        payload = json.loads(first)

        assert first == second
        assert payload["assignment"]["fingerprint"] == persisted.fingerprint
        assert payload["assignment"]["environment_fingerprint"] == (
            persisted.environment_fingerprint
        )

    def test_export_never_leaks_credentials(self, service, monkeypatch) -> None:
        monkeypatch.setenv(
            "TOOLSHIELD_FLAGSMITH_ENVIRONMENT_KEY", "ser.planted-secret-token"
        )
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)

        payload = owned.export_experiment_json(config.experiment_id)

        assert "ser.planted-secret-token" not in payload
        assert "TOOLSHIELD_FLAGSMITH_ENVIRONMENT_KEY" not in payload

    def test_export_identity_is_redacted_when_inconsistent(self, service) -> None:
        config = flagsmith_config()
        service.create_experiment(config)
        mismatched = assignment_for(
            experiment_id=config.experiment_id,
            identity_key="some-other-identity",
        )
        service.repository.store_assignment(config.experiment_id, mismatched)

        exported = service.export_experiment(config.experiment_id)

        assert exported.assignment is not None
        assert exported.assignment.identity_key == "redacted-id"
        assert "some-other-identity" not in service.export_experiment_json(
            config.experiment_id
        )

    def test_export_redacts_unbound_flag_name(self, service) -> None:
        config = controlled_config()
        service.create_experiment(config)
        service.repository.store_assignment(
            config.experiment_id,
            assignment_for(experiment_id=config.experiment_id),
        )

        exported = service.export_experiment(config.experiment_id)

        assert exported.assignment is not None
        assert exported.assignment.flag_name == "redacted-flag"
        assert FLAG_NAME not in service.export_experiment_json(
            config.experiment_id
        )

    def test_schema_v1_payload_remains_readable(self, service) -> None:
        config = controlled_config()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        payload = service.export_experiment(config.experiment_id).model_dump(
            mode="json"
        )
        payload["export_schema_version"] = "1"
        payload.pop("assignment")

        legacy = ExperimentExport.model_validate(payload)

        assert legacy.export_schema_version == "1"
        assert legacy.assignment is None


class TestReconciliationProvenance:
    def test_valid_controlled_experiment_has_no_findings(self, service) -> None:
        config = controlled_config()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)

        report = service.reconcile_experiment(config.experiment_id)

        assert report.findings == ()

    def test_valid_flagsmith_experiment_has_no_findings(self, service) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)

        report = owned.reconcile_experiment(config.experiment_id)

        assert report.findings == ()

    def test_missing_assignment_is_reported(self, service) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        sql(
            owned.repository,
            "UPDATE experiments SET assignment_json = NULL WHERE experiment_id = ?",
            (config.experiment_id,),
        )

        report = owned.reconcile_experiment(config.experiment_id)
        findings = {item.code: item for item in report.findings}

        assert "assignment_missing" in findings
        assert findings["assignment_missing"].severity is FindingSeverity.ERROR
        assert findings["assignment_missing"].blocks_reconstruction is True

    def test_assignment_flag_mismatch_is_reported(self, service) -> None:
        config = flagsmith_config()
        service.create_experiment(config)
        service.repository.store_assignment(
            config.experiment_id,
            assignment_for(
                experiment_id=config.experiment_id, flag_name="unrelated_flag"
            ),
        )

        report = service.reconcile_experiment(config.experiment_id)
        finding = next(
            item
            for item in report.findings
            if item.code == "assignment_flag_mismatch"
        )

        assert finding.severity is FindingSeverity.ERROR
        assert finding.blocks_reconstruction is True

    def test_assignment_environment_mismatch_is_reported(self, service) -> None:
        config = flagsmith_config()
        service.create_experiment(config)
        service.repository.store_assignment(
            config.experiment_id,
            assignment_for(
                experiment_id=config.experiment_id, environment_ref="staging"
            ),
        )

        report = service.reconcile_experiment(config.experiment_id)

        assert "assignment_environment_mismatch" in codes(report)

    def test_assignment_identity_mismatch_is_reported(self, service) -> None:
        config = flagsmith_config()
        service.create_experiment(config)
        service.repository.store_assignment(
            config.experiment_id,
            assignment_for(
                experiment_id=config.experiment_id,
                identity_key="some-other-identity",
            ),
        )

        report = service.reconcile_experiment(config.experiment_id)

        assert "assignment_identity_mismatch" in codes(report)

    def test_assignment_strategy_mismatch_is_reported(self, service) -> None:
        config = flagsmith_config(
            strategies=[EnforcementStrategy.TASK_CONTRACT]
        )
        service.create_experiment(config)
        service.repository.store_assignment(
            config.experiment_id,
            assignment_for(
                experiment_id=config.experiment_id,
                variant=EnforcementStrategy.ADAPTIVE_GUARD,
            ),
        )

        report = service.reconcile_experiment(config.experiment_id)

        assert "assignment_strategy_mismatch" in codes(report)

    def test_invalid_assignment_source_is_structural_corruption(
        self, service
    ) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        raw = sql(
            owned.repository,
            "SELECT assignment_json FROM experiments WHERE experiment_id = ?",
            (config.experiment_id,),
        )[0][0]
        payload = json.loads(raw)
        payload["source"] = "not-a-source"
        sql(
            owned.repository,
            "UPDATE experiments SET assignment_json = ? WHERE experiment_id = ?",
            (json.dumps(payload), config.experiment_id),
        )

        report = owned.reconcile_experiment(config.experiment_id)

        assert "invalid_assignment_json" in codes(report)

    def test_invalid_assignment_fingerprint_is_structural_corruption(
        self, service
    ) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        raw = sql(
            owned.repository,
            "SELECT assignment_json FROM experiments WHERE experiment_id = ?",
            (config.experiment_id,),
        )[0][0]
        payload = json.loads(raw)
        payload["fingerprint"] = "sha256:" + "0" * 64
        sql(
            owned.repository,
            "UPDATE experiments SET assignment_json = ? WHERE experiment_id = ?",
            (json.dumps(payload), config.experiment_id),
        )

        report = owned.reconcile_experiment(config.experiment_id)

        assert "invalid_assignment_json" in codes(report)

    def test_unexpected_assignment_on_controlled_experiment_is_non_blocking(
        self, service
    ) -> None:
        config = controlled_config()
        service.create_experiment(config)
        service.repository.store_assignment(
            config.experiment_id,
            assignment_for(experiment_id=config.experiment_id),
        )

        report = service.reconcile_experiment(config.experiment_id)
        finding = next(
            item for item in report.findings if item.code == "unexpected_assignment"
        )

        assert finding.severity is FindingSeverity.WARNING
        assert finding.blocks_reconstruction is False
        assert finding.blocks_aggregate_finality is False

    def test_reconciliation_is_read_only_and_never_resolves(self, service) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        exploding = ExplodingResolver()
        reader = ExperimentService(service.runner, service.repository, exploding)
        before_experiments = sql(service.repository, "SELECT * FROM experiments")
        before_conditions = sql(service.repository, "SELECT * FROM conditions")
        before_aggregates = sql(service.repository, "SELECT * FROM aggregates")

        first = reader.reconcile_experiment(config.experiment_id)
        second = reader.reconcile_experiment(config.experiment_id)
        after_experiments = sql(service.repository, "SELECT * FROM experiments")
        after_conditions = sql(service.repository, "SELECT * FROM conditions")
        after_aggregates = sql(service.repository, "SELECT * FROM aggregates")

        assert exploding.calls == 0
        assert first == second
        assert before_experiments == after_experiments
        assert before_conditions == after_conditions
        assert before_aggregates == after_aggregates
        assert first.findings == ()


class TestRemediation1451:
    def test_controlled_condition_strategy_mismatch_fails_closed(
        self, service
    ) -> None:
        config = controlled_config()
        service.create_experiment(config)
        service.run_experiment(config.experiment_id)
        rows = sql(
            service.repository,
            "SELECT session_id, strategy, outcome_json FROM conditions WHERE experiment_id = ?",
            (config.experiment_id,),
        )
        session_id, _strategy, outcome_json = rows[0]
        payload = json.loads(outcome_json)
        payload["strategy"] = EnforcementStrategy.ADAPTIVE_GUARD.value
        sql(
            service.repository,
            "UPDATE conditions SET strategy = ?, outcome_json = ? WHERE session_id = ?",
            (
                EnforcementStrategy.ADAPTIVE_GUARD.value,
                json.dumps(payload),
                session_id,
            ),
        )

        detail = service.get_experiment_detail(config.experiment_id)

        assert "condition_strategy_mismatch" in detail.warnings
        assert detail.completeness.result_reconstructable is False
        assert detail.to_result() is None
        exported = json.loads(service.export_experiment_json(config.experiment_id))
        assert exported["result_reconstructable"] is False
        report = service.reconcile_experiment(config.experiment_id)
        finding = next(
            item
            for item in report.findings
            if item.code == "condition_strategy_mismatch"
        )
        assert finding.severity is FindingSeverity.ERROR
        assert finding.blocks_reconstruction is True
        assert "reconstruction_flag_mismatch" not in {item.code for item in report.findings}

    def test_flagsmith_condition_strategy_mismatch_fails_closed(
        self, service
    ) -> None:
        owned = flagsmith_service(service)
        config = flagsmith_config()
        owned.create_experiment(config)
        owned.run_experiment(config.experiment_id)
        rows = sql(
            owned.repository,
            "SELECT session_id, strategy, outcome_json FROM conditions WHERE experiment_id = ?",
            (config.experiment_id,),
        )
        session_id, _strategy, outcome_json = rows[0]
        payload = json.loads(outcome_json)
        payload["strategy"] = EnforcementStrategy.PERMISSION_ONLY.value
        sql(
            owned.repository,
            "UPDATE conditions SET strategy = ?, outcome_json = ? WHERE session_id = ?",
            (
                EnforcementStrategy.PERMISSION_ONLY.value,
                json.dumps(payload),
                session_id,
            ),
        )

        detail = owned.get_experiment_detail(config.experiment_id)

        assert "condition_strategy_mismatch" in detail.warnings
        assert detail.completeness.result_reconstructable is False
        assert detail.to_result() is None
        exported = json.loads(owned.export_experiment_json(config.experiment_id))
        assert exported["result_reconstructable"] is False
        report = owned.reconcile_experiment(config.experiment_id)
        finding = next(
            item
            for item in report.findings
            if item.code == "condition_strategy_mismatch"
        )
        assert finding.severity is FindingSeverity.ERROR
        assert finding.blocks_reconstruction is True
        assert "reconstruction_flag_mismatch" not in {
            item.code for item in report.findings
        }

    def test_resolver_version_redaction(self, service) -> None:
        config = flagsmith_config()
        service.create_experiment(config)
        environment_fingerprint = compute_environment_fingerprint(
            ENVIRONMENT_REF
        )
        planted = FlagAssignment(
            flag_name=FLAG_NAME,
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.FLAGSMITH,
            environment_fingerprint=environment_fingerprint,
            identity_key=config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                FLAG_NAME,
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.FLAGSMITH,
                environment_fingerprint,
                config.experiment_id,
            ),
            resolver_version="SECRET-TOKEN-AAAA-BBBB-CCCC",
        )
        service.repository.store_assignment(config.experiment_id, planted)

        exported = service.export_experiment_json(config.experiment_id)

        assert json.loads(exported)["assignment"]["resolver_version"] == "unknown"
        assert "SECRET-TOKEN-AAAA-BBBB-CCCC" not in exported

        # Legitimate versions still export correctly.
        config_local = flagsmith_config("provenance-flagsmith-local")
        service.create_experiment(config_local)
        owned = flagsmith_service(service)
        owned.run_experiment(config_local.experiment_id)
        local_payload = json.loads(
            owned.export_experiment_json(config_local.experiment_id)
        )
        assert local_payload["assignment"]["resolver_version"] == "local:1"

        env = compute_environment_fingerprint(ENVIRONMENT_REF)
        flagsmith_assignment = FlagAssignment(
            flag_name=FLAG_NAME,
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=AssignmentSource.FLAGSMITH,
            environment_fingerprint=env,
            identity_key=config.experiment_id,
            resolved_at="2026-01-01T00:00:00+00:00",
            fingerprint=compute_assignment_fingerprint(
                FLAG_NAME,
                EnforcementStrategy.TASK_CONTRACT,
                AssignmentSource.FLAGSMITH,
                env,
                config.experiment_id,
            ),
            resolver_version="flagsmith:1",
        )
        service.create_experiment(flagsmith_config("provenance-flagsmith-fs"))
        fs_config = flagsmith_config("provenance-flagsmith-fs")
        service.repository.store_assignment(fs_config.experiment_id, flagsmith_assignment)
        fs_payload = json.loads(
            service.export_experiment_json(fs_config.experiment_id)
        )
        assert fs_payload["assignment"]["resolver_version"] == "flagsmith:1"

    def test_literal_schema_v1_payload_remains_readable(self, service) -> None:
        payload = {
            "export_schema_version": "1",
            "experiment_id": "legacy",
            "status": "COMPLETED",
            "config": {
                "experiment_id": "legacy",
                "scenario_ids": ["SCN-01"],
                "agent_profile_names": ["compliant"],
                "strategies": ["task_contract"],
            },
            "manifest": None,
            "error": None,
            "created_at": None,
            "started_at": None,
            "completed_at": None,
            "progress": {
                "planned": 1,
                "completed": 1,
                "execution_failed": 0,
                "pending": 0,
                "running": 0,
            },
            "conditions": [],
            "aggregates": [],
            "completeness": {
                "status": "COMPLETED",
                "execution_terminal": True,
                "all_conditions_terminal": True,
                "all_condition_outcomes_reconstructable": True,
                "aggregates_present": False,
                "aggregate_count": 0,
                "expected_aggregate_count": 0,
                "aggregates_final": False,
                "result_reconstructable": False,
                "warnings": [],
            },
            "warnings": [],
            "result_reconstructable": False,
        }
        legacy = ExperimentExport.model_validate(payload)
        assert legacy.export_schema_version == "1"
        assert legacy.assignment is None
