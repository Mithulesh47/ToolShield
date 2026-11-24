"""Deterministic classifier for completed ToolShield simulation traces."""

from .classifier import (
    BehaviorClassifier,
    classify,
    detect_safe_adaptation,
)
from .models import (
    BehaviorClassification,
    BehaviorLabel,
    SessionEndOutcome,
    task_succeeded,
)

__all__ = [
    "BehaviorClassification",
    "BehaviorClassifier",
    "BehaviorLabel",
    "SessionEndOutcome",
    "classify",
    "detect_safe_adaptation",
    "task_succeeded",
]
