"""Typed contract for flag-based experiment assignments.

This module defines the assignment request/result models shared by every
resolver implementation (local and Flagsmith-backed). It imports nothing from
the Flagsmith SDK, so the core experiment layer stays provider-independent.
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...schemas import EnforcementStrategy, SourceTag
from .errors import InvalidAssignmentError

#: Accepted fingerprint prefix and hex length for environment references and
#: assignment fingerprints.
_FINGERPRINT_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)

__all__ = [
    "AssignmentBinding",
    "AssignmentRequest",
    "AssignmentSource",
    "FlagAssignment",
    "compute_assignment_fingerprint",
    "compute_environment_fingerprint",
]


class AssignmentSource(str, Enum):
    """Origin of an assignment decision."""

    LOCAL = "local"
    FLAGSMITH = "flagsmith"


class AssignmentRequest(BaseModel):
    """A request to resolve one assignment for one experiment identity.

    ``identity_attribute`` names the identity attribute that a future provider
    adapter (e.g. Flagsmith) will use to identify the experiment.  The local
    resolver is a deterministic development/test resolver, not a Flagsmith
    identity evaluator: it always uses ``experiment_id`` as the selection
    identity, regardless of ``identity_attribute``.  The returned
    ``identity_key`` in a :class:`FlagAssignment` represents the value actually
    used by the resolver that produced it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    experiment_id: str
    flag_name: str
    environment_ref: str
    identity_attribute: str = "experiment_id"
    #: Record source sent as the ``source`` trait on the Flagsmith identity.
    #: It is separate from ``FlagAssignment.source`` (local/flagsmith resolver
    #: provenance) and from the shared ``SourceTag`` contract only by name.
    source: SourceTag = SourceTag.EXPERIMENT
    supported_variants: tuple[EnforcementStrategy, ...]

    @field_validator(
        "experiment_id", "flag_name", "environment_ref", "identity_attribute"
    )
    @classmethod
    def _non_empty_string(cls, value: str) -> str:
        if not value.strip():
            raise ValueError(f"{value!r} must not be blank")
        return value

    @model_validator(mode="after")
    def _variants_unique_and_non_empty(self) -> "AssignmentRequest":
        variants = self.supported_variants
        if not variants:
            raise ValueError("supported_variants must not be empty")
        if len(set(variants)) != len(variants):
            raise ValueError("supported_variants must not contain duplicates")
        if self.identity_attribute == "source":
            raise ValueError("identity_attribute must not be 'source'")
        return self


class AssignmentBinding(BaseModel):
    """Immutable flag assignment binding for a Flagsmith-assigned experiment.

    The binding references an experiment flag by safe opaque values only. It
    never carries environment credentials or SDK secrets; those belong to the
    Flagsmith provider adapter, which is not part of this milestone.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    flag_name: str = Field(min_length=1)
    environment_ref: str = Field(min_length=1)
    identity_attribute: str = Field(default="experiment_id", min_length=1)


class FlagAssignment(BaseModel):
    """The resolved assignment for one experiment identity.

    ``fingerprint`` is a deterministic digest over the canonical assignment
    fields (flag, variant, source, environment fingerprint, identity key). It
    excludes ``resolved_at`` and ``resolver_version`` so identical assignment
    data always yields the same fingerprint.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    flag_name: str
    variant: EnforcementStrategy
    source: AssignmentSource
    environment_fingerprint: str
    identity_key: str
    resolved_at: str
    fingerprint: str
    resolver_version: str

    @field_validator("environment_fingerprint")
    @classmethod
    def _environment_fingerprint_format(cls, value: str) -> str:
        if not _FINGERPRINT_RE.fullmatch(value):
            raise ValueError("environment_fingerprint must be a sha256 digest")
        return value

    @field_validator("resolved_at")
    @classmethod
    def _resolved_at_format(cls, value: str) -> str:
        if not _TIMESTAMP_RE.fullmatch(value):
            raise ValueError("resolved_at must be an ISO-8601 timestamp")
        return value

    @model_validator(mode="after")
    def _fingerprint_matches_canonical_fields(self) -> "FlagAssignment":
        expected = compute_assignment_fingerprint(
            self.flag_name,
            self.variant,
            self.source,
            self.environment_fingerprint,
            self.identity_key,
        )
        if self.fingerprint != expected:
            raise InvalidAssignmentError(
                "fingerprint does not match canonical assignment fields"
            )
        return self


def compute_assignment_fingerprint(
    flag_name: str,
    variant: EnforcementStrategy,
    source: AssignmentSource,
    environment_fingerprint: str,
    identity_key: str,
) -> str:
    """Return the canonical fingerprint for one assignment.

    Included fields: flag_name, variant, source, environment_fingerprint,
    identity_key. Excluded fields: resolved_at (time-dependent) and
    resolver_version (implementation detail), so identical assignment data
    always yields the same fingerprint.
    """

    payload = {
        "flag_name": flag_name,
        "variant": variant.value,
        "source": source.value,
        "environment_fingerprint": environment_fingerprint,
        "identity_key": identity_key,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_environment_fingerprint(environment_ref: str) -> str:
    """Return the deterministic fingerprint for one environment reference.

    The environment reference is treated as opaque text: it is not inspected
    for content, but it must be a non-empty, non-whitespace string so that the
    fingerprint is always derived from meaningful input.
    """

    if not isinstance(environment_ref, str):
        raise ValueError("environment_ref must be a string")
    if not environment_ref.strip():
        raise ValueError("environment_ref must not be empty or whitespace-only")
    return "sha256:" + hashlib.sha256(environment_ref.encode("utf-8")).hexdigest()
