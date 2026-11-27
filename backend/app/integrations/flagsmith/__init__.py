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
    compute_environment_fingerprint,
)
from .errors import (
    AssignmentConfigurationError,
    AssignmentResolutionError,
    InvalidAssignmentError,
    MissingAssignmentError,
    UnknownVariantError,
)
from .resolver import AssignmentResolver
from .local import LocalAssignmentResolver
from .adapter import FlagsmithAssignmentResolver
from .config import (
    AssignmentResolverKind,
    FlagsmithProviderConfig,
    build_assignment_resolver,
)
from .spec import FlagSpecification, FlagVariant, default_flag_spec
from .validation import ValidationReport, validate_assignments

__all__ = [
    "FlagSpecification",
    "FlagVariant",
    "ValidationReport",
    "default_flag_spec",
    "AssignmentBinding",
    "AssignmentConfigurationError",
    "AssignmentRequest",
    "AssignmentResolver",
    "AssignmentResolverKind",
    "AssignmentSource",
    "AssignmentResolutionError",
    "FlagAssignment",
    "FlagsmithAssignmentResolver",
    "FlagsmithProviderConfig",
    "InvalidAssignmentError",
    "LocalAssignmentResolver",
    "MissingAssignmentError",
    "UnknownVariantError",
    "build_assignment_resolver",
    "compute_assignment_fingerprint",
    "compute_environment_fingerprint",
    "validate_assignments",
]
