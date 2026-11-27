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
        # A provider-returned value is untrusted data and could contain a
        # credential or a fragment of a raw response: never log or persist it.
        super().__init__(
            f"unsupported variant (value withheld); supported: {sorted(supported)}"
        )
        self.supported = tuple(supported)


class InvalidAssignmentError(AssignmentResolutionError):
    """The assignment payload is malformed or inconsistent."""
