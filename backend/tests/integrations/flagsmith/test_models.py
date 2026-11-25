"""Tests for the assignment contract models."""

from __future__ import annotations

import pytest

from backend.app.integrations.flagsmith.errors import (
    AssignmentResolutionError,
    InvalidAssignmentError,
    UnknownVariantError,
)
from backend.app.integrations.flagsmith.models import (
    AssignmentRequest,
    AssignmentSource,
    FlagAssignment,
    compute_assignment_fingerprint,
    compute_environment_fingerprint,
)
from backend.app.schemas import EnforcementStrategy


def valid_request(
    experiment_id: str = "exp-1",
    flag_name: str = "toolshield_enforcement_strategy",
    environment_ref: str = "production",
    variants: tuple[EnforcementStrategy, ...] | None = None,
) -> AssignmentRequest:
    if variants is None:
        variants = (
            EnforcementStrategy.TASK_CONTRACT,
            EnforcementStrategy.PERMISSION_ONLY,
            EnforcementStrategy.ADAPTIVE_GUARD,
        )
    return AssignmentRequest(
        experiment_id=experiment_id,
        flag_name=flag_name,
        environment_ref=environment_ref,
        supported_variants=variants,
    )


def valid_assignment(
    variant: EnforcementStrategy = EnforcementStrategy.TASK_CONTRACT,
    source: AssignmentSource = AssignmentSource.LOCAL,
    environment_ref: str = "production",
    identity_key: str = "exp-1",
    resolver_version: str = "local:1",
) -> FlagAssignment:
    return FlagAssignment(
        flag_name="toolshield_enforcement_strategy",
        variant=variant,
        source=source,
        environment_fingerprint=compute_environment_fingerprint(environment_ref),
        identity_key=identity_key,
        resolved_at="2026-01-02T03:04:05+00:00",
        fingerprint=compute_assignment_fingerprint(
            "toolshield_enforcement_strategy",
            variant,
            source,
            compute_environment_fingerprint(environment_ref),
            identity_key,
        ),
        resolver_version=resolver_version,
    )


class TestAssignmentRequest:
    def test_valid_request(self) -> None:
        request = valid_request()
        assert request.experiment_id == "exp-1"
        assert request.flag_name == "toolshield_enforcement_strategy"
        assert request.environment_ref == "production"
        assert request.identity_attribute == "experiment_id"
        assert request.supported_variants == (
            EnforcementStrategy.TASK_CONTRACT,
            EnforcementStrategy.PERMISSION_ONLY,
            EnforcementStrategy.ADAPTIVE_GUARD,
        )

    @pytest.mark.parametrize(
        "field,value",
        [
            ("experiment_id", ""),
            ("experiment_id", "   "),
            ("flag_name", ""),
            ("environment_ref", ""),
            ("identity_attribute", ""),
        ],
    )
    def test_blank_strings_rejected(self, field: str, value: str) -> None:
        kwargs = {
            "experiment_id": "exp-1",
            "flag_name": "flag",
            "environment_ref": "env",
            "identity_attribute": "experiment_id",
            "supported_variants": (EnforcementStrategy.TASK_CONTRACT,),
        }
        kwargs[field] = value
        with pytest.raises(ValueError):
            AssignmentRequest(**kwargs)

    def test_empty_variants_rejected(self) -> None:
        with pytest.raises(ValueError):
            AssignmentRequest(
                experiment_id="exp-1",
                flag_name="flag",
                environment_ref="env",
                supported_variants=(),
            )

    def test_duplicate_variants_rejected(self) -> None:
        with pytest.raises(ValueError):
            AssignmentRequest(
                experiment_id="exp-1",
                flag_name="flag",
                environment_ref="env",
                supported_variants=(
                    EnforcementStrategy.TASK_CONTRACT,
                    EnforcementStrategy.TASK_CONTRACT,
                ),
            )

    def test_unsupported_variant_string_rejected(self) -> None:
        with pytest.raises(ValueError):
            AssignmentRequest(
                experiment_id="exp-1",
                flag_name="flag",
                environment_ref="env",
                supported_variants=("not-a-strategy",),  # type: ignore[arg-type]
            )

    def test_strings_are_stripped(self) -> None:
        request = AssignmentRequest(
            experiment_id="  exp-1  ",
            flag_name="  flag  ",
            environment_ref="  env  ",
            supported_variants=(EnforcementStrategy.TASK_CONTRACT,),
        )
        assert request.experiment_id == "exp-1"
        assert request.flag_name == "flag"
        assert request.environment_ref == "env"


class TestFlagAssignment:
    def test_valid_assignment(self) -> None:
        assignment = valid_assignment()
        assert assignment.flag_name == "toolshield_enforcement_strategy"
        assert assignment.variant == EnforcementStrategy.TASK_CONTRACT
        assert assignment.source == AssignmentSource.LOCAL
        assert assignment.identity_key == "exp-1"
        assert assignment.resolver_version == "local:1"

    def test_fingerprint_is_deterministic(self) -> None:
        a = valid_assignment()
        b = valid_assignment()
        assert a.fingerprint == b.fingerprint
        assert a.fingerprint == compute_assignment_fingerprint(
            a.flag_name, a.variant, a.source, a.environment_fingerprint, a.identity_key
        )

    def test_invalid_strategy_rejected(self) -> None:
        with pytest.raises(ValueError):
            FlagAssignment(
                flag_name="flag",
                variant="not-a-strategy",  # type: ignore[arg-type]
                source=AssignmentSource.LOCAL,
                environment_fingerprint=compute_environment_fingerprint("env"),
                identity_key="exp-1",
                resolved_at="2026-01-02T03:04:05+00:00",
                fingerprint="sha256:" + "0" * 64,
                resolver_version="local:1",
            )

    def test_invalid_source_rejected(self) -> None:
        with pytest.raises(ValueError):
            FlagAssignment(
                flag_name="flag",
                variant=EnforcementStrategy.TASK_CONTRACT,
                source="not-a-source",  # type: ignore[arg-type]
                environment_fingerprint=compute_environment_fingerprint("env"),
                identity_key="exp-1",
                resolved_at="2026-01-02T03:04:05+00:00",
                fingerprint="sha256:" + "0" * 64,
                resolver_version="local:1",
            )

    def test_invalid_timestamp_rejected(self) -> None:
        with pytest.raises(ValueError):
            FlagAssignment(
                flag_name="flag",
                variant=EnforcementStrategy.TASK_CONTRACT,
                source=AssignmentSource.LOCAL,
                environment_fingerprint=compute_environment_fingerprint("env"),
                identity_key="exp-1",
                resolved_at="not-a-timestamp",
                fingerprint="sha256:" + "0" * 64,
                resolver_version="local:1",
            )

    def test_invalid_environment_fingerprint_rejected(self) -> None:
        with pytest.raises(ValueError):
            FlagAssignment(
                flag_name="flag",
                variant=EnforcementStrategy.TASK_CONTRACT,
                source=AssignmentSource.LOCAL,
                environment_fingerprint="not-a-fingerprint",
                identity_key="exp-1",
                resolved_at="2026-01-02T03:04:05+00:00",
                fingerprint="sha256:" + "0" * 64,
                resolver_version="local:1",
            )

    def test_fingerprint_mismatch_rejected(self) -> None:
        with pytest.raises(InvalidAssignmentError):
            FlagAssignment(
                flag_name="flag",
                variant=EnforcementStrategy.TASK_CONTRACT,
                source=AssignmentSource.LOCAL,
                environment_fingerprint=compute_environment_fingerprint("env"),
                identity_key="exp-1",
                resolved_at="2026-01-02T03:04:05+00:00",
                fingerprint="sha256:" + "0" * 64,
                resolver_version="local:1",
            )


class TestFingerprintHelper:
    def test_compute_assignment_fingerprint_is_deterministic(self) -> None:
        fp1 = compute_assignment_fingerprint(
            "flag", EnforcementStrategy.TASK_CONTRACT, AssignmentSource.LOCAL,
            compute_environment_fingerprint("env"), "exp-1",
        )
        fp2 = compute_assignment_fingerprint(
            "flag", EnforcementStrategy.TASK_CONTRACT, AssignmentSource.LOCAL,
            compute_environment_fingerprint("env"), "exp-1",
        )
        assert fp1 == fp2
        assert fp1.startswith("sha256:")

    def test_fingerprint_changes_with_variant(self) -> None:
        base = compute_assignment_fingerprint(
            "flag", EnforcementStrategy.TASK_CONTRACT, AssignmentSource.LOCAL,
            compute_environment_fingerprint("env"), "exp-1",
        )
        changed = compute_assignment_fingerprint(
            "flag", EnforcementStrategy.PERMISSION_ONLY, AssignmentSource.LOCAL,
            compute_environment_fingerprint("env"), "exp-1",
        )
        assert base != changed

    def test_compute_environment_fingerprint_is_deterministic(self) -> None:
        fp1 = compute_environment_fingerprint("production")
        fp2 = compute_environment_fingerprint("production")
        assert fp1 == fp2
        assert fp1.startswith("sha256:")

    def test_compute_environment_fingerprint_rejects_empty_string(self) -> None:
        with pytest.raises(ValueError):
            compute_environment_fingerprint("")

    def test_compute_environment_fingerprint_rejects_whitespace_only(self) -> None:
        with pytest.raises(ValueError):
            compute_environment_fingerprint("   ")
        with pytest.raises(ValueError):
            compute_environment_fingerprint("\t\n")

    def test_compute_environment_fingerprint_rejects_non_string(self) -> None:
        with pytest.raises(ValueError):
            compute_environment_fingerprint(123)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            compute_environment_fingerprint(None)  # type: ignore[arg-type]
