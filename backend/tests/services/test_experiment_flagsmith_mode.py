"""Flagsmith-assigned experiment mode service integration tests."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.experiment import ExperimentConfig
from backend.app.integrations.flagsmith import (
    AssignmentBinding,
    AssignmentRequest,
    AssignmentResolutionError,
    AssignmentResolver,
    AssignmentSource,
    FlagAssignment,
)
from backend.app.integrations.flagsmith.local import LocalAssignmentResolver
from backend.app.integrations.flagsmith.models import (
    compute_assignment_fingerprint,
    compute_environment_fingerprint,
)
from backend.app.schemas import EnforcementStrategy, ExperimentMode
from backend.app.services import ExperimentExecutionError, ExperimentService
from backend.app.persistence import ExperimentStatus


FLAG_NAME = "toolshield_enforcement_strategy"
ENVIRONMENT_REF = "production"


def assignment_for(
    variant: EnforcementStrategy,
    experiment_id: str,
    resolver_version: str = "fixed:1",
    *,
    flag_name: str = FLAG_NAME,
    environment_ref: str = ENVIRONMENT_REF,
) -> FlagAssignment:
    environment_fingerprint = compute_environment_fingerprint(environment_ref)
    return FlagAssignment(
        flag_name=flag_name,
        variant=variant,
        source=AssignmentSource.LOCAL,
        environment_fingerprint=environment_fingerprint,
        identity_key=experiment_id,
        resolved_at="2026-01-01T00:00:00+00:00",
        fingerprint=compute_assignment_fingerprint(
            flag_name,
            variant,
            AssignmentSource.LOCAL,
            environment_fingerprint,
            experiment_id,
        ),
        resolver_version=resolver_version,
    )


class FixedResolver:
    """Deterministic resolver that always returns one assigned variant."""

    resolver_version = "fixed:1"

    def __init__(self, variant: EnforcementStrategy) -> None:
        self._variant = variant

    def resolve(self, request: AssignmentRequest) -> FlagAssignment:
        return assignment_for(self._variant, request.experiment_id, self.resolver_version)


class FailingResolver:
    """Resolver stub that always fails resolution."""

    resolver_version = "failing:1"

    def resolve(self, request: AssignmentRequest) -> FlagAssignment:
        raise AssignmentResolutionError("injected resolution failure")


class NoopResolver:
    """Resolver stub that must never be used by controlled experiments."""

    resolver_version = "noop:1"

    def resolve(self, request: AssignmentRequest) -> FlagAssignment:
        raise AssertionError("resolver must not be used in controlled mode")


def controlled_config(**overrides: Any) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": "exp-controlled-mode",
        "scenario_ids": ["SCN-01", "SCN-02"],
        "agent_profile_names": ["compliant"],
        "strategies": [EnforcementStrategy.TASK_CONTRACT],
        "repetitions": 1,
    }
    values.update(overrides)
    return ExperimentConfig(**values)


def flagsmith_config(**overrides: Any) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": "exp-flagsmith-mode",
        "scenario_ids": ["SCN-01", "SCN-02"],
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


class TestControlledModeRegression:
    def test_controlled_mode_never_invokes_resolver_and_persists_no_assignment(
        self, service
    ) -> None:
        owned = ExperimentService(service.runner, service.repository, NoopResolver())
        config = controlled_config()
        owned.create_experiment(config)

        result = owned.run_experiment(config.experiment_id)

        assert result.experiment_id == config.experiment_id
        assert owned.repository.get_assignment(config.experiment_id) is None
        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.COMPLETED


class TestFlagsmithAssignedMode:
    def test_full_run_resolves_persists_and_executes_assigned_strategy(
        self, service
    ) -> None:
        resolver = LocalAssignmentResolver()
        owned = ExperimentService(service.runner, service.repository, resolver)
        config = flagsmith_config()
        owned.create_experiment(config)

        result = owned.run_experiment(config.experiment_id)

        stored = owned.repository.get_assignment(config.experiment_id)
        assert stored is not None
        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.COMPLETED
        assert len(result.strategy_results) == 1
        assert result.strategy_results[0].strategy == stored.variant
        assert all(
            condition.strategy == stored.variant for condition in result.conditions
        )

    def test_assignment_is_persisted_before_start(self, service, monkeypatch) -> None:
        owned = ExperimentService(service.runner, service.repository, LocalAssignmentResolver())
        config = flagsmith_config()
        owned.create_experiment(config)
        original_start = owned.repository.start_experiment

        def start(*args: Any, **kwargs: Any) -> Any:
            assert owned.repository.get_assignment(config.experiment_id) is not None
            return original_start(*args, **kwargs)

        monkeypatch.setattr(owned.repository, "start_experiment", start)

        result = owned.run_experiment(config.experiment_id)

        assert result.experiment_id == config.experiment_id
        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.COMPLETED

    def test_submitted_config_is_not_mutated_and_effective_config_is_single_strategy(
        self, service
    ) -> None:
        owned = ExperimentService(
            service.runner, service.repository, LocalAssignmentResolver()
        )
        config = flagsmith_config(
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.PERMISSION_ONLY,
            ]
        )
        owned.create_experiment(config)

        result = owned.run_experiment(config.experiment_id)

        # The submitted configuration keeps its full allowed-strategy list.
        assert len(config.strategies) == 2
        # The effective execution configuration carries exactly one strategy.
        assert len(result.strategy_results) == 1
        assert len(result.conditions) > 0

    def test_flagsmith_mode_without_resolver_does_not_start(self, service) -> None:
        config = flagsmith_config()
        service.create_experiment(config)

        with pytest.raises(ExperimentExecutionError, match="assignment resolution failed"):
            service.run_experiment(config.experiment_id)

        assert (
            service.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        )
        assert service.repository.get_conditions(config.experiment_id) == []

    def test_resolver_failure_prevents_execution(self, service) -> None:
        owned = ExperimentService(service.runner, service.repository, FailingResolver())
        config = flagsmith_config()
        owned.create_experiment(config)

        with pytest.raises(ExperimentExecutionError, match="assignment resolution failed"):
            owned.run_experiment(config.experiment_id)

        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        assert owned.repository.get_conditions(config.experiment_id) == []

    def test_persistence_failure_prevents_execution(self, service, monkeypatch) -> None:
        owned = ExperimentService(service.runner, service.repository, LocalAssignmentResolver())
        config = flagsmith_config()
        owned.create_experiment(config)

        def fail_store(*args: Any, **kwargs: Any) -> Any:
            raise Exception("injected assignment persistence failure")

        monkeypatch.setattr(owned.repository, "store_assignment", fail_store)

        with pytest.raises(ExperimentExecutionError, match="assignment resolution failed"):
            owned.run_experiment(config.experiment_id)

        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        assert owned.repository.get_conditions(config.experiment_id) == []

    def test_assignment_constraint_mismatch_prevents_execution(self, service) -> None:
        owned = ExperimentService(
            service.runner, service.repository, FixedResolver(EnforcementStrategy.PERMISSION_ONLY)
        )
        config = flagsmith_config(strategies=[EnforcementStrategy.TASK_CONTRACT])
        owned.create_experiment(config)

        with pytest.raises(ExperimentExecutionError, match="assignment resolution failed"):
            owned.run_experiment(config.experiment_id)

        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        assert owned.repository.get_conditions(config.experiment_id) == []
        # The assignment was persisted, but execution must not have started.
        assert owned.repository.get_assignment(config.experiment_id) is not None

    def test_conflicting_new_assignment_uses_authoritative_persisted_snapshot(
        self, service
    ) -> None:
        config = flagsmith_config(
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.PERMISSION_ONLY,
            ]
        )
        owned = ExperimentService(service.runner, service.repository, FixedResolver(EnforcementStrategy.TASK_CONTRACT))
        owned.create_experiment(config)
        authoritative = assignment_for(
            EnforcementStrategy.TASK_CONTRACT, config.experiment_id, "local:1"
        )
        owned.repository.store_assignment(config.experiment_id, authoritative)

        conflicting_owner = ExperimentService(
            service.runner, service.repository, FixedResolver(EnforcementStrategy.PERMISSION_ONLY)
        )
        result = conflicting_owner.run_experiment(config.experiment_id)

        assert conflicting_owner.get_experiment(config.experiment_id).status is ExperimentStatus.COMPLETED
        assert result.strategy_results[0].strategy == EnforcementStrategy.TASK_CONTRACT
        assert conflicting_owner.repository.get_assignment(config.experiment_id).variant == (
            EnforcementStrategy.TASK_CONTRACT
        )
        assert all(
            condition.strategy == EnforcementStrategy.TASK_CONTRACT
            for condition in result.conditions
        )


class TestAuthoritativeAssignmentValidation:
    def test_authoritative_flag_name_mismatch_rejects(self, service) -> None:
        owned = ExperimentService(
            service.runner, service.repository, FixedResolver(EnforcementStrategy.TASK_CONTRACT)
        )
        config = flagsmith_config()
        owned.create_experiment(config)
        mismatched = assignment_for(
            EnforcementStrategy.TASK_CONTRACT, config.experiment_id, flag_name="unrelated_flag"
        )
        owned.repository.store_assignment(config.experiment_id, mismatched)

        with pytest.raises(ExperimentExecutionError, match="does not match the submitted binding"):
            owned.run_experiment(config.experiment_id)

        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        assert owned.repository.get_conditions(config.experiment_id) == []

    def test_authoritative_environment_mismatch_rejects(self, service) -> None:
        owned = ExperimentService(
            service.runner, service.repository, FixedResolver(EnforcementStrategy.TASK_CONTRACT)
        )
        config = flagsmith_config()
        owned.create_experiment(config)
        mismatched = assignment_for(
            EnforcementStrategy.TASK_CONTRACT,
            config.experiment_id,
            environment_ref="staging",
        )
        owned.repository.store_assignment(config.experiment_id, mismatched)

        with pytest.raises(ExperimentExecutionError, match="does not match the submitted binding"):
            owned.run_experiment(config.experiment_id)

        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        assert owned.repository.get_conditions(config.experiment_id) == []

    def test_authoritative_identity_mismatch_after_conflict_rejects(self, service) -> None:
        owned = ExperimentService(
            service.runner, service.repository, FixedResolver(EnforcementStrategy.TASK_CONTRACT)
        )
        config = flagsmith_config()
        owned.create_experiment(config)
        mismatched = assignment_for(EnforcementStrategy.TASK_CONTRACT, "identity-mismatch-subject")
        owned.repository.store_assignment(config.experiment_id, mismatched)

        with pytest.raises(ExperimentExecutionError, match="does not match the submitted configuration"):
            owned.run_experiment(config.experiment_id)

        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        assert owned.repository.get_conditions(config.experiment_id) == []

    def test_mismatched_authoritative_assignment_prevents_runner_preparation(
        self, service, monkeypatch
    ) -> None:
        owned = ExperimentService(
            service.runner, service.repository, FixedResolver(EnforcementStrategy.TASK_CONTRACT)
        )
        config = flagsmith_config()
        owned.create_experiment(config)
        mismatched = assignment_for(
            EnforcementStrategy.TASK_CONTRACT, config.experiment_id, flag_name="unrelated_flag"
        )
        owned.repository.store_assignment(config.experiment_id, mismatched)

        prepared_called = {"value": False}
        original_prepare = owned.runner.prepare

        def prepare(*args: Any, **kwargs: Any) -> Any:
            prepared_called["value"] = True
            return original_prepare(*args, **kwargs)

        monkeypatch.setattr(owned.runner, "prepare", prepare)

        with pytest.raises(ExperimentExecutionError, match="does not match the submitted binding"):
            owned.run_experiment(config.experiment_id)

        assert prepared_called["value"] is False
        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        assert owned.repository.get_conditions(config.experiment_id) == []
