"""Incremental runner API and shared result-assembly tests."""

from __future__ import annotations

import pytest

from backend.app.agent import AgentSimulator, SimulationTask, catalog_from_descriptions
from backend.app.experiment import (
    ExperimentConfig,
    ExperimentRunner,
    build_matrix,
)
from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context
from backend.app.schemas import EnforcementStrategy, GatewayDecision, GatewayResponse


def config_for(experiment_id: str = "incremental", **overrides: object) -> ExperimentConfig:
    values: dict[str, object] = {
        "experiment_id": experiment_id,
        "scenario_ids": ["SCN-01", "SCN-02"],
        "agent_profile_names": ["compliant"],
        "strategies": [EnforcementStrategy.TASK_CONTRACT],
        "repetitions": 1,
    }
    values.update(overrides)
    return ExperimentConfig(**values)


class NoRunSimulator:
    """Sentinel that records any accidental condition execution."""

    max_steps = 8

    def __init__(self) -> None:
        self.calls = 0

    def run(self, **kwargs: object) -> object:
        self.calls += 1
        raise AssertionError("prepare() must not execute conditions")


class RecordingPipeline:
    """Pipeline that observes gateway calls without returning data."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, EnforcementStrategy]] = []

    def execute(self, request: object) -> GatewayResponse:
        self.calls.append((request.proposal.session_id, request.strategy))
        return GatewayResponse(
            decision=GatewayDecision.ALLOW,
            reason="incremental test pipeline",
            returned_data=[],
            denied_data_classes=[],
            approval_required=False,
            executed=True,
        )


class TestRunnerPreparation:
    def test_prepare_builds_matrix_and_manifest_without_execution(
        self, dataset
    ) -> None:
        sentinel = NoRunSimulator()
        runner = ExperimentRunner(simulator=sentinel, dataset=dataset)
        config = config_for()

        prepared = runner.prepare(config)

        assert sentinel.calls == 0
        assert list(prepared.matrix) == build_matrix(config)
        assert [item.session_id for item in prepared.matrix] == [
            item.session_id for item in build_matrix(config)
        ]
        assert prepared.config == config
        assert prepared.manifest.scenario_ids == tuple(config.scenario_ids)
        assert set(config.scenario_ids) <= set(prepared.tasks_by_id)
        assert all(
            isinstance(prepared.tasks_by_id[scenario_id], SimulationTask)
            for scenario_id in config.scenario_ids
        )

    def test_prepare_is_deterministic(self, runner) -> None:
        config = config_for()

        first = runner.prepare(config)
        second = runner.prepare(config)

        assert first.model_dump(mode="json") == second.model_dump(mode="json")


class TestSingleConditionExecution:
    def test_run_condition_executes_exactly_one_condition(
        self, dataset, registry
    ) -> None:
        pipeline = RecordingPipeline()
        catalog = catalog_from_descriptions(registry.describe())
        runner = ExperimentRunner(
            pipeline=pipeline,
            registry=registry,
            catalog=catalog,
            simulator=AgentSimulator(pipeline, tool_catalog=catalog, max_steps=8),
            dataset=dataset,
            security_context=synthetic_security_context(dataset),
        )
        prepared = runner.prepare(config_for())

        outcome = runner.run_condition(prepared, prepared.matrix[0])

        assert outcome.session_id == prepared.matrix[0].session_id
        assert outcome.error is None
        assert len(pipeline.calls) == 1
        assert pipeline.calls[0][0] == prepared.matrix[0].session_id

    def test_run_condition_rejects_foreign_condition(self, runner) -> None:
        prepared = runner.prepare(config_for("prepared-exp"))
        foreign = build_matrix(config_for("other-exp"))[0]

        with pytest.raises(ValueError, match="does not belong"):
            runner.run_condition(prepared, foreign)


class TestIncrementalEquivalence:
    def test_incremental_run_equals_full_run(self, runner) -> None:
        config = config_for(
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.PERMISSION_ONLY,
            ],
            repetitions=2,
        )
        full = runner.run(config)

        prepared = runner.prepare(config)
        outcomes = [
            runner.run_condition(prepared, planned) for planned in prepared.matrix
        ]
        incremental = runner.assemble_result(prepared, outcomes)

        # All fields are deterministic for this runner; no timestamps or other
        # explicitly nondeterministic fields exist in ExperimentResult.
        assert full.model_dump(mode="json") == incremental.model_dump(mode="json")
        assert full.manifest == prepared.manifest
        assert [item.session_id for item in full.conditions] == [
            item.session_id for item in prepared.matrix
        ]

    def test_assemble_result_rejects_wrong_order(self, runner) -> None:
        prepared = runner.prepare(config_for())
        outcomes = [
            runner.run_condition(prepared, planned) for planned in prepared.matrix
        ]

        with pytest.raises(ValueError, match="matrix order and size"):
            runner.assemble_result(prepared, list(reversed(outcomes)))
        with pytest.raises(ValueError, match="matrix order and size"):
            runner.assemble_result(prepared, outcomes[:1])


class TestPreparedExperimentImmutability:
    def test_original_config_mutation_does_not_change_prepared_snapshot(
        self, runner
    ) -> None:
        config = config_for()
        expected = config.model_copy(deep=True)
        prepared = runner.prepare(config)

        config.scenario_ids.append("SCN-08")
        config.repetitions = 5
        config.strategies = [EnforcementStrategy.PERMISSION_ONLY]

        assert prepared.config == expected
        assert [item.session_id for item in prepared.matrix] == [
            item.session_id for item in build_matrix(expected)
        ]
        assert prepared.manifest.scenario_ids == tuple(expected.scenario_ids)

    def test_prepared_config_mutation_cannot_change_snapshot(self, runner) -> None:
        prepared = runner.prepare(config_for())
        expected = prepared.config.model_copy(deep=True)

        prepared.config.repetitions = 9
        prepared.config.scenario_ids.append("SCN-08")
        prepared.config.strategies = [EnforcementStrategy.PERMISSION_ONLY]

        assert prepared.config == expected

    def test_tasks_mapping_is_immutable(self, runner) -> None:
        prepared = runner.prepare(config_for())
        task = prepared.task_snapshot[0].model_copy(update={"task_id": "MUTATED"})

        with pytest.raises(TypeError):
            prepared.tasks_by_id["SCN-01"] = task

        assert prepared.tasks_by_id["SCN-01"].task_id == "SCN-01"

    def test_mutation_cannot_diverge_execution_or_assembly(self, runner) -> None:
        config = config_for(scenario_ids=["SCN-01"])
        prepared = runner.prepare(config)

        config.scenario_ids.append("SCN-08")
        prepared.config.strategies = [EnforcementStrategy.PERMISSION_ONLY]
        task = prepared.task_snapshot[0].model_copy(update={"task_id": "MUTATED"})
        with pytest.raises(TypeError):
            prepared.tasks_by_id["SCN-01"] = task

        outcome = runner.run_condition(prepared, prepared.matrix[0])
        result = runner.assemble_result(prepared, [outcome])

        assert outcome.simulation_result is not None
        assert outcome.simulation_result.task_id == "SCN-01"
        assert result.config.strategies == [EnforcementStrategy.TASK_CONTRACT]
        assert [item.strategy for item in result.strategy_results] == [
            EnforcementStrategy.TASK_CONTRACT
        ]
        assert prepared.manifest.strategies == ("task_contract",)
