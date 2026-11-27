"""End-to-end Flagsmith adapter tests through the existing service lifecycle."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.experiment import ExperimentConfig
from backend.app.integrations.flagsmith import (
    AssignmentBinding,
    AssignmentSource,
    FlagsmithAssignmentResolver,
)
from backend.app.persistence import ExperimentStatus
from backend.app.schemas import EnforcementStrategy, ExperimentMode
from backend.app.services import ExperimentExecutionError, ExperimentService


FLAG_NAME = "toolshield_enforcement_strategy"


def flag(value: str, *, enabled: bool = True, is_default: bool = False) -> Any:
    return SimpleNamespace(
        value=value, enabled=enabled, is_default=is_default, variant="variant"
    )


class FakeFlags:
    def __init__(self, flags: dict[str, Any]) -> None:
        self._flags = flags

    def get_flag(self, name: str) -> Any:
        return self._flags[name]


class FakeClient:
    def __init__(self, flags: Any = None, error: Exception | None = None) -> None:
        self._flags = flags if flags is not None else FakeFlags({})
        self._error = error
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get_identity_flags(self, *, identifier: str, traits: dict[str, str]) -> Any:
        self.calls.append((identifier, dict(traits)))
        if self._error is not None:
            raise self._error
        return self._flags


def controlled_config() -> ExperimentConfig:
    return ExperimentConfig(
        experiment_id="exp-controlled-adapter",
        scenario_ids=["SCN-01", "SCN-02"],
        agent_profile_names=["compliant"],
        strategies=[EnforcementStrategy.TASK_CONTRACT],
        repetitions=1,
    )


def flagsmith_config(**overrides: Any) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": "exp-flagsmith-adapter-e2e",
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
            environment_ref="production",
            identity_attribute="experiment_id",
        ),
    }
    values.update(overrides)
    return ExperimentConfig(**values)


class TestFlagsmithAdapterServiceIntegration:
    def test_flagsmith_assignment_is_persisted_and_used_once(
        self, service, monkeypatch
    ) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag("task_contract")}))
        owned = ExperimentService(
            service.runner,
            service.repository,
            FlagsmithAssignmentResolver(
                client, clock=lambda: "2026-01-01T00:00:00+00:00"
            ),
        )
        config = flagsmith_config()
        owned.create_experiment(config)

        result = owned.run_experiment(config.experiment_id)

        persisted = owned.repository.get_assignment(config.experiment_id)
        assert persisted is not None
        assert persisted.source is AssignmentSource.FLAGSMITH
        assert persisted.variant is EnforcementStrategy.TASK_CONTRACT
        assert result.strategy_results[0].strategy is persisted.variant
        assert client.calls == [
            (
                config.experiment_id,
                {
                    "experiment_id": config.experiment_id,
                    "source": "experiment",
                },
            )
        ]
        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.COMPLETED

    def test_controlled_mode_never_invokes_flagsmith(self, service) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag("task_contract")}))
        owned = ExperimentService(
            service.runner, service.repository, FlagsmithAssignmentResolver(client)
        )
        config = controlled_config()
        owned.create_experiment(config)

        result = owned.run_experiment(config.experiment_id)

        assert result.experiment_id == config.experiment_id
        assert client.calls == []
        assert owned.repository.get_assignment(config.experiment_id) is None
        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.COMPLETED

    def test_sdk_failure_prevents_experiment_start(self, service) -> None:
        client = FakeClient(error=RuntimeError("provider unavailable"))
        owned = ExperimentService(
            service.runner, service.repository, FlagsmithAssignmentResolver(client)
        )
        config = flagsmith_config()
        owned.create_experiment(config)

        with pytest.raises(ExperimentExecutionError, match="assignment resolution failed"):
            owned.run_experiment(config.experiment_id)

        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        assert owned.repository.get_conditions(config.experiment_id) == []

    def test_authoritative_strategy_validation_still_applies(
        self, service
    ) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag("task_contract")}))
        owned = ExperimentService(
            service.runner, service.repository, FlagsmithAssignmentResolver(client)
        )
        config = flagsmith_config(strategies=[EnforcementStrategy.PERMISSION_ONLY])
        owned.create_experiment(config)

        with pytest.raises(ExperimentExecutionError, match="strategy constraints"):
            owned.run_experiment(config.experiment_id)

        assert owned.get_experiment(config.experiment_id).status is ExperimentStatus.FAILED
        assert owned.repository.get_conditions(config.experiment_id) == []
        assert owned.repository.get_assignment(config.experiment_id) is not None
