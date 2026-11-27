"""Experiment runner for ToolShield: matrix, execution, and aggregation.

Public API::

    from backend.app.experiment import ExperimentConfig, ExperimentRunner

    result = ExperimentRunner().run(ExperimentConfig(...))
"""

from .aggregation import aggregate_experiment, aggregate_strategy, condition_pairs
from .balancer import Assignment, BalancerConfig, TaskBalancer
from .batch import AsyncBatchRunner, BatchRunnerError
from .batch_models import (
    BatchConfig,
    BatchMode,
    BatchRunRead,
    BatchSessionRead,
    ExecutionMode,
    SegmentMetrics,
    SessionResultPayload,
)
from .factories import build_batch_components, build_batch_executor, build_batch_runner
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
from .segment_aggregation import aggregate_segments
from .tasks import TaskSpec, TaskType, build_task_specs

__all__ = [
    "AGENT_PROFILE_NAMES",
    "Assignment",
    "AsyncBatchRunner",
    "BalancerConfig",
    "BatchConfig",
    "BatchMode",
    "BatchRunRead",
    "BatchRunnerError",
    "BatchSessionRead",
    "ExecutionMode",
    "SegmentMetrics",
    "SessionResultPayload",
    "TaskBalancer",
    "TaskSpec",
    "TaskType",
    "aggregate_segments",
    "build_batch_components",
    "build_batch_executor",
    "build_batch_runner",
    "build_task_specs",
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
