"""Experiment runner for ToolShield: matrix, execution, and aggregation.

Public API::

    from backend.app.experiment import ExperimentConfig, ExperimentRunner

    result = ExperimentRunner().run(ExperimentConfig(...))
"""

from .aggregation import aggregate_experiment, aggregate_strategy, condition_pairs
from .models import (
    AGENT_PROFILE_NAMES,
    DEFAULT_DATASET_SEED,
    DEFAULT_MAX_STEPS,
    ConditionOutcome,
    ConditionStatus,
    ExperimentConfig,
    ExperimentManifest,
    ExperimentResult,
    MatrixCondition,
    PreparedExperiment,
    StrategyAggregate,
)
from .runner import ExperimentRunner, build_matrix

__all__ = [
    "AGENT_PROFILE_NAMES",
    "DEFAULT_DATASET_SEED",
    "DEFAULT_MAX_STEPS",
    "ConditionOutcome",
    "ConditionStatus",
    "ExperimentConfig",
    "ExperimentManifest",
    "ExperimentResult",
    "ExperimentRunner",
    "MatrixCondition",
    "PreparedExperiment",
    "StrategyAggregate",
    "aggregate_experiment",
    "aggregate_strategy",
    "build_matrix",
    "condition_pairs",
]
