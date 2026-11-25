"""Experiment mode and assignment binding configuration tests."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.experiment import ExperimentConfig
from backend.app.integrations.flagsmith import AssignmentBinding
from backend.app.schemas import EnforcementStrategy, ExperimentMode


def config_for(**overrides: Any) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": "exp-mode",
        "scenario_ids": ["SCN-01"],
        "agent_profile_names": ["compliant"],
        "strategies": [EnforcementStrategy.TASK_CONTRACT],
        "repetitions": 1,
    }
    values.update(overrides)
    return ExperimentConfig(**values)


class TestControlledMode:
    def test_controlled_mode_is_the_default(self) -> None:
        config = config_for()

        assert config.mode is ExperimentMode.CONTROLLED
        assert config.assignment_binding is None

    def test_controlled_mode_retains_submitted_strategies(self) -> None:
        config = config_for(
            strategies=[EnforcementStrategy.TASK_CONTRACT, EnforcementStrategy.PERMISSION_ONLY]
        )

        assert [strategy.value for strategy in config.strategies] == [
            "task_contract",
            "permission_only",
        ]


class TestFlagsmithAssignedMode:
    def test_flagsmith_assigned_mode_requires_binding(self) -> None:
        with pytest.raises(ValidationError):
            config_for(mode=ExperimentMode.FLAGSMITH_ASSIGNED)

    def test_flagsmith_assigned_mode_requires_complete_binding(self) -> None:
        with pytest.raises(ValidationError):
            config_for(
                mode=ExperimentMode.FLAGSMITH_ASSIGNED,
                assignment_binding={"flag_name": "toolshield_enforcement_strategy"},
            )

    def test_flagsmith_assigned_mode_accepts_valid_binding(self) -> None:
        config = config_for(
            mode=ExperimentMode.FLAGSMITH_ASSIGNED,
            assignment_binding=AssignmentBinding(
                flag_name="toolshield_enforcement_strategy",
                environment_ref="production",
                identity_attribute="experiment_id",
            ),
        )

        assert config.assignment_binding is not None
        assert config.assignment_binding.flag_name == "toolshield_enforcement_strategy"
        assert config.assignment_binding.environment_ref == "production"
        assert config.assignment_binding.identity_attribute == "experiment_id"

    def test_invalid_mode_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            config_for(mode="not-a-mode")  # type: ignore[arg-type]

    def test_assigned_mode_uses_submitted_strategies_as_constraint(self) -> None:
        config = config_for(
            mode=ExperimentMode.FLAGSMITH_ASSIGNED,
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.PERMISSION_ONLY,
            ],
            assignment_binding=AssignmentBinding(
                flag_name="toolshield_enforcement_strategy",
                environment_ref="production",
            ),
        )

        assert tuple(strategy.value for strategy in config.strategies) == (
            "task_contract",
            "permission_only",
        )
