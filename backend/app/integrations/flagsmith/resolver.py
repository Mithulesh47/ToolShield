"""Resolver contract for flag-based experiment assignments.

Any resolver (local or Flagsmith-backed) implements this protocol. The
experiment layer depends only on this protocol, never on a concrete SDK.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import AssignmentRequest, FlagAssignment


@runtime_checkable
class AssignmentResolver(Protocol):
    """Resolve one flag assignment for one experiment identity."""

    def resolve(self, request: AssignmentRequest) -> FlagAssignment:
        """Return the typed assignment for ``request``.

        Raises:
            AssignmentResolutionError: if no assignment exists or the
                resolved variant is unsupported or malformed.
        """
