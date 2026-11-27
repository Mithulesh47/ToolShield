"""300-identity assignment validation for local and real flag resolvers.

Validation is deliberately explicit about what it does and does not prove:

* it checks that every identity resolves to a supported strategy and that
  repeated evaluations return the same variant;
* it measures the *actual* distribution and reports deviations from the
  configured distribution;
* it never assumes equal-sized groups, because the task does not require them;
* it does not claim external verification when a local or fake resolver is used.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Iterable

from pydantic import BaseModel, ConfigDict, Field

from ...schemas import EnforcementStrategy
from .models import AssignmentRequest, FlagAssignment
from .resolver import AssignmentResolver
from .spec import FlagSpecification

__all__ = [
    "DEFAULT_IDENTITY_COUNT",
    "IdentityAssignmentRecord",
    "ValidationReport",
    "build_identities",
    "validate_assignments",
]

DEFAULT_IDENTITY_COUNT = 300
DEFAULT_PREFIX = "toolshield-validation"


class IdentityAssignmentRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    identity: str
    variant: EnforcementStrategy
    fingerprint: str
    source: str
    stable: bool


class ValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: str
    flag_name: str
    environment_ref: str
    identity_count: int
    valid_count: int
    stable_count: int
    invalid_identities: tuple[str, ...]
    unstable_identities: tuple[str, ...]
    distribution: dict[str, int]
    distribution_ratio: dict[str, float]
    expected_ratio: dict[str, float]
    deviations: tuple[str, ...]
    resolver_versions: tuple[str, ...]
    records: tuple[IdentityAssignmentRecord, ...] = Field(default_factory=tuple)
    validated_at: str

    @property
    def passed(self) -> bool:
        return (
            self.valid_count == self.identity_count
            and self.stable_count == self.identity_count
            and not self.invalid_identities
            and not self.unstable_identities
        )


def build_identities(
    count: int = DEFAULT_IDENTITY_COUNT,
    *,
    prefix: str = DEFAULT_PREFIX,
    start: int = 0,
) -> list[str]:
    """Return ``count`` unique, deterministic experiment identities."""

    if count < 1:
        raise ValueError("identity count must be positive")
    identities = [f"{prefix}-{index:05d}" for index in range(start, start + count)]
    if len(set(identities)) != count:
        raise ValueError("generated identities are not unique")
    return identities


def _request(identity: str, spec: FlagSpecification) -> AssignmentRequest:
    return AssignmentRequest(
        experiment_id=identity,
        flag_name=spec.flag_name,
        environment_ref=spec.environment_ref,
        supported_variants=tuple(item.value for item in spec.variants),
    )


def validate_assignments(
    resolver: AssignmentResolver,
    spec: FlagSpecification,
    *,
    identities: Iterable[str] | None = None,
    count: int = DEFAULT_IDENTITY_COUNT,
    mode: str = "local",
    repetitions: int = 2,
    deviation_tolerance: float = 0.05,
    include_records: bool = True,
) -> ValidationReport:
    """Resolve every identity repeatedly and record validity/stability.

    ``repetitions`` must be at least two so stability is actually measured.
    """

    if repetitions < 2:
        raise ValueError("at least two evaluations are required to test stability")
    if not 0 <= deviation_tolerance <= 1:
        raise ValueError("deviation_tolerance must be between 0 and 1")

    selected = list(identities) if identities is not None else build_identities(count)
    if not selected or len(set(selected)) != len(selected):
        raise ValueError("identities must be non-empty and unique")

    records: list[IdentityAssignmentRecord] = []
    invalid: list[str] = []
    unstable: list[str] = []
    versions: set[str] = set()
    counts: Counter[str] = Counter()
    supported = {item.value for item in spec.variants}

    for identity in selected:
        request = _request(identity, spec)
        assignments: list[FlagAssignment] = []
        for _ in range(repetitions):
            try:
                candidate = resolver.resolve(request)
            except Exception:
                invalid.append(identity)
                break
            if candidate.variant not in supported:
                invalid.append(identity)
                break
            assignments.append(candidate)
        else:
            first = assignments[0]
            versions.add(first.resolver_version)
            counts[first.variant.value] += 1
            stable = all(
                item.variant is first.variant
                and item.fingerprint == first.fingerprint
                and item.environment_fingerprint == first.environment_fingerprint
                for item in assignments[1:]
            )
            if not stable:
                unstable.append(identity)
            if include_records:
                records.append(
                    IdentityAssignmentRecord(
                        identity=identity,
                        variant=first.variant,
                        fingerprint=first.fingerprint,
                        source=first.source.value,
                        stable=stable,
                    )
                )

    total = len(selected)
    distribution = {strategy.value: counts.get(strategy.value, 0) for strategy in EnforcementStrategy}
    ratio = {key: value / total for key, value in distribution.items()}
    expected = {
        item.value.value: item.percentage / 100.0 for item in spec.variants
    }
    deviations: list[str] = []
    for strategy in EnforcementStrategy:
        key = strategy.value
        if key not in expected:
            continue
        delta = ratio[key] - expected[key]
        if abs(delta) > deviation_tolerance:
            deviations.append(
                f"{key}: observed {ratio[key]:.3f}, configured {expected[key]:.3f} "
                f"(delta {delta:+.3f})"
            )

    return ValidationReport(
        mode=mode,
        flag_name=spec.flag_name,
        environment_ref=spec.environment_ref,
        identity_count=total,
        valid_count=total - len(set(invalid)),
        stable_count=total - len(set(invalid)) - len(set(unstable)),
        invalid_identities=tuple(sorted(set(invalid))),
        unstable_identities=tuple(sorted(set(unstable))),
        distribution=distribution,
        distribution_ratio=ratio,
        expected_ratio=expected,
        deviations=tuple(deviations),
        resolver_versions=tuple(sorted(versions)),
        records=tuple(records) if include_records else (),
        validated_at=datetime.now(timezone.utc).isoformat(),
    )
