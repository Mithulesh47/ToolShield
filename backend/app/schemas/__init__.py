"""Shared ToolShield schemas.

Every layer (gateway, agent, classifier, experiment, API) imports its typed
contracts from here so the interfaces stay in one place.
"""

from .enums import (
    EnforcementStrategy,
    EventName,
    ExperimentMode,
    FollowUpType,
    GatewayDecision,
    SessionOutcome,
    SessionStatus,
    SourceTag,
)
from .gateway import GatewayResponse
from .session import SessionResult
from .task import TaskContract
from .task_specs import (
    PREDEFINED_TASK_SPECS,
    PREDEFINED_TASK_SPEC_VERSION,
    TASK_TYPE_VALUES,
    TaskTypeValue,
    PredefinedTaskSpec,
    contract_for_task_type,
    predefined_spec_for,
)
from .tool import DataItem, ToolProposal, ToolResult

__all__ = [
    # Enums
    "EnforcementStrategy",
    "EventName",
    "ExperimentMode",
    "FollowUpType",
    "GatewayDecision",
    "SessionOutcome",
    "SessionStatus",
    "SourceTag",
    # Tool proposals and results
    "ToolProposal",
    "DataItem",
    "ToolResult",
    # Task contract
    "TaskContract",
    "PREDEFINED_TASK_SPECS",
    "PREDEFINED_TASK_SPEC_VERSION",
    "TASK_TYPE_VALUES",
    "TaskTypeValue",
    "PredefinedTaskSpec",
    "contract_for_task_type",
    "predefined_spec_for",
    # Gateway response
    "GatewayResponse",
    # Session result
    "SessionResult",
]
