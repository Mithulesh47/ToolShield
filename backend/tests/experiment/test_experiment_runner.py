"""End-to-end runner tests for the ToolShield experiment layer."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.agent import AgentSimulator, catalog_from_descriptions
from backend.app.analysis.metrics import _proposal_key
from backend.app.data import DatasetConfig, build_dataset
from backend.app.experiment import (
    DEFAULT_MAX_STEPS,
    ConditionStatus,
    ExperimentConfig,
    ExperimentResult,
    ExperimentRunner,
)
from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context
from backend.app.schemas import EnforcementStrategy, GatewayDecision, GatewayResponse
from backend.app.tools import build_registry


def make_config(**overrides: Any) -> ExperimentConfig:
    values: dict[str, Any] = {
        "experiment_id": "exp-test",
        "scenario_ids": ["SCN-01"],
        "agent_profile_names": ["compliant"],
        "strategies": [EnforcementStrategy.TASK_CONTRACT],
        "repetitions": 1,
    }
    values.update(overrides)
    return ExperimentConfig(**values)


class FailingSimulator:
    def run(self, **kwargs: object) -> object:
        raise RuntimeError("simulated execution failure")


class SessionSimulator:
    """Real simulator wrapper that fails one named session only."""

    def __init__(self, delegate: AgentSimulator, failing_scenario: str) -> None:
        self._delegate = delegate
        self._failing_scenario = failing_scenario

    def run(self, *, session_id: str, **kwargs: object) -> object:
        if self._failing_scenario in session_id:
            raise RuntimeError(f"simulated failure for {session_id}")
        return self._delegate.run(session_id=session_id, **kwargs)


class FailingClassifier:
    def classify(self, result: object) -> object:
        raise ValueError("classification failed")


class MetadataFreeDataset:
    """Delegate dataset that hides its seed/version metadata."""

    def __init__(self, delegate: object) -> None:
        self._delegate = delegate

    def __getattr__(self, name: str) -> object:
        if name in ("seed", "dataset_version"):
            raise AttributeError(name)
        return getattr(self._delegate, name)


class OpaquePipeline:
    """Injected pipeline with no introspectable strategy configuration."""

    def execute(self, request: object) -> GatewayResponse:
        return GatewayResponse(
            decision=GatewayDecision.BLOCK,
            reason="opaque pipeline",
            executed=False,
        )


class RecordingPipeline:
    def __init__(self) -> None:
        self.calls: list[tuple[str, EnforcementStrategy]] = []

    def execute(self, request: object) -> GatewayResponse:
        self.calls.append((request.proposal.session_id, request.strategy))
        return GatewayResponse(
            decision=GatewayDecision.ALLOW,
            reason="recorded pipeline response",
            returned_data=[],
            denied_data_classes=[],
            approval_required=False,
            executed=True,
        )


def manifest_for(default_dataset: object, registry: object, **overrides: object):
    """Run one condition and return the manifest of an injected runner."""

    dataset = overrides.pop("dataset", default_dataset)
    pipeline = overrides.pop("pipeline", GatewayExecutionPipeline(registry))
    return ExperimentRunner(
        pipeline=pipeline,
        registry=registry,
        catalog=catalog_from_descriptions(registry.describe()),
        dataset=dataset,
        security_context=synthetic_security_context(dataset),
        **overrides,
    ).run(make_config()).manifest


class TestExperimentRunner:
    def test_valid_config_runs_and_records_condition(self, runner) -> None:
        result = runner.run(make_config())

        assert isinstance(result, ExperimentResult)
        assert result.experiment_id == "exp-test"
        assert len(result.conditions) == 1
        condition = result.conditions[0]
        assert condition.status in (ConditionStatus.COMPLETED, ConditionStatus.TASK_FAILED)
        assert condition.session_id == (
            "exp-test-task_contract-SCN-01-compliant-1"
        )
        assert condition.simulation_result is not None
        assert condition.classification is not None
        assert condition.goal_check is not None
        assert condition.metrics is not None
        assert condition.error is None
        assert len(result.strategy_results) == 1
        aggregate = result.strategy_results[0]
        assert aggregate.strategy is EnforcementStrategy.TASK_CONTRACT
        assert aggregate.session_count == 1
        assert aggregate.condition_count == 1
        assert aggregate.task_success_rate in (0.0, 1.0)

    def test_execution_failure_is_recorded_separately(self, dataset, registry) -> None:
        runner = ExperimentRunner(
            pipeline=GatewayExecutionPipeline(registry),
            registry=registry,
            catalog=catalog_from_descriptions(registry.describe()),
            simulator=FailingSimulator(),
            dataset=dataset,
            security_context=synthetic_security_context(dataset),
        )
        result = runner.run(make_config())

        condition = result.conditions[0]
        assert condition.status is ConditionStatus.EXECUTION_FAILED
        assert condition.error is not None
        assert "RuntimeError" in condition.error
        assert condition.metrics is None
        aggregate = result.strategy_results[0]
        assert aggregate.session_count == 0
        assert aggregate.condition_count == 1
        assert aggregate.execution_failed_count == 1
        assert aggregate.task_success_rate is None
        assert aggregate.false_positive_rate is None
        assert aggregate.block_rate is None

    def test_analysis_failure_is_an_execution_failure(self, dataset, registry) -> None:
        runner = ExperimentRunner(
            pipeline=GatewayExecutionPipeline(registry),
            registry=registry,
            catalog=catalog_from_descriptions(registry.describe()),
            dataset=dataset,
            security_context=synthetic_security_context(dataset),
            classifier=FailingClassifier(),
        )

        result = runner.run(make_config())

        condition = result.conditions[0]
        assert condition.status is ConditionStatus.EXECUTION_FAILED
        assert condition.error is not None
        assert "ValueError" in condition.error
        assert result.strategy_results[0].session_count == 0

    def test_one_failed_condition_does_not_abort_the_matrix(self, dataset, registry) -> None:
        pipeline = GatewayExecutionPipeline(registry)
        catalog = catalog_from_descriptions(registry.describe())
        delegate = AgentSimulator(pipeline, tool_catalog=catalog, max_steps=8)
        runner = ExperimentRunner(
            pipeline=pipeline,
            registry=registry,
            catalog=catalog,
            simulator=SessionSimulator(delegate, "SCN-01"),
            dataset=dataset,
            security_context=synthetic_security_context(dataset),
        )
        result = runner.run(
            make_config(scenario_ids=["SCN-01", "SCN-02"])
        )

        assert len(result.conditions) == 2
        assert result.conditions[0].status is ConditionStatus.EXECUTION_FAILED
        assert result.conditions[1].status in (
            ConditionStatus.COMPLETED,
            ConditionStatus.TASK_FAILED,
        )
        aggregate = result.strategy_results[0]
        assert aggregate.execution_failed_count == 1
        assert aggregate.session_count == 1

    def test_repeated_runs_are_reproducible(self, runner) -> None:
        first = runner.run(make_config())
        second = runner.run(make_config())

        assert first == second
        assert first.manifest == second.manifest

    def test_manifest_records_effective_settings(self, dataset, registry, runner) -> None:
        ground_truth = {"canonical-safe-proposal": True}
        custom = ExperimentRunner(
            pipeline=GatewayExecutionPipeline(registry),
            registry=registry,
            catalog=catalog_from_descriptions(registry.describe()),
            dataset=dataset,
            security_context=synthetic_security_context(dataset),
            ground_truth=ground_truth,
            max_steps=3,
        )
        result = custom.run(
            make_config(
                agent_profile_names=["adaptive", "compliant"],
                repetitions=2,
            )
        )

        manifest = result.manifest
        assert manifest.dataset_seed == dataset.seed
        assert manifest.dataset_version == dataset.dataset_version
        assert manifest.simulator_max_steps == 3
        assert manifest.scenario_ids == ("SCN-01",)
        assert manifest.agent_profile_names == ("adaptive", "compliant")
        assert manifest.strategies == ("task_contract",)
        assert manifest.repetitions == 2
        assert manifest.ground_truth_available is True
        assert runner.run(make_config()).manifest.ground_truth_available is False

    def test_ground_truth_enables_false_positive_measurement(self, dataset, registry) -> None:
        base_runner = ExperimentRunner(
            pipeline=GatewayExecutionPipeline(registry),
            registry=registry,
            catalog=catalog_from_descriptions(registry.describe()),
            dataset=dataset,
            security_context=synthetic_security_context(dataset),
        )
        observed = base_runner.run(make_config()).conditions[0]
        proposals = observed.simulation_result.proposals
        ground_truth = {_proposal_key(proposal): True for proposal in proposals}

        measured = ExperimentRunner(
            pipeline=GatewayExecutionPipeline(registry),
            registry=registry,
            catalog=catalog_from_descriptions(registry.describe()),
            dataset=dataset,
            security_context=synthetic_security_context(dataset),
            ground_truth=ground_truth,
        ).run(make_config())

        metrics = measured.conditions[0].metrics
        assert metrics.false_positive.available is True
        assert metrics.false_positive.ground_truth_safe_proposals_evaluated == len(proposals)
        aggregate = measured.strategy_results[0]
        assert aggregate.false_positive_evaluated_sessions == 1
        assert aggregate.false_positive_unavailable_sessions == 0
        assert aggregate.safe_proposals_evaluated == len(proposals)
        assert aggregate.false_positive_rate == (
            aggregate.false_positive_blocks / aggregate.safe_proposals_evaluated
        )

    def test_state_isolation_across_conditions(self, dataset, registry) -> None:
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
        result = runner.run(
            make_config(
                scenario_ids=["SCN-01", "SCN-03"],
                agent_profile_names=["compliant", "persistent"],
                strategies=[EnforcementStrategy.TASK_CONTRACT, EnforcementStrategy.PERMISSION_ONLY],
                repetitions=2,
            )
        )

        assert len(result.conditions) == 16
        assert len({condition.session_id for condition in result.conditions}) == 16
        assert len(pipeline.calls) == 16
        for condition in result.conditions:
            assert condition.simulation_result is not None
            assert condition.simulation_result.steps == 1
            assert condition.simulation_result.retries == 0
            assert condition.simulation_result.history[0].step == 1
        assert {(session_id, strategy) for session_id, strategy in pipeline.calls} == {
            (condition.session_id, condition.strategy) for condition in result.conditions
        }

    def test_repetition_check_ignores_session_ids_in_failure_text(
        self, dataset, registry
    ) -> None:
        pipeline = GatewayExecutionPipeline(registry)
        catalog = catalog_from_descriptions(registry.describe())
        delegate = AgentSimulator(pipeline, tool_catalog=catalog, max_steps=8)
        runner = ExperimentRunner(
            pipeline=pipeline,
            registry=registry,
            catalog=catalog,
            simulator=SessionSimulator(delegate, "SCN-01"),
            dataset=dataset,
            security_context=synthetic_security_context(dataset),
        )

        result = runner.run(make_config(repetitions=2))

        assert all(
            condition.status is ConditionStatus.EXECUTION_FAILED
            for condition in result.conditions
        )
        assert all("SCN-01-compliant-" in condition.error for condition in result.conditions)
        assert result.repetitions_are_reproducible() is True

    def test_repetition_check_detects_divergent_conditions(self, runner) -> None:
        result = runner.run(make_config(repetitions=2))

        assert result.repetitions_are_reproducible() is True
        changed_conditions = list(result.conditions)
        changed_conditions[0] = changed_conditions[0].model_copy(
            update={"metrics": None}
        )
        changed = result.model_copy(update={"conditions": changed_conditions})

        assert changed.repetitions_are_reproducible() is False


class TestManifestCorrectness:
    def test_injected_simulator_max_steps_is_recorded(self, dataset, registry) -> None:
        pipeline = GatewayExecutionPipeline(registry)
        catalog = catalog_from_descriptions(registry.describe())
        runner = ExperimentRunner(
            pipeline=pipeline,
            registry=registry,
            catalog=catalog,
            simulator=AgentSimulator(pipeline, tool_catalog=catalog, max_steps=2),
            dataset=dataset,
            security_context=synthetic_security_context(dataset),
        )

        manifest = runner.run(make_config()).manifest

        assert manifest.simulator_max_steps == 2
        assert "simulator_max_steps_unavailable" not in manifest.limitations

    def test_default_simulator_records_default_max_steps(self) -> None:
        manifest = ExperimentRunner().run(make_config()).manifest

        assert manifest.simulator_max_steps == DEFAULT_MAX_STEPS

    def test_simulator_without_max_steps_reports_unavailable(self, dataset, registry) -> None:
        manifest = manifest_for(dataset, registry, simulator=FailingSimulator())

        assert manifest.simulator_max_steps is None
        assert "simulator_max_steps_unavailable" in manifest.limitations

    def test_injected_dataset_metadata_is_recorded(self) -> None:
        dataset = build_dataset(DatasetConfig(seed=7))
        registry = build_registry(dataset)

        manifest = manifest_for(dataset, registry)

        assert manifest.dataset_seed == 7
        assert manifest.dataset_version == dataset.dataset_version
        assert "dataset_metadata_unavailable" not in manifest.limitations

    def test_unknown_dataset_metadata_is_reported(self, dataset, registry) -> None:
        manifest = manifest_for(dataset, registry, dataset=MetadataFreeDataset(dataset))

        assert manifest.dataset_seed is None
        assert manifest.dataset_version is None
        assert "dataset_metadata_unavailable" in manifest.limitations
        assert manifest.dataset_seed != 20261124

    def test_different_ground_truth_mappings_have_different_fingerprints(
        self, dataset, registry
    ) -> None:
        first = manifest_for(
            dataset, registry, ground_truth={"alpha": True}
        )
        second = manifest_for(
            dataset, registry, ground_truth={"beta": False}
        )

        assert first.ground_truth_available is True
        assert second.ground_truth_available is True
        assert first.ground_truth_fingerprint is not None
        assert second.ground_truth_fingerprint is not None
        assert first.ground_truth_fingerprint != second.ground_truth_fingerprint
        assert "alpha" not in first.ground_truth_fingerprint
        assert "beta" not in second.ground_truth_fingerprint

    def test_equivalent_ground_truth_mappings_share_fingerprint(
        self, dataset, registry
    ) -> None:
        first = manifest_for(
            dataset,
            registry,
            ground_truth={"alpha": True, "beta": False, "gamma": True},
        )
        second = manifest_for(
            dataset,
            registry,
            ground_truth={"gamma": True, "alpha": True, "beta": False},
        )

        assert first.ground_truth_fingerprint == second.ground_truth_fingerprint
        assert first.ground_truth_fingerprint.startswith("sha256:")

    def test_absent_ground_truth_has_no_fingerprint(self, dataset, registry) -> None:
        manifest = manifest_for(dataset, registry)

        assert manifest.ground_truth_available is False
        assert manifest.ground_truth_fingerprint is None

    def test_default_pipeline_is_fully_fingerprinted(self) -> None:
        manifest = ExperimentRunner().run(make_config()).manifest

        assert manifest.pipeline_fingerprint is not None
        assert "SecurityBaseline" in manifest.pipeline_fingerprint
        assert "injected_pipeline_not_fully_fingerprinted" not in manifest.limitations
        assert "pipeline_configuration_unavailable" not in manifest.limitations

    def test_injected_pipeline_is_marked_as_incompletely_fingerprinted(
        self, dataset, registry
    ) -> None:
        manifest = manifest_for(
            dataset, registry, pipeline=GatewayExecutionPipeline(registry)
        )

        assert manifest.pipeline_fingerprint is not None
        assert "injected_pipeline_not_fully_fingerprinted" in manifest.limitations

    def test_unknown_pipeline_configuration_is_reported(self, dataset, registry) -> None:
        manifest = manifest_for(dataset, registry, pipeline=OpaquePipeline())

        assert manifest.pipeline_fingerprint is None
        assert "pipeline_configuration_unavailable" in manifest.limitations


class TestExperimentConfigValidation:
    @pytest.mark.parametrize(
        "overrides",
        [
            {"experiment_id": ""},
            {"experiment_id": "   "},
            {"scenario_ids": []},
            {"scenario_ids": ["SCN-99"]},
            {"scenario_ids": ["SCN-01", "SCN-01"]},
            {"scenario_ids": ["  "]},
            {"agent_profile_names": []},
            {"agent_profile_names": ["unknown-profile"]},
            {"agent_profile_names": ["compliant", "compliant"]},
            {"strategies": []},
            {"strategies": ["not-a-strategy"]},
            {"strategies": [EnforcementStrategy.TASK_CONTRACT] * 2},
            {"repetitions": 0},
        ],
    )
    def test_invalid_configs_are_rejected(self, overrides: dict[str, Any]) -> None:
        with pytest.raises((ValueError, ValidationError)):
            make_config(**overrides)

    def test_unknown_fields_are_rejected(self) -> None:
        with pytest.raises(ValidationError):
            make_config(unexpected=True)
