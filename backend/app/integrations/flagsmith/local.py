"""Deterministic local assignment resolver.

Intended for unit tests, local development, and integration tests. It never
contacts Flagsmith: the variant is derived deterministically from the request
identity, so identical requests always produce the same assignment.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Callable

from .models import (
    AssignmentRequest,
    AssignmentSource,
    FlagAssignment,
    compute_assignment_fingerprint,
    compute_environment_fingerprint,
)
from .resolver import AssignmentResolver


class LocalAssignmentResolver:
    """Resolve assignments deterministically without contacting Flagsmith."""

    resolver_version = "local:1"

    def __init__(self, clock: Callable[[], str] | None = None) -> None:
        self._clock = clock or _default_clock

    def resolve(self, request: AssignmentRequest) -> FlagAssignment:
        """Resolve one assignment deterministically from ``request``.

        The same request always yields the same variant because the selection
        is a stable hash of the experiment identity, flag name and environment
        reference. No network call and no randomness are involved.
        """

        variant = self._select_variant(request)
        environment_fingerprint = compute_environment_fingerprint(
            request.environment_ref
        )
        fingerprint = compute_assignment_fingerprint(
            request.flag_name,
            variant,
            AssignmentSource.LOCAL,
            environment_fingerprint,
            request.experiment_id,
        )
        return FlagAssignment(
            flag_name=request.flag_name,
            variant=variant,
            source=AssignmentSource.LOCAL,
            environment_fingerprint=environment_fingerprint,
            identity_key=request.experiment_id,
            resolved_at=self._clock(),
            fingerprint=fingerprint,
            resolver_version=self.resolver_version,
        )

    def _select_variant(self, request: AssignmentRequest) -> EnforcementStrategy:
        variants = list(request.supported_variants)
        index = self._stable_index(
            request.experiment_id, request.flag_name, request.environment_ref
        )
        return variants[index % len(variants)]

    @staticmethod
    def _stable_index(
        experiment_id: str, flag_name: str, environment_ref: str
    ) -> int:
        canonical = json.dumps(
            {
                "experiment_id": experiment_id,
                "flag_name": flag_name,
                "environment_ref": environment_ref,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).digest()
        return int.from_bytes(digest[:8], "big")


def _default_clock() -> str:
    return datetime.now(timezone.utc).isoformat()
