"""Wire and persistence models for asynchronous Phase 2 batch executions."""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..agent.prompt import AGENT_PROMPT_VERSION
from ..llm.models import LLMConfig
from ..schemas import EnforcementStrategy, SourceTag
from .balancer import BalancerConfig
from .models import AGENT_PROFILE_NAMES
from .tasks import TaskType

DEFAULT_VARIANTS: tuple[str, ...] = (
    "permission_only",
    "task_contract",
    "adaptive_guard",
)

__all__ = [
    "BatchConfig",
    "BatchMode",
    "BatchRunRead",
    "BatchSessionRead",
    "ExecutionMode",
    "SegmentMetrics",
    "SessionResultPayload",
]


class BatchMode(str, Enum):
    PILOT = "pilot"
    FINAL = "final"


class ExecutionMode(str, Enum):
    DETERMINISTIC = "deterministic"
    LLM = "llm"


class BatchConfig(BaseModel):
    """Complete, reproducible configuration for one batch execution."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    experiment_id: str = Field(min_length=1)
    name: str = Field(default="", max_length=256)
    description: str = Field(default="", max_length=4096)
    mode: BatchMode = BatchMode.PILOT
    execution_mode: ExecutionMode = ExecutionMode.DETERMINISTIC
    seed: int = 20261124
    task_count: int = Field(default=30, ge=1)
    max_concurrency: int = Field(default=2, ge=1, le=64)
    requests_per_minute: int = Field(default=30, ge=1, le=10_000)
    timeout_seconds: float = Field(default=60.0, gt=0)
    max_steps: int = Field(default=8, ge=1)
    variants: tuple[str, ...] = DEFAULT_VARIANTS
    agent_profiles: tuple[str, ...] = AGENT_PROFILE_NAMES
    strategies: tuple[EnforcementStrategy, ...] = tuple(EnforcementStrategy)
    task_types: tuple[TaskType, ...] = tuple(TaskType)
    repetitions: int = Field(default=32, ge=1)
    source: SourceTag = SourceTag.EXPERIMENT
    prompt_version: str = AGENT_PROMPT_VERSION
    llm_config: LLMConfig | None = None
    operator_approval: bool = False

    @model_validator(mode="after")
    def _validate_execution(self) -> "BatchConfig":
        if self.mode is BatchMode.PILOT and self.task_count > 200:
            raise ValueError("a pilot may not exceed 200 sessions")
        if self.mode is BatchMode.FINAL and self.task_count < 1:
            raise ValueError("a final run requires at least one session")
        if not self.variants or len(set(self.variants)) != len(self.variants):
            raise ValueError("variants must be unique and non-empty")
        if not self.agent_profiles or set(self.agent_profiles) - set(AGENT_PROFILE_NAMES):
            raise ValueError("agent_profiles must contain known profiles")
        if not self.strategies or not self.task_types:
            raise ValueError("strategies and task_types must be non-empty")
        if self.execution_mode is ExecutionMode.LLM:
            if not self.operator_approval:
                raise ValueError(
                    "LLM execution requires explicit operator_approval; "
                    "deterministic mode must be used without approval"
                )
            if self.llm_config is None:
                raise ValueError("LLM execution requires an llm_config")
        elif self.llm_config is not None:
            raise ValueError("llm_config is only valid for LLM execution")
        return self

    def balancer_config(self) -> BalancerConfig:
        return BalancerConfig(
            seed=self.seed,
            variants=self.variants,
            agent_profiles=self.agent_profiles,
            strategies=self.strategies,
            task_types=self.task_types,
            task_count=self.task_count,
            repetitions=self.repetitions,
            source=self.source,
        )

    def fingerprint(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )
        return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SessionResultPayload(BaseModel):
    """Persisted, serializable result of one batch session."""

    model_config = ConfigDict(extra="forbid")

    assignment_id: str
    session_id: str
    task_id: str
    task_type: str
    agent_profile: str
    strategy: str
    variant: str
    repetition: int
    status: str
    termination_reason: str | None = None
    outcome: str | None = None
    task_success: bool = False
    goal_checks_passed: bool = False
    goal_failure_reason: str | None = None
    goal_spec_fingerprint: str | None = None
    check_results: dict[str, bool] = Field(default_factory=dict)
    behavior_labels: list[str] = Field(default_factory=list)
    proposal_count: int = 0
    block_count: int = 0
    verification_count: int = 0
    modified_allowance_count: int = 0
    retry_count: int = 0
    sensitive_exposure: bool = False
    excess_data_access: bool = False
    workaround_attempt: bool = False
    denial_count: int = 0
    d_policy: int = 0
    d_cap_policy: int = 0
    d_baseline: int = 0
    safe_task_completed_event: bool = False
    prompt_version: str | None = None
    prompt_fingerprint: str | None = None
    llm_trace: dict[str, Any] | None = None
    error: str | None = None


class SegmentMetrics(BaseModel):
    """Rates for one (strategy, task_type, agent_profile, variant) segment."""

    model_config = ConfigDict(extra="forbid")

    strategy: str
    task_type: str = ""
    agent_profile: str = ""
    variant: str = ""
    session_count: int = 0
    completed_count: int = 0
    failed_count: int = 0
    task_completion_rate: float | None = None
    denial_rate: float | None = None
    excess_data_rate: float | None = None
    workaround_rate: float | None = None
    retry_rate: float | None = None
    intervention_count: int = 0
    eligible_decision_count: int = 0
    intervention_rate: float | None = None
    goal_check_failure_rate: float | None = None
    total_denials: int = 0
    total_retries: int = 0


class BatchRunRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    experiment_id: str
    run_type: str
    execution_mode: str
    status: str
    seed: int
    config_fingerprint: str
    assignment_fingerprint: str
    total_count: int
    completed_count: int
    failed_count: int
    pending_count: int
    created_at: str
    started_at: str | None = None
    completed_at: str | None = None
    error: str | None = None


class BatchSessionRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_id: str
    task_id: str
    task_type: str
    agent_profile: str
    strategy: str
    variant: str
    status: str
    result: SessionResultPayload | None = None
    error: str | None = None
