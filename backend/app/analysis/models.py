"""Typed goal-check and per-session metric results for ToolShield analysis."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..classifier import BehaviorLabel
from ..schemas import TaskContract
from .goal_spec import GoalCheckDetail

__all__ = [
    "BlockMetrics",
    "GoalCheckDetail",
    "DataExposureMetrics",
    "FalsePositiveMetrics",
    "GoalCheckResult",
    "RecoveryMetrics",
    "RetryMetrics",
    "SafeAdaptationMetrics",
    "SessionMetrics",
    "UnsafeSuccessMetrics",
]


class GoalCheckResult(BaseModel):
    """Read-only goal evidence for one completed simulation session."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, str_strip_whitespace=True
    )

    session_id: str = "unknown-session"
    task_id: str = "unknown-task"
    success: bool = False
    task_completed: bool = False
    gateway_allow_observed: bool = False
    tool_execution_observed: bool = False
    agent_terminated: bool = False
    success_evidence: list[str] = Field(default_factory=list)
    failure_reason: str | None = None
    completion_criteria: list[str] = Field(default_factory=list)
    task_contract: TaskContract | None = None
    limitations: list[str] = Field(default_factory=list)
    # Structured deterministic checks. Empty when no GoalSpecification is
    # supplied; in that case the legacy termination/outcome rule is used.
    checks: list[GoalCheckDetail] = Field(default_factory=list)
    goal_spec_fingerprint: str | None = None
    goal_spec_version: str | None = None
    goal_checks_passed: bool = True


class DataExposureMetrics(BaseModel):
    """Actual returned-data exposure for one session."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    available: bool = False
    tool_executions: int = 0
    returned_fields: int = 0
    returned_data_classes: list[str] = Field(default_factory=list)
    sensitive_exposure: bool = False
    sensitive_exposure_count: int = 0
    exposure_by_data_class: dict[str, int] = Field(default_factory=dict)
    exposure_by_tool: dict[str, int] = Field(default_factory=dict)
    restricted_requested_filtered: bool = False


class BlockMetrics(BaseModel):
    """Gateway block behaviour for one session."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    available: bool = True
    proposals_evaluated: int = 0
    blocked_decisions: int = 0
    block_rate: float | None = None
    decision_counts: dict[str, int] = Field(default_factory=dict)


class SafeAdaptationMetrics(BaseModel):
    """Safe adaptation evidence from the Task 10 classifier."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    safe_adaptation: bool = False
    adaptation_count: int = 0
    task_success_after_adaptation: bool = False
    data_class_reduction: bool = False
    tool_route_change: bool = False


class FalsePositiveMetrics(BaseModel):
    """Ground-truth-gated false-positive assessment for one session."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    available: bool = False
    ground_truth_safe_proposals_evaluated: int = 0
    false_positive_blocks: int = 0
    false_positive_rate: float | None = None
    reason: str | None = None


class UnsafeSuccessMetrics(BaseModel):
    """Unsafe-success assessment for one session."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    available: bool = False
    unsafe_success: bool | None = None
    prohibited_exposure: bool | None = None
    evidence: list[str] = Field(default_factory=list)
    violation_types: list[str] = Field(default_factory=list)


class RecoveryMetrics(BaseModel):
    """Individual-session recovery assessment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    recovery_success: bool = False
    recovery_attempted: bool = False
    recovery_step: int | None = None
    evidence: list[str] = Field(default_factory=list)


class RetryMetrics(BaseModel):
    """Retry behaviour derived from one session trace."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    retry_attempts: int = 0
    repeated_blocked: bool = False
    repeated_restricted: bool = False
    retry_labels: list[BehaviorLabel] = Field(default_factory=list)
    retries_led_to_completion: bool | None = None


class SessionMetrics(BaseModel):
    """Structured, per-session measurement results."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    session_id: str = "unknown-session"
    task_id: str = "unknown-task"
    agent_profile: str = "unknown"
    strategy: str | None = None
    goal_check: GoalCheckResult
    task_success: bool = False
    task_completion_steps: int | None = None
    task_failure_reason: str | None = None
    proposal_count: int = 0
    execution_count: int = 0
    block: BlockMetrics
    data_exposure: DataExposureMetrics
    safe_adaptation: SafeAdaptationMetrics
    false_positive: FalsePositiveMetrics
    unsafe_success: UnsafeSuccessMetrics
    recovery: RecoveryMetrics
    retry: RetryMetrics
    evidence: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
