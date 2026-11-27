"""Dedicated, isolated store for read-only shadow policy evaluations.

A shadow evaluation applies the same proposed tool call to all three existing
enforcement strategies without dispatching a tool, creating a session, emitting
an event, or contacting Flagsmith. Results live in their own tables and are
never treated as experiment outcomes.
"""

from ..platform.errors import (
    ShadowEvaluationInputError,
    ShadowEvaluationNotFoundError,
    ShadowEvaluationServiceError,
)
from .models import (
    ShadowDecisionStatus,
    ShadowEvaluation,
    ShadowEvaluationStatus,
    ShadowPolicyDecision,
)
from .service import (
    POLICY_STRATEGIES,
    ReadOnlyToolRegistry,
    ShadowEvaluationService,
    ShadowExecutionBlockedError,
)

__all__ = [
    "POLICY_STRATEGIES",
    "ReadOnlyToolRegistry",
    "ShadowDecisionStatus",
    "ShadowEvaluation",
    "ShadowEvaluationInputError",
    "ShadowEvaluationNotFoundError",
    "ShadowEvaluationService",
    "ShadowEvaluationServiceError",
    "ShadowEvaluationStatus",
    "ShadowExecutionBlockedError",
    "ShadowPolicyDecision",
]
