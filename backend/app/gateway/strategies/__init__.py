"""Gateway enforcement strategies.

Only the control strategy exists today; Task Contract and Adaptive Guard will
implement the same :class:`~backend.app.gateway.strategies.base.Strategy`
contract in later milestones.
"""

from .base import BaselineCheck, BaselineFailure, Strategy, check_baseline
from .adaptive_guard import (
    AdaptiveGuardStrategy,
    AdaptiveRiskConfig,
    RiskAssessment,
    RiskSignal,
    RiskSignalResult,
)
from .permission_only import PermissionOnlyStrategy
from .task_contract import TaskContractStrategy

__all__ = [
    "AdaptiveGuardStrategy",
    "AdaptiveRiskConfig",
    "BaselineCheck",
    "BaselineFailure",
    "PermissionOnlyStrategy",
    "RiskAssessment",
    "RiskSignal",
    "RiskSignalResult",
    "Strategy",
    "TaskContractStrategy",
    "check_baseline",
]
