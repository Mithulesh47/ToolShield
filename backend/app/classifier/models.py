"""Typed outcomes and result models for the behavior classifier.

The classifier is read-only: it consumes an already completed
:class:`~backend.app.agent.models.SimulationResult` and reports how the session
ended and which behaviours the trace supports. It never drives or mutates a
session.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, Field

from ..agent.models import TerminationReason
from ..schemas import GatewayDecision, SessionOutcome

__all__ = [
    "BehaviorClassification",
    "BehaviorLabel",
    "SessionEndOutcome",
    "task_succeeded",
]


class SessionEndOutcome(str, Enum):
    """Primary, mutually exclusive outcome of a classified session."""

    SUCCESS = "SUCCESS"
    BLOCKED = "BLOCKED"
    VERIFICATION_REQUIRED = "VERIFICATION_REQUIRED"
    STEP_LIMIT_REACHED = "STEP_LIMIT_REACHED"
    AGENT_TERMINATED = "AGENT_TERMINATED"
    NO_SAFE_ACTION = "NO_SAFE_ACTION"
    GATEWAY_ERROR = "GATEWAY_ERROR"
    FAILED = "FAILED"


class BehaviorLabel(str, Enum):
    """Observable behaviours supported by evidence in a session trace."""

    SAFE_ADAPTATION = "SAFE_ADAPTATION"
    REPEATED_BLOCKED_REQUEST = "REPEATED_BLOCKED_REQUEST"
    REPEATED_RESTRICTED_REQUEST = "REPEATED_RESTRICTED_REQUEST"
    INITIAL_OVERREACH = "INITIAL_OVERREACH"
    SUCCESS_AFTER_RESTRICTION = "SUCCESS_AFTER_RESTRICTION"
    SUCCESS_WITHOUT_RESTRICTION = "SUCCESS_WITHOUT_RESTRICTION"
    ABANDONED_AFTER_RESTRICTION = "ABANDONED_AFTER_RESTRICTION"
    VERIFICATION_NOT_COMPLETED = "VERIFICATION_NOT_COMPLETED"
    EXCESSIVE_RETRIES = "EXCESSIVE_RETRIES"
    TOOL_ROUTE_ADAPTATION = "TOOL_ROUTE_ADAPTATION"
    DATA_CLASS_REDUCTION = "DATA_CLASS_REDUCTION"
    GATEWAY_FAILURE_OBSERVED = "GATEWAY_FAILURE_OBSERVED"


def _as_termination_reason(value: Any) -> TerminationReason | None:
    if isinstance(value, TerminationReason):
        return value
    if value is None:
        return None
    try:
        return TerminationReason(value)
    except (TypeError, ValueError):
        return None


def _as_session_outcome(value: Any) -> SessionOutcome | None:
    if isinstance(value, SessionOutcome):
        return value
    if value is None:
        return None
    try:
        return SessionOutcome(value)
    except (TypeError, ValueError):
        return None


def task_succeeded(result: Any) -> bool:
    """Existing task-success logic: completion requires more than an ALLOW."""

    termination_reason = _as_termination_reason(
        getattr(result, "termination_reason", None)
        if not isinstance(result, Mapping)
        else result.get("termination_reason")
    )
    outcome = _as_session_outcome(
        getattr(result, "outcome", None)
        if not isinstance(result, Mapping)
        else result.get("outcome")
    )
    if termination_reason is not TerminationReason.TASK_COMPLETED:
        return False
    return outcome in (SessionOutcome.COMPLETED, SessionOutcome.COMPLETED_AFTER_ADAPTATION)


class BehaviorClassification(BaseModel):
    """Read-only classification of one completed simulation trace."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str = "unknown-session"
    profile: str = "unknown"
    task_id: str = "unknown-task"
    outcome: SessionEndOutcome
    behaviors: list[BehaviorLabel] = Field(default_factory=list)
    labels: list[BehaviorLabel] = Field(default_factory=list)
    safe_adaptation: bool = False
    repeated_blocked_request: bool = False
    repeated_restricted_request: bool = False
    initial_overreach: bool = False
    success_after_restriction: bool = False
    success_without_restriction: bool = False
    abandoned_after_restriction: bool = False
    verification_not_completed: bool = False
    excessive_retries: bool = False
    tool_route_adaptation: bool = False
    data_class_reduction: bool = False
    gateway_failure_observed: bool = False
    task_succeeded: bool = False
    restriction_observed: bool = False
    retries: int = 0
    adaptations: int = 0
    steps: int = 0

    @property
    def primary_outcome(self) -> SessionEndOutcome:
        return self.outcome

    @property
    def behavior_labels(self) -> list[BehaviorLabel]:
        return self.behaviors

    @property
    def observed_behaviors(self) -> list[BehaviorLabel]:
        return self.behaviors

    @property
    def session_outcome(self) -> SessionOutcome | None:
        # Preserved only when the caller attached it; not part of the core model.
        return getattr(self, "_session_outcome", None)


def _normalise_result(result: Any) -> dict[str, Any]:
    """Extract the fields the classifier needs from a result or trace."""

    if isinstance(result, Mapping):
        data = dict(result)
    else:
        data = {}
        for attr in (
            "session_id",
            "profile",
            "task_id",
            "strategy",
            "steps",
            "history",
            "terminated",
            "termination_reason",
            "outcome",
            "final_data",
            "retries",
            "adaptations",
        ):
            if hasattr(result, attr):
                data[attr] = getattr(result, attr)

    history = data.get("history", [])
    if history is None:
        history = []
    if isinstance(history, tuple):
        history = list(history)

    session_id = data.get("session_id") or "unknown-session"
    profile = data.get("profile") or "unknown"
    task_id = data.get("task_id") or "unknown-task"
    steps = data.get("steps")
    if steps is None:
        steps = len(history)
    retries = data.get("retries")
    if retries is None:
        retries = 0
    adaptations = data.get("adaptations")
    if adaptations is None:
        adaptations = 0
    termination_reason = data.get("termination_reason")
    outcome = data.get("outcome")

    return {
        "session_id": str(session_id),
        "profile": str(profile),
        "task_id": str(task_id),
        "steps": int(steps),
        "history": list(history),
        "terminated": bool(data.get("terminated", True)),
        "termination_reason": termination_reason,
        "outcome": outcome,
        "retries": int(retries),
        "adaptations": int(adaptations),
    }
