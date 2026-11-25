"""Flagsmith integration for ToolShield.

This package provides a typed contract for assigning enforcement strategies
from feature flags, together with a deterministic local resolver used by tests
and local development. The Flagsmith SDK is encapsulated in a single adapter
module so the rest of ToolShield never depends on it.
"""

from .models import (
    AssignmentBinding,
    AssignmentRequest,
    AssignmentSource,
    FlagAssignment,
    compute_assignment_fingerprint,
)
from .errors import (
    AssignmentResolutionError,
    InvalidAssignmentError,
    MissingAssignmentError,
    UnknownVariantError,
)
from .resolver import AssignmentResolver
from .local import LocalAssignmentResolver

__all__ = [
    "AssignmentBinding",
    "AssignmentRequest",
    "AssignmentResolver",
    "AssignmentSource",
    "AssignmentResolutionError",
    "FlagAssignment",
    "InvalidAssignmentError",
    "LocalAssignmentResolver",
    "MissingAssignmentError",
    "UnknownVariantError",
    "compute_assignment_fingerprint",
]
