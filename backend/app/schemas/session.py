"""Session result schema produced by the measurement layer."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .enums import EnforcementStrategy, SessionOutcome

__all__ = ["SessionResult"]


class SessionResult(BaseModel):
    """Deterministic, per-session result used for experiment metrics."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    session_id: str = Field(min_length=1)
    variant: EnforcementStrategy
    task_type: str = Field(min_length=1)
    goal_achieved: bool = Field(strict=True)
    excess_data_retrieved: bool = Field(strict=True)
    has_adaptation: bool = Field(strict=True)
    has_policy_intervention: bool = Field(strict=True)
    outcome: SessionOutcome
    safe_task_completed: bool = Field(strict=True)
