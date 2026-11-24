"""Typed read-only reconciliation findings."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict

from ..persistence.models import ExperimentStatus

__all__ = [
    "FindingSeverity",
    "ReconciliationFinding",
    "ReconciliationReport",
]


class FindingSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class ReconciliationFinding(BaseModel):
    """One deterministic diagnostic finding; never a repair instruction."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    severity: FindingSeverity
    entity: str | None = None
    message: str
    blocks_reconstruction: bool
    blocks_aggregate_finality: bool


class ReconciliationReport(BaseModel):
    """All findings for one persisted experiment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    experiment_id: str
    status: ExperimentStatus
    findings: tuple[ReconciliationFinding, ...] = ()
