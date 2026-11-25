"""SQLite persistence core for ToolShield experiments.

This package stores experiment lifecycle records, planned matrices, condition
outcomes and strategy aggregates. It does not execute experiments and has no
HTTP or service-layer dependencies.
"""

from .models import (
    SCHEMA_VERSION,
    AggregateRecord,
    ConditionRecord,
    ConditionState,
    ExperimentProgress,
    ExperimentRecord,
    ExperimentStatus,
    dump_model,
    load_model,
)
from .retrieval import (
    AggregateRetrieval,
    Completeness,
    ConditionRetrieval,
    ExperimentDetail,
)
from .repository import (
    ClaimConflictError,
    DuplicateAggregateError,
    DuplicateAssignmentError,
    DuplicateConditionError,
    DuplicateExperimentError,
    ExperimentRepository,
    InvalidTransitionError,
    MissingConditionError,
    MissingExperimentError,
    PersistenceError,
    SchemaVersionError,
)

__all__ = [
    "SCHEMA_VERSION",
    "AggregateRecord",
    "AggregateRetrieval",
    "Completeness",
    "ConditionRetrieval",
    "ExperimentDetail",
    "ClaimConflictError",
    "ConditionRecord",
    "ConditionState",
    "DuplicateAggregateError",
    "DuplicateAssignmentError",
    "DuplicateConditionError",
    "DuplicateExperimentError",
    "ExperimentProgress",
    "ExperimentRecord",
    "ExperimentRepository",
    "ExperimentStatus",
    "InvalidTransitionError",
    "MissingConditionError",
    "MissingExperimentError",
    "PersistenceError",
    "SchemaVersionError",
    "dump_model",
    "load_model",
]
