"""Shared enumerations for ToolShield.

These enums are the common vocabulary used by the gateway, the simulated
agent, the classifier and the measurement layer. They contain no logic.
"""

from __future__ import annotations

from enum import Enum

__all__ = [
    "EnforcementStrategy",
    "ExperimentMode",
    "FollowUpType",
    "GatewayDecision",
    "SessionOutcome",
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
