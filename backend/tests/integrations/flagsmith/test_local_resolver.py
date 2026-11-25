"""Tests for the deterministic local assignment resolver."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from backend.app.integrations.flagsmith.local import LocalAssignmentResolver
from backend.app.integrations.flagsmith.models import (
    AssignmentRequest,
    compute_environment_fingerprint,
)
from backend.app.schemas import EnforcementStrategy


def request(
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


def expected_variant(
    experiment_id: str, flag_name: str, environment_ref: str, variants: tuple[EnforcementStrategy, ...]
) -> EnforcementStrategy:
    """Recompute the resolver's selection independently."""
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
    index = int.from_bytes(digest[:8], "big") % len(variants)
    return variants[index]


class TestLocalResolver:
    def test_same_request_produces_same_variant(self) -> None:
        resolver = LocalAssignmentResolver()
        req = request()
        first = resolver.resolve(req)
        second = resolver.resolve(req)
        assert first.variant == second.variant
        assert first.fingerprint == second.fingerprint

    def test_source_is_local(self) -> None:
        resolver = LocalAssignmentResolver()
        assignment = resolver.resolve(request())
        assert assignment.source.name == "LOCAL"
        assert assignment.source.value == "local"

    def test_resolver_version_stable(self) -> None:
        resolver = LocalAssignmentResolver()
        assignment = resolver.resolve(request())
        assert assignment.resolver_version == "local:1"
        assert resolver.resolver_version == "local:1"

    def test_different_identities_processed_correctly(self) -> None:
        resolver = LocalAssignmentResolver()
        for experiment_id in ("exp-1", "exp-2", "exp-3"):
            req = request(experiment_id=experiment_id)
            assignment = resolver.resolve(req)
            expected = expected_variant(
                experiment_id, req.flag_name, req.environment_ref, req.supported_variants
            )
            assert assignment.variant == expected

    def test_single_variant_always_resolves_to_that_variant(self) -> None:
        resolver = LocalAssignmentResolver()
        for experiment_id in ("exp-1", "exp-2", "exp-3"):
            req = request(
                experiment_id=experiment_id,
                variants=(EnforcementStrategy.PERMISSION_ONLY,),
            )
            assignment = resolver.resolve(req)
            assert assignment.variant == EnforcementStrategy.PERMISSION_ONLY

    def test_injected_clock_is_used(self) -> None:
        clock_values = ["2026-01-01T00:00:00+00:00", "2026-02-02T00:00:00+00:00"]
        clock = iter(clock_values)
        resolver = LocalAssignmentResolver(clock=lambda: next(clock))
        assignment = resolver.resolve(request())
        assert assignment.resolved_at == "2026-01-01T00:00:00+00:00"

    def test_no_random_or_time_based_selection(self) -> None:
        resolver = LocalAssignmentResolver()
        req = request()
        # Vary the clock; selection must not change.
        clock = iter(
            [
                "2026-01-01T00:00:00+00:00",
                "2026-12-31T23:59:59+00:00",
            ]
        )
        resolver._clock = lambda: next(clock)  # type: ignore[method-assign]
        first = resolver.resolve(req)
        second = resolver.resolve(req)
        assert first.variant == second.variant
        assert first.fingerprint == second.fingerprint

    def test_environment_fingerprint_is_hashed(self) -> None:
        resolver = LocalAssignmentResolver()
        req = request(environment_ref="my-env")
        assignment = resolver.resolve(req)
        assert assignment.environment_fingerprint == compute_environment_fingerprint(
            "my-env"
        )
        assert "my-env" not in assignment.environment_fingerprint

    def test_unsupported_variant_in_request_rejected(self) -> None:
        resolver = LocalAssignmentResolver()
        with pytest.raises(ValueError):
            resolver.resolve(
                AssignmentRequest(
                    experiment_id="exp-1",
                    flag_name="flag",
                    environment_ref="env",
                    supported_variants=("not-a-strategy",),  # type: ignore[arg-type]
                )
            )

    def test_cross_process_determinism(self) -> None:
        """Identical requests resolve identically across separate processes."""

        code = (
            "import json, sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from backend.app.integrations.flagsmith.local import LocalAssignmentResolver\n"
            "from backend.app.integrations.flagsmith.models import AssignmentRequest\n"
            "from backend.app.schemas import EnforcementStrategy\n"
            "req = AssignmentRequest(\n"
            "   experiment_id='cross-process-exp',\n"
            "   flag_name='toolshield_enforcement_strategy',\n"
            "   environment_ref='production',\n"
            "   supported_variants=(EnforcementStrategy.TASK_CONTRACT,\n"
            "                    EnforcementStrategy.PERMISSION_ONLY,\n"
            "                    EnforcementStrategy.ADAPTIVE_GUARD),\n"
            " )\n"
            "resolver = LocalAssignmentResolver(clock=lambda: '2026-01-01T00:00:00+00:00')\n"
            "a = resolver.resolve(req)\n"
            "print(json.dumps({'variant': a.variant.value, 'fingerprint': a.fingerprint}))\n"
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                code,
                str(Path(__file__).resolve().parents[3]),
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        output = json.loads(result.stdout.strip())
        resolver = LocalAssignmentResolver(clock=lambda: "2026-01-01T00:00:00+00:00")
        local = resolver.resolve(request(experiment_id="cross-process-exp"))
        assert output["variant"] == local.variant.value
        assert output["fingerprint"] == local.fingerprint
