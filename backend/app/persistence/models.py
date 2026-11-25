"""Typed persistence records and deterministic JSON helpers.

The records mirror the normalized SQLite tables; nested domain payloads are
stored as canonical JSON strings produced from the existing Pydantic domain
models rather than duplicated into new schemas.
"""

from __future__ import annotations

import json
from enum import Enum
from typing import TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..analysis.models import SessionMetrics
from ..classifier.models import BehaviorClassification
from ..experiment.models import (
    ConditionOutcome,
    ExperimentConfig,
    ExperimentManifest,
    StrategyAggregate,
)
from ..integrations.flagsmith.errors import InvalidAssignmentError
from ..integrations.flagsmith.models import FlagAssignment
from ..schemas import EnforcementStrategy

__all__ = [
    "SCHEMA_VERSION",
    "SCHEMA_VERSION_TEXT",
    "AggregateRecord",
    "ConditionRecord",
    "ConditionState",
    "ExperimentProgress",
    "ExperimentRecord",
    "ExperimentStatus",
    "dump_model",
    "load_model",
]

#: Initial SQLite schema version, also stored in ``PRAGMA user_version``.
SCHEMA_VERSION = 2
SCHEMA_VERSION_TEXT = str(SCHEMA_VERSION)


class ExperimentStatus(str, Enum):
    """Lifecycle status of a persisted experiment."""

    CREATED = "CREATED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ConditionState(str, Enum):
    """Execution state of one planned matrix condition."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    EXECUTION_FAILED = "EXECUTION_FAILED"


ModelT = TypeVar("ModelT", bound=BaseModel)


def dump_model(model: BaseModel) -> str:
    """Serialize a domain model to deterministic, round-trippable JSON.

    Computed fields (for example ``MatrixCondition.session_id`` and the derived
    fields on ``SimulationResult``) are excluded because they are not accepted
    as input by the domain models and can always be recomputed.
    """

    return json.dumps(
        model.model_dump(mode="json", exclude_computed_fields=True),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def load_model(payload: str, model: type[ModelT]) -> ModelT:
    """Deserialize a stored JSON payload into its original domain model."""

    return model.model_validate_json(payload)


class ExperimentRecord(BaseModel):
    """Normalized experiment lifecycle row."""

    model_config = ConfigDict(extra="forbid")

    experiment_id: str
    status: ExperimentStatus
    config_json: str
    manifest_json: str | None = None
    error: str | None = None
    created_at: str
    started_at: str | None = None
    completed_at: str | None = None
    conditions_planned: int = 0
    conditions_completed: int = 0
    conditions_failed_execution: int = 0
    conditions_pending: int = 0
    conditions_running: int = 0
    assignment_json: str | None = None
    schema_version: str = SCHEMA_VERSION_TEXT

    @property
    def config(self) -> ExperimentConfig:
        return load_model(self.config_json, ExperimentConfig)

    @property
    def manifest(self) -> ExperimentManifest | None:
        if self.manifest_json is None:
            return None
        return load_model(self.manifest_json, ExperimentManifest)

    @property
    def assignment(self) -> FlagAssignment | None:
        if self.assignment_json is None:
            return None
        from .repository import PersistenceError

        try:
            return load_model(self.assignment_json, FlagAssignment)
        except (ValidationError, InvalidAssignmentError) as exc:
            raise PersistenceError("invalid assignment JSON") from exc

    @property
    def progress(self) -> "ExperimentProgress":
        return ExperimentProgress(
            planned=self.conditions_planned,
            completed=self.conditions_completed,
            execution_failed=self.conditions_failed_execution,
            pending=self.conditions_pending,
            running=self.conditions_running,
        )


class ExperimentProgress(BaseModel):
    """Condition counts for one experiment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    planned: int = Field(ge=0)
    completed: int = Field(ge=0)
    execution_failed: int = Field(ge=0)
    pending: int = Field(ge=0)
    running: int = Field(ge=0)


class ConditionRecord(BaseModel):
    """Normalized planned/executed matrix-condition row."""

    model_config = ConfigDict(extra="forbid")

    pk: int | None = None
    experiment_id: str
    matrix_index: int = Field(ge=0)
    session_id: str
    strategy: EnforcementStrategy
    scenario_id: str
    agent_profile: str
    repetition: int = Field(ge=1)
    state: ConditionState
    error: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    outcome_json: str | None = None

    @property
    def outcome(self) -> ConditionOutcome | None:
        if self.outcome_json is None:
            return None
        return load_model(self.outcome_json, ConditionOutcome)

    @property
    def simulation_result(self):
        outcome = self.outcome
        return None if outcome is None else outcome.simulation_result

    @property
    def classification(self) -> BehaviorClassification | None:
        outcome = self.outcome
        return None if outcome is None else outcome.classification

    @property
    def metrics(self) -> SessionMetrics | None:
        outcome = self.outcome
        return None if outcome is None else outcome.metrics


class AggregateRecord(BaseModel):
    """Normalized strategy-aggregate row."""

    model_config = ConfigDict(extra="forbid")

    experiment_id: str
    strategy: EnforcementStrategy
    aggregate_json: str
    computed_at: str

    @property
    def aggregate(self) -> StrategyAggregate:
        return load_model(self.aggregate_json, StrategyAggregate)
