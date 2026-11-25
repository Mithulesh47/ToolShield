"""Errors raised by the Flag assignment resolver contract.

Error messages are safe, concise and deterministic. They never contain raw
provider payloads, secrets, or arbitrary strings supplied by callers.
"""

from __future__ import annotations


class AssignmentResolutionError(Exception):
    """Base class for assignment resolution failures."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class AssignmentConfigurationError(AssignmentResolutionError):
    """Provider configuration is missing or invalid."""


class MissingAssignmentError(AssignmentResolutionError):
    """The resolver returned no assignment for the requested flag/identity."""


class UnknownVariantError(AssignmentResolutionError):
    """The resolver returned a variant that is not supported."""

    def __init__(self, variant: str, supported: tuple[str, ...]) -> None:
        super().__init__(
            f"unsupported variant {variant!r}; supported: {sorted(supported)}"
        )
        self.variant = variant
        self.supported = tuple(supported)


class InvalidAssignmentError(AssignmentResolutionError):
    """The assignment payload is malformed or inconsistent."""
