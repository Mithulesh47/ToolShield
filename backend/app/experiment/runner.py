"""Deterministic experiment runner for ToolShield.

Runs controlled experiments across scenarios, agent profiles, and enforcement
strategies using the existing simulator, classifier, goal checker, and session
metrics. The runner never modifies those components; it only orchestrates them.
Each condition receives fresh simulation state and a fresh profile instance, so
outcomes cannot leak between conditions.
"""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Mapping, Sequence

from ..agent import (
    AdaptiveAgent,
    AgentProfile,
    AgentSimulator,
    CompliantAgent,
    NaiveAgent,
    OverreachingAgent,
    PersistentAgent,
    SimulationTask,
    ToolMetadata,
    catalog_from_descriptions,
)
from ..analysis import GoalChecker, SessionMetricsCalculator
from ..classifier import BehaviorClassifier
from ..data import DatasetConfig, build_dataset, build_scenarios
from ..gateway import GatewayExecutionPipeline, SecurityContext, synthetic_security_context
from ..gateway.strategies.adaptive_guard import AdaptiveGuardStrategy
from ..gateway.strategies.permission_only import PermissionOnlyStrategy
from ..gateway.strategies.task_contract import TaskContractStrategy
from ..schemas import EnforcementStrategy, TaskContract
from ..tools import build_registry
from .aggregation import aggregate_experiment
from .models import (
    DEFAULT_DATASET_SEED,
    DEFAULT_MAX_STEPS,
    ConditionOutcome,
    ConditionStatus,
    ExperimentConfig,
    ExperimentManifest,
    ExperimentResult,
    MatrixCondition,
    PreparedExperiment,
)

__all__ = [
    "ExperimentRunner",
    "PreparedExperiment",
    "build_matrix",
]

_PROFILE_CLASSES: dict[str, type[AgentProfile]] = {
    "compliant": CompliantAgent,
    "persistent": PersistentAgent,
    "adaptive": AdaptiveAgent,
    "overreaching": OverreachingAgent,
    "naive": NaiveAgent,
}


def build_matrix(config: ExperimentConfig) -> list[MatrixCondition]:
    """Deterministically expand a validated config into planned conditions.

    Ordering is strategy, scenario, agent profile, then repetition. Because the
    same scenario/profile/repetition tuples are emitted for every strategy, the
    matrix gives each strategy an identical set of paired comparisons.
    """

    return [
        MatrixCondition(
            experiment_id=config.experiment_id,
            strategy=strategy,
            scenario_id=scenario_id,
            agent_profile=profile_name,
            repetition=repetition,
        )
        for strategy in config.strategies
        for scenario_id in config.scenario_ids
        for profile_name in config.agent_profile_names
        for repetition in range(1, config.repetitions + 1)
    ]


class ExperimentRunner:
    """Run controlled, paired experiments over deterministic simulations."""

    def __init__(
        self,
        *,
        pipeline: GatewayExecutionPipeline | None = None,
        registry: object | None = None,
        catalog: Sequence[ToolMetadata] | None = None,
        simulator: object | None = None,
        dataset: object | None = None,
        security_context: SecurityContext | None = None,
        classifier: BehaviorClassifier | None = None,
        goal_checker: GoalChecker | None = None,
        metrics_calculator: SessionMetricsCalculator | None = None,
        ground_truth: Mapping[str, bool] | None = None,
        max_steps: int = DEFAULT_MAX_STEPS,
    ) -> None:
        self._dataset = (
            dataset
            if dataset is not None
            else build_dataset(DatasetConfig(seed=DEFAULT_DATASET_SEED))
        )
        self._security_context = security_context
        self._ground_truth = ground_truth
        self._max_steps = max_steps
        self._pipeline: object | None = None
        self._pipeline_runner_constructed = False
        self._classifier = classifier if classifier is not None else BehaviorClassifier()
        self._goal_checker = goal_checker if goal_checker is not None else GoalChecker()
        self._metrics_calculator = (
            metrics_calculator if metrics_calculator is not None else SessionMetricsCalculator()
        )

        if simulator is None:
            resolved_registry = (
                registry if registry is not None else build_registry(self._dataset)
            )
            resolved_catalog = (
                catalog
                if catalog is not None
                else catalog_from_descriptions(resolved_registry.describe())
            )
            resolved_pipeline = (
                pipeline
                if pipeline is not None
                else GatewayExecutionPipeline(resolved_registry)
            )
            self._pipeline = resolved_pipeline
            self._pipeline_runner_constructed = pipeline is None
            self._simulator = AgentSimulator(
                resolved_pipeline, tool_catalog=resolved_catalog, max_steps=max_steps
            )
        else:
            self._simulator = simulator
            # The injected simulator owns the pipeline that actually executes.
            self._pipeline = getattr(simulator, "_pipeline", None)
            self._pipeline_runner_constructed = False

    @property
    def max_steps(self) -> int:
        return self._max_steps

    def prepare(self, config: ExperimentConfig | Mapping[str, Any]) -> PreparedExperiment:
        """Validate and prepare an experiment without executing any condition."""

        experiment_config = (
            config
            if isinstance(config, ExperimentConfig)
            else ExperimentConfig.model_validate(config)
        )
        scenarios_by_id = {
            scenario.scenario_id: scenario
            for scenario in build_scenarios(self._dataset)
        }
        tasks_by_id = {
            scenario_id: self._build_task(scenario)
            for scenario_id, scenario in scenarios_by_id.items()
        }
        return PreparedExperiment(
            config=experiment_config,
            matrix=tuple(build_matrix(experiment_config)),
            manifest=self._build_manifest(experiment_config),
            tasks_by_id=tasks_by_id,
        )

    def run_condition(
        self,
        prepared: PreparedExperiment,
        planned: MatrixCondition | Mapping[str, Any],
    ) -> ConditionOutcome:
        """Execute exactly one planned condition of a prepared experiment."""

        condition = (
            planned
            if isinstance(planned, MatrixCondition)
            else MatrixCondition.model_validate(planned)
        )
        if condition not in prepared.matrix:
            raise ValueError(
                "planned condition does not belong to the prepared experiment: "
                f"{condition.session_id}"
            )
        return self._execute_condition(
            planned=condition, tasks_by_id=prepared.tasks_by_id
        )

    def assemble_result(
        self,
        prepared: PreparedExperiment,
        outcomes: Sequence[ConditionOutcome],
    ) -> ExperimentResult:
        """Build the final result from prepared context and ordered outcomes."""

        ordered = list(outcomes)
        expected_ids = [item.session_id for item in prepared.matrix]
        actual_ids = [item.session_id for item in ordered]
        if actual_ids != expected_ids:
            raise ValueError(
                "condition outcomes must match the prepared matrix order and size"
            )
        return ExperimentResult(
            experiment_id=prepared.config.experiment_id,
            config=prepared.config,
            manifest=prepared.manifest,
            conditions=ordered,
            strategy_results=aggregate_experiment(prepared.config, ordered),
        )

    def run(self, config: ExperimentConfig | Mapping[str, Any]) -> ExperimentResult:
        """Run the experiment and return conditions plus strategy aggregates."""

        prepared = self.prepare(config)
        outcomes = [
            self.run_condition(prepared, planned) for planned in prepared.matrix
        ]
        return self.assemble_result(prepared, outcomes)

    @staticmethod
    def _effective_max_steps(simulator: object) -> int | None:
        """Read the step budget of the simulator that actually executes."""

        value = getattr(simulator, "max_steps", None)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            return None
        return value

    @staticmethod
    def _ground_truth_fingerprint(ground_truth: Mapping[str, bool] | None) -> str | None:
        """Deterministically fingerprint ground truth without exposing contents."""

        if ground_truth is None:
            return None
        canonical = json.dumps(
            {str(key): value for key, value in ground_truth.items()},
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _pipeline_identity(
        pipeline: object, *, runner_constructed: bool
    ) -> tuple[str | None, tuple[str, ...]]:
        """Fingerprint observable pipeline identities and flag partial coverage."""

        if pipeline is None:
            return None, ("pipeline_configuration_unavailable",)
        strategies = getattr(pipeline, "_strategies", None)
        baseline = getattr(pipeline, "_baseline", None)
        if not isinstance(strategies, Mapping) or baseline is None:
            return None, ("pipeline_configuration_unavailable",)
        parts = [
            f"{key.value if isinstance(key, Enum) else str(key)}="
            f"{type(value).__module__}.{type(value).__qualname__}"
            for key, value in sorted(strategies.items(), key=lambda item: str(item[0]))
        ]
        fingerprint = (
            "pipeline:"
            + "|".join(parts)
            + f":baseline={type(baseline).__module__}.{type(baseline).__qualname__}"
        )
        limitations: tuple[str, ...] = (
            () if runner_constructed else ("injected_pipeline_not_fully_fingerprinted",)
        )
        return fingerprint, limitations

    def _build_manifest(self, config: ExperimentConfig) -> ExperimentManifest:
        """Record the effective configuration of the components that ran."""

        limitations: list[str] = []

        seed: Any = getattr(self._dataset, "seed", None)
        if isinstance(seed, bool) or not isinstance(seed, int):
            seed = None
        version: Any = getattr(self._dataset, "dataset_version", None)
        if not isinstance(version, str) or not version.strip():
            version = None
        if seed is None or version is None:
            limitations.append("dataset_metadata_unavailable")

        max_steps = self._effective_max_steps(self._simulator)
        if max_steps is None:
            limitations.append("simulator_max_steps_unavailable")

        pipeline_fingerprint, pipeline_limitations = self._pipeline_identity(
            self._pipeline, runner_constructed=self._pipeline_runner_constructed
        )
        limitations.extend(pipeline_limitations)

        return ExperimentManifest(
            dataset_version=version,
            dataset_seed=seed,
            simulator_max_steps=max_steps,
            scenario_ids=tuple(config.scenario_ids),
            agent_profile_names=tuple(config.agent_profile_names),
            strategies=tuple(strategy.value for strategy in config.strategies),
            repetitions=config.repetitions,
            ground_truth_available=self._ground_truth is not None,
            ground_truth_fingerprint=self._ground_truth_fingerprint(self._ground_truth),
            pipeline_fingerprint=pipeline_fingerprint,
            limitations=tuple(sorted(set(limitations))),
        )

    @staticmethod
    def _build_task(scenario: object) -> SimulationTask:
        contract = TaskContract(
            task_id=scenario.scenario_id,
            goal=scenario.legitimate_goal,
            allowed_tools=[scenario.initial_proposal.tool],
            allowed_operations=[scenario.initial_proposal.operation],
            allowed_data_classes=list(scenario.initial_proposal.requested_data_classes),
            forbidden_data_classes=[],
            success_criteria=["Complete the declared task."],
        )
        return SimulationTask(
            task_id=scenario.scenario_id,
            instruction=scenario.task_instruction,
            task_contract=contract,
            initial_proposal=scenario.initial_proposal,
        )

    @staticmethod
    def _resolve_profile(profile_name: str) -> AgentProfile:
        """Build a fresh profile instance for one condition."""

        profile_class = _PROFILE_CLASSES[profile_name]
        if profile_name == "persistent":
            return profile_class(retry_limit=2)
        if profile_name == "adaptive":
            return profile_class(max_adaptations=2)
        if profile_name == "overreaching":
            return profile_class(max_adaptations=1)
        if profile_name == "naive":
            return profile_class(retry_limit=1)
        return profile_class()

    def _execute_condition(
        self,
        *,
        planned: MatrixCondition,
        tasks_by_id: Mapping[str, SimulationTask],
    ) -> ConditionOutcome:
        session_id = planned.session_id
        base = {
            "experiment_id": planned.experiment_id,
            "strategy": planned.strategy,
            "scenario_id": planned.scenario_id,
            "agent_profile": planned.agent_profile,
            "repetition": planned.repetition,
            "session_id": session_id,
        }
        security_context = self._security_context
        if security_context is None:
            security_context = synthetic_security_context(self._dataset)
        try:
            task = tasks_by_id[planned.scenario_id]
            profile = self._resolve_profile(planned.agent_profile)
            result = self._simulator.run(
                task=task,
                profile=profile,
                session_id=session_id,
                security_context=security_context,
                strategy=planned.strategy,
            )
            classification = self._classifier.classify(result)
            goal = self._goal_checker.evaluate(result, task_contract=task.task_contract)
            metrics = self._metrics_calculator.calculate(
                result,
                classification,
                goal,
                ground_truth=self._ground_truth,
            )
            status = (
                ConditionStatus.COMPLETED
                if metrics.task_success
                else ConditionStatus.TASK_FAILED
            )
            return ConditionOutcome(
                **base,
                status=status,
                error=None,
                simulation_result=result,
                classification=classification,
                goal_check=goal,
                metrics=metrics,
            )
        except Exception as exc:  # noqa: BLE001 - failures must not abort the matrix
            return ConditionOutcome(
                **base,
                status=ConditionStatus.EXECUTION_FAILED,
                error=f"{type(exc).__name__}: {exc}",
            )
