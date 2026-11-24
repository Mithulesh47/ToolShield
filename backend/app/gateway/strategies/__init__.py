"""Gateway enforcement strategies.

Only the control strategy exists today; Task Contract and Adaptive Guard will
implement the same :class:`~backend.app.gateway.strategies.base.Strategy`
contract in later milestones.
"""

from .base import Strategy
from .permission_only import PermissionOnlyStrategy

__all__ = ["PermissionOnlyStrategy", "Strategy"]
