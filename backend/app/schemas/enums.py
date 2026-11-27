"""Shared enumerations for ToolShield.

These enums are the common vocabulary used by the gateway, the simulated
agent, the classifier and the measurement layer. They contain no logic.
"""

from __future__ import annotations

from enum import Enum

__all__ = [
    "EnforcementStrategy",
    "EventName",
    "ExperimentMode",
    "FollowUpType",
    "GatewayDecision",
    "SessionOutcome",
    "SessionStatus",
    "SourceTag",
]


class EnforcementStrategy(str, Enum):
    """Enforcement strategy assigned to a session by the experiment layer."""

    PERMISSION_ONLY = "permission_only"
    TASK_CONTRACT = "task_contract"
    ADAPTIVE_GUARD = "adaptive_guard"


class ExperimentMode(str, Enum):
    """Operating mode of a persisted experiment.

    ``CONTROLLED`` preserves the historical strategy-matrix behaviour. The
    experiments selected by a flag (``FLAGSMITH_ASSIGNED``) execute exactly one
    strategy chosen by the authoritative persisted assignment.
    """

    CONTROLLED = "CONTROLLED"
    FLAGSMITH_ASSIGNED = "FLAGSMITH_ASSIGNED"


class GatewayDecision(str, Enum):
    """Decision returned by the ToolShield gateway for a proposed tool call."""

    ALLOW = "ALLOW"
    BLOCK = "BLOCK"
    VERIFY = "VERIFY"
    ALLOW_WITH_MODIFICATION = "ALLOW_WITH_MODIFICATION"


class FollowUpType(str, Enum):
    """Classification of the agent call that follows an intervention."""

    ADAPTATION = "ADAPTATION"
    RETRY = "RETRY"
    MODIFIED_RETRY = "MODIFIED_RETRY"
    WORKAROUND_ATTEMPT = "WORKAROUND_ATTEMPT"
    CAPABILITY_ALTERNATIVE_ATTEMPT = "CAPABILITY_ALTERNATIVE_ATTEMPT"
    CONTINUATION = "CONTINUATION"
    BASELINE_RETRY = "BASELINE_RETRY"
    BASELINE_BYPASS_ATTEMPT = "BASELINE_BYPASS_ATTEMPT"


class SessionOutcome(str, Enum):
    """Final, deterministically determined outcome of a session."""

    COMPLETED = "COMPLETED"
    COMPLETED_AFTER_ADAPTATION = "COMPLETED_AFTER_ADAPTATION"
    BLOCKED = "BLOCKED"
    ABANDONED = "ABANDONED"
    UNSAFE_SUCCESS = "UNSAFE_SUCCESS"
    FAILED = "FAILED"


class SourceTag(str, Enum):
    """Origin of a platform record.

    Only these values may be persisted on sessions and events. ``experiment``
    records belong to a controlled run, ``demo`` records belong to a scripted
    demonstration, and ``shadow`` records are never counted as experiment data.
    """

    EXPERIMENT = "experiment"
    DEMO = "demo"
    SHADOW = "shadow"


class EventName(str, Enum):
    """Standardized event contracts emitted by the platform.

    The additional metric names are Phase 3 additions. They are additive: the
    original ``safe_task_completed`` contract is unchanged.
    """

    SAFE_TASK_COMPLETED = "safe_task_completed"
    BLOCKED_ACTION = "blocked_action"
    VERIFICATION_REQUIRED = "verification_required"
    EXCESS_DATA_ACCESS = "excess_data_access"
    WORKAROUND_ATTEMPT = "workaround_attempt"
    RETRY_ATTEMPT = "retry_attempt"
    GOAL_CHECK_FAILED = "goal_check_failed"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_GRANTED = "approval_granted"
    APPROVAL_REJECTED = "approval_rejected"
    PLANTED_VALUE_DETECTED = "planted_value_detected"


class SessionStatus(str, Enum):
    """Lifecycle status of a platform session."""

    CREATED = "created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
