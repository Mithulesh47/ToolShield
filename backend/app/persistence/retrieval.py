"""Read-only views of persisted experiments.

These models describe what is actually stored. They never invent outcomes,
metrics, sessions or aggregates that were not persisted.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from ..experiment.models import (
    ConditionOutcome,
    ExperimentConfig,
    ExperimentManifest,
    ExperimentResult,
    StrategyAggregate,
)
from ..integrations.flagsmith.models import FlagAssignment
from ..schemas import EnforcementStrategy, ExperimentMode
from .models import ConditionState, ExperimentProgress, ExperimentStatus

__all__ = [
    "AggregateRetrieval",
    "Completeness",
    "ConditionRetrieval",
    "ExperimentDetail",
]


class ConditionRetrieval(BaseModel):
    """One persisted planned condition and its optional stored outcome."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    matrix_index: int
    session_id: str
    strategy: EnforcementStrategy
    scenario_id: str
    agent_profile: str
    repetition: int
    state: ConditionState
    error: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    outcome: ConditionOutcome | None = None
    outcome_available: bool


class AggregateRetrieval(BaseModel):
    """One persisted strategy aggregate and its validation status."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    strategy: EnforcementStrategy
    computed_at: str
    aggregate: StrategyAggregate | None = None
    aggregate_available: bool


class Completeness(BaseModel):
    """Explicit description of what the persisted records can support."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ExperimentStatus
    execution_terminal: bool
    all_conditions_terminal: bool
    all_condition_outcomes_reconstructable: bool
    aggregates_present: bool
    aggregate_count: int
    expected_aggregate_count: int
    aggregates_final: bool
    result_reconstructable: bool
    warnings: tuple[str, ...] = ()


class ExperimentDetail(BaseModel):
    """Complete persisted view of one experiment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    experiment_id: str
    status: ExperimentStatus
    config: ExperimentConfig | None = None
    assignment: FlagAssignment | None = None
    manifest: ExperimentManifest | None = None
    error: str | None = None
    created_at: str
    started_at: str | None = None
    completed_at: str | None = None
    progress: ExperimentProgress
    conditions: tuple[ConditionRetrieval, ...] = ()
    aggregates: tuple[AggregateRetrieval, ...] = ()
    completeness: Completeness
    warnings: tuple[str, ...] = ()

    def _execution_config(self) -> ExperimentConfig | None:
        """Return the configuration that was actually executed.

        For ``FLAGSMITH_ASSIGNED`` experiments the effective execution
        configuration is derived from the authoritative persisted assignment:
        exactly the assigned strategy is executed. Controlled experiments
        execute their submitted strategy matrix unchanged.
        """

        config = self.config
        if config is None:
            return None
        if config.mode is not ExperimentMode.FLAGSMITH_ASSIGNED:
            return config
        assignment = self.assignment
        if assignment is None or assignment.variant not in config.strategies:
            return None
        return ExperimentConfig(
            experiment_id=config.experiment_id,
            scenario_ids=list(config.scenario_ids),
            agent_profile_names=list(config.agent_profile_names),
            strategies=[assignment.variant],
            repetitions=config.repetitions,
        )

    def to_result(self) -> ExperimentResult | None:
        """Reconstruct ``ExperimentResult`` only from complete persisted data."""

        if not self.completeness.result_reconstructable:
            return None
        config = self._execution_config()
        if config is None or self.manifest is None:
            return None
        outcomes = [condition.outcome for condition in self.conditions]
        aggregates = [item.aggregate for item in self.aggregates]
        if any(item is None for item in outcomes):
            return None
        if any(item is None for item in aggregates):
            return None
        return ExperimentResult(
            experiment_id=self.experiment_id,
            config=config,
            manifest=self.manifest,
            conditions=[item for item in outcomes if item is not None],
            strategy_results=[item for item in aggregates if item is not None],
        )
