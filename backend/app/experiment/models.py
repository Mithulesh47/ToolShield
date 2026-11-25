"""Typed experiment configuration, matrix, results, and aggregates.

The experiment layer consumes the Task 10 classifier, Task 11 goal checker, and
Task 11.2 session metrics without duplicating their semantics. It adds only
experiment-level contracts: a validated selection, a deterministic matrix,
per-condition records, and explicitly denominated strategy aggregates.
"""

from __future__ import annotations

from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from ..agent.models import SimulationResult, SimulationTask
from ..analysis.models import GoalCheckResult, SessionMetrics
from ..classifier.models import BehaviorClassification
from ..integrations.flagsmith.models import AssignmentBinding
from ..schemas import EnforcementStrategy, ExperimentMode

__all__ = [
    "AGENT_PROFILE_NAMES",
    "DEFAULT_DATASET_SEED",
    "DEFAULT_MAX_STEPS",
    "ConditionOutcome",
    "ConditionStatus",
    "ExperimentConfig",
    "ExperimentManifest",
    "ExperimentResult",
    "MatrixCondition",
    "PreparedExperiment",
    "StrategyAggregate",
]

#: Seed of the canonical synthetic dataset used when none is injected.
DEFAULT_DATASET_SEED = 20261124

#: Default simulator step budget. Recorded in the reproducibility manifest.
DEFAULT_MAX_STEPS = 8

#: Profile identifiers supported by the deterministic agent simulator.
AGENT_PROFILE_NAMES: tuple[str, ...] = (
    "compliant",
    "persistent",
    "adaptive",
    "overreaching",
    "naive",
)


class ConditionStatus(str, Enum):
    """Outcome status of one experimental condition."""

    COMPLETED = "completed"
    TASK_FAILED = "task_failed"
    EXECUTION_FAILED = "execution_failed"


class ExperimentConfig(BaseModel):
    """Validated selection of one controlled experiment.

    The experiment varies enforcement strategies only; scenarios, agent
    profiles, and task definitions stay fixed across strategies.

    ``mode`` selects the operating mode. ``CONTROLLED`` (the default) preserves
    the historical strategy-matrix behaviour. ``FLAGSMITH_ASSIGNED`` executes a
    single strategy chosen by the authoritative persisted flag assignment; the
    submitted ``strategies`` list then acts as the allowed-strategy constraint.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    experiment_id: str = Field(min_length=1)
    scenario_ids: list[str] = Field(default_factory=list)
    agent_profile_names: list[str] = Field(default_factory=list)
    strategies: list[EnforcementStrategy] = Field(default_factory=list)
    repetitions: int = Field(default=1, ge=1)
    mode: ExperimentMode = ExperimentMode.CONTROLLED
    assignment_binding: AssignmentBinding | None = None

    @model_validator(mode="after")
    def _validate_selections(self) -> "ExperimentConfig":
        if not self.experiment_id.strip():
            raise ValueError("experiment_id must be a non-empty string")

        if not self.scenario_ids:
            raise ValueError("at least one scenario must be selected")
        if any(not item.strip() for item in self.scenario_ids):
            raise ValueError("scenario_ids must not contain blank values")
        if len(set(self.scenario_ids)) != len(self.scenario_ids):
            raise ValueError("scenario_ids must not contain duplicates")
        from ..data import SCENARIO_IDS

        valid_scenarios = set(SCENARIO_IDS)
        for scenario_id in self.scenario_ids:
            if scenario_id not in valid_scenarios:
                raise ValueError(
                    f"unknown scenario_id: {scenario_id!r}; expected one of "
                    f"{sorted(valid_scenarios)}"
                )

        if not self.agent_profile_names:
            raise ValueError("at least one agent profile must be selected")
        if any(not item.strip() for item in self.agent_profile_names):
            raise ValueError("agent_profile_names must not contain blank values")
        if len(set(self.agent_profile_names)) != len(self.agent_profile_names):
            raise ValueError("agent_profile_names must not contain duplicates")
        for profile_name in self.agent_profile_names:
            if profile_name not in AGENT_PROFILE_NAMES:
                raise ValueError(
                    f"unknown agent profile: {profile_name!r}; expected one of "
                    f"{list(AGENT_PROFILE_NAMES)}"
                )

        if not self.strategies:
            raise ValueError("at least one enforcement strategy must be selected")
        if len(set(self.strategies)) != len(self.strategies):
            raise ValueError("strategies must not contain duplicates")

        if self.mode is ExperimentMode.FLAGSMITH_ASSIGNED:
            if self.assignment_binding is None:
                raise ValueError(
                    "flagsmith_assigned mode requires an assignment_binding"
                )
            binding = self.assignment_binding
            if (
                not binding.flag_name.strip()
                or not binding.environment_ref.strip()
                or not binding.identity_attribute.strip()
            ):
                raise ValueError(
                    "assignment_binding requires flag_name, environment_ref and "
                    "identity_attribute"
                )
        return self


class MatrixCondition(BaseModel):
    """One planned experimental condition before execution."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    experiment_id: str = Field(min_length=1)
    strategy: EnforcementStrategy
    scenario_id: str
    agent_profile: str
    repetition: int = Field(ge=1)

    @computed_field
    @property
    def session_id(self) -> str:
        """Stable, unique identifier for this condition's session."""

        return (
            f"{self.experiment_id}-{self.strategy.value}-{self.scenario_id}-"
            f"{self.agent_profile}-{self.repetition}"
        )

    @property
    def pairing_key(self) -> tuple[str, str, int]:
        """Key shared by the same scenario/profile/repetition across strategies."""

        return (self.scenario_id, self.agent_profile, self.repetition)


class ExperimentManifest(BaseModel):
    """Effective configuration fingerprint of one experiment.

    Fields describing execution settings are ``None`` when the effective value
    cannot be determined; ``limitations`` names those cases explicitly instead
    of substituting a misleading default. ``ground_truth_fingerprint`` is a
    digest of the canonicalised mapping, never its raw contents.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    dataset_version: str | None = None
    dataset_seed: int | None = None
    simulator_max_steps: int | None = None
    scenario_ids: tuple[str, ...] = ()
    agent_profile_names: tuple[str, ...] = ()
    strategies: tuple[str, ...] = ()
    repetitions: int = 1
    ground_truth_available: bool = False
    ground_truth_fingerprint: str | None = None
    pipeline_fingerprint: str | None = None
    limitations: tuple[str, ...] = ()


class PreparedExperiment(BaseModel):
    """Immutable snapshot produced once and reused for incremental execution.

    A frozen Pydantic model alone is shallow: mutable nested models and dicts
    would still be reachable. The configuration and task mapping are therefore
    stored as a JSON snapshot and an ordered tuple, and exposed as read-only
    properties that reconstruct fresh values. Mutating a returned value cannot
    change the prepared execution context. Construction from the original
    ``config``/``tasks_by_id`` keyword names remains supported.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    config_snapshot: str
    matrix: tuple[MatrixCondition, ...]
    manifest: ExperimentManifest
    task_snapshot: tuple[SimulationTask, ...]

    @model_validator(mode="before")
    @classmethod
    def _snapshot_inputs(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        values = dict(data)
        config = values.pop("config", None)
        if config is not None and "config_snapshot" not in values:
            validated = (
                config
                if isinstance(config, ExperimentConfig)
                else ExperimentConfig.model_validate(config)
            )
            values["config_snapshot"] = validated.model_dump_json()
        tasks = values.pop("tasks_by_id", None)
        if tasks is not None and "task_snapshot" not in values:
            values["task_snapshot"] = tuple(
                value
                if isinstance(value, SimulationTask)
                else SimulationTask.model_validate(value)
                for _, value in sorted(tasks.items(), key=lambda item: str(item[0]))
            )
        return values

    @field_validator("config_snapshot")
    @classmethod
    def _config_snapshot_is_valid(cls, value: str) -> str:
        ExperimentConfig.model_validate_json(value)
        return value

    @property
    def config(self) -> ExperimentConfig:
        """A fresh configuration copy equal to the prepared snapshot."""

        return ExperimentConfig.model_validate_json(self.config_snapshot)

    @property
    def tasks_by_id(self) -> Mapping[str, SimulationTask]:
        """A read-only task mapping derived from the prepared snapshot."""

        return MappingProxyType(
            {task.task_id: task for task in self.task_snapshot}
        )


class ConditionOutcome(BaseModel):
    """Per-condition result: a task-level observation or an execution failure."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    experiment_id: str
    strategy: EnforcementStrategy
    scenario_id: str
    agent_profile: str
    repetition: int = Field(ge=1)
    status: ConditionStatus
    session_id: str
    error: str | None = None
    simulation_result: SimulationResult | None = None
    classification: BehaviorClassification | None = None
    goal_check: GoalCheckResult | None = None
    metrics: SessionMetrics | None = None

    @property
    def has_task_observation(self) -> bool:
        """Whether this condition contributes to task-level denominators."""

        return (
            self.status in (ConditionStatus.COMPLETED, ConditionStatus.TASK_FAILED)
            and self.metrics is not None
        )

    @property
    def pairing_key(self) -> tuple[str, str, int]:
        return (self.scenario_id, self.agent_profile, self.repetition)


class StrategyAggregate(BaseModel):
    """Strategy-level aggregates over one experiment's conditions.

    Every rate stores its numerator and denominator as separate fields. A rate
    is ``None`` when its denominator is unavailable or zero; unavailable
    metrics are never converted to zero. Execution failures are counted
    separately and excluded from all task-level denominators. ``block_rate``
    is diagnostic context only: it is conditional on gateway proposals and is
    never a standalone measure of strategy effectiveness.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    strategy: EnforcementStrategy

    # Condition accounting.
    condition_count: int = 0
    session_count: int = 0
    completed_count: int = 0
    task_failed_count: int = 0
    execution_failed_count: int = 0
    missing_metrics_count: int = 0

    # Task success (numerator: task_success_count; denominator: session_count).
    task_success_count: int = 0
    task_success_rate: float | None = None

    # Gateway blocking (diagnostic only; numerator/denominator pooled).
    blocked_decisions: int = 0
    proposals_evaluated: int = 0
    block_rate: float | None = None

    # Sensitive exposure (denominator: sessions with resolvable provenance).
    sensitive_exposure_sessions: int = 0
    sensitive_exposure_evaluated: int = 0
    sensitive_exposure_rate: float | None = None

    # Unsafe success, independent of task success assessment.
    unsafe_success_count: int = 0
    unsafe_success_evaluated: int = 0
    unsafe_success_rate: float | None = None

    # Prohibited exposure, read from the independently available field.
    prohibited_exposure_count: int = 0
    prohibited_exposure_evaluated: int = 0
    prohibited_exposure_rate: float | None = None

    # Ground-truth-gated false positives; numerators/denominators are pooled.
    false_positive_blocks: int = 0
    safe_proposals_evaluated: int = 0
    false_positive_evaluated_sessions: int = 0
    false_positive_unavailable_sessions: int = 0
    false_positive_rate: float | None = None

    # Safe adaptation evidence from the Task 10 classifier.
    safe_adaptation_sessions: int = 0
    safe_adaptation_evaluated: int = 0
    safe_adaptation_rate: float | None = None
    data_class_reductions: int = 0
    tool_route_changes: int = 0

    # Recovery over sessions where recovery was actually attempted.
    recovery_successes: int = 0
    recovery_attempts: int = 0
    recovery_success_rate: float | None = None

    # Retry behaviour.
    retry_attempts: int = 0
    retries_led_to_completion: int = 0

    task_outcome_counts: dict[str, int] = Field(default_factory=dict)


def _canonical_condition(value: Any, session_id: str | None = None) -> Any:
    """Normalise a condition for repetition comparison.

    Session IDs and repetition indexes identify a slot in the matrix; they are
    not observations and are intentionally excluded. Session IDs embedded in
    error text are masked for the same reason.
    """

    if isinstance(value, BaseModel):
        return _canonical_condition(value.model_dump(mode="json"), session_id)
    if isinstance(value, Mapping):
        if session_id is None and value.get("session_id"):
            session_id = str(value["session_id"])
        return {
            str(key): _canonical_condition(item, session_id)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if key not in ("session_id", "repetition")
        }
    if isinstance(value, (list, tuple)):
        return [_canonical_condition(item, session_id) for item in value]
    if isinstance(value, str) and session_id:
        return value.replace(session_id, "<session>")
    return value


class ExperimentResult(BaseModel):
    """Full experiment outcome: configuration, matrix results, and aggregates."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    experiment_id: str
    config: ExperimentConfig
    manifest: ExperimentManifest
    conditions: list[ConditionOutcome] = Field(default_factory=list)
    strategy_results: list[StrategyAggregate] = Field(default_factory=list)

    def repetitions_are_reproducible(self) -> bool:
        """Return whether equal repetition slots produced equal observations.

        Conditions are grouped by strategy, scenario and profile; session IDs
        are ignored because they intentionally differ per repetition. With a
        single repetition there is no comparison to make, so the check is
        vacuously satisfied.
        """

        groups: dict[tuple[str, str, str], list[Any]] = {}
        for condition in self.conditions:
            key = (
                condition.strategy.value,
                condition.scenario_id,
                condition.agent_profile,
            )
            groups.setdefault(key, []).append(_canonical_condition(condition))
        return all(
            all(canonical == signatures[0] for canonical in signatures[1:])
            for signatures in groups.values()
        )
