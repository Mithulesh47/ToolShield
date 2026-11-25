"""Reproducible demonstration of Flagsmith assignment snapshot stability.

This module proves that, once an experiment's assignment has been resolved and
persisted, changing the live Flagsmith flag does not alter that experiment's
assignment, effective strategy, or reproducibility. A second experiment created
after the flag change receives the new live assignment.

The demonstration uses a deterministic in-memory mock Flagsmith provider. It
does not contact the network, require credentials, or mutate any real data.
"""

from __future__ import annotations

import json
import sqlite3
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.app.agent import AgentSimulator, catalog_from_descriptions
from backend.app.data import DatasetConfig, build_dataset
from backend.app.experiment import ExperimentConfig, ExperimentRunner
from backend.app.schemas import EnforcementStrategy
from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context
from backend.app.integrations.flagsmith import (
    AssignmentBinding,
    AssignmentRequest,
    AssignmentSource,
    FlagAssignment,
    compute_assignment_fingerprint,
    compute_environment_fingerprint,
)
from backend.app.integrations.flagsmith import AssignmentResolver
from backend.app.persistence import ExperimentRepository
from backend.app.schemas import ExperimentMode
from backend.app.services import ExperimentService
from backend.app.tools import build_registry


FLAG_NAME = "toolshield_enforcement_strategy"
ENVIRONMENT_REF = "production"
STRATEGIES = (EnforcementStrategy.PERMISSION_ONLY, EnforcementStrategy.ADAPTIVE_GUARD)


class MutableFlagsmithResolver(AssignmentResolver):
    """Deterministic mock Flagsmith provider with a mutable live flag.

    The live variant can be changed between experiments to simulate a flag
    change in the provider. Each ``resolve`` call is counted so tests can
    assert that retrieval/export/reconciliation never trigger resolution.
    """

    resolver_version = "flagsmith:1"

    def __init__(self, live_variant: EnforcementStrategy, clock_value: str) -> None:
        self.live_variant = live_variant
        self._clock_value = clock_value
        self.resolve_calls = 0

    def resolve(self, request: AssignmentRequest) -> FlagAssignment:
        self.resolve_calls += 1
        environment_fingerprint = compute_environment_fingerprint(
            request.environment_ref
        )
        return FlagAssignment(
            flag_name=request.flag_name,
            variant=self.live_variant,
            source=AssignmentSource.FLAGSMITH,
            environment_fingerprint=environment_fingerprint,
            identity_key=request.experiment_id,
            resolved_at=self._clock_value,
            fingerprint=compute_assignment_fingerprint(
                request.flag_name,
                self.live_variant,
                AssignmentSource.FLAGSMITH,
                environment_fingerprint,
                request.experiment_id,
            ),
            resolver_version=self.resolver_version,
        )


def _make_service(tmp_dir: Path, live_variant: EnforcementStrategy):
    dataset = build_dataset(DatasetConfig(seed=20261124))
    registry = build_registry(dataset)
    pipeline = GatewayExecutionPipeline(registry)
    catalog = catalog_from_descriptions(registry.describe())
    runner = ExperimentRunner(
        pipeline=pipeline,
        registry=registry,
        catalog=catalog,
        simulator=AgentSimulator(pipeline, tool_catalog=catalog, max_steps=8),
        dataset=dataset,
        security_context=synthetic_security_context(dataset),
    )
    repository = ExperimentRepository(tmp_dir / "demo.sqlite3")
    resolver = MutableFlagsmithResolver(
        live_variant=live_variant, clock_value="2026-01-01T00:00:00+00:00"
    )
    service = ExperimentService(runner, repository, resolver)
    return service, resolver


def _flagsmith_config(experiment_id: str) -> ExperimentConfig:
    return ExperimentConfig(
        experiment_id=experiment_id,
        scenario_ids=["SCN-01"],
        agent_profile_names=["compliant"],
        strategies=list(STRATEGIES),
        repetitions=1,
        mode=ExperimentMode.FLAGSMITH_ASSIGNED,
        assignment_binding=AssignmentBinding(
            flag_name=FLAG_NAME,
            environment_ref=ENVIRONMENT_REF,
            identity_attribute="experiment_id",
        ),
    )


def _snapshot_assignment(detail) -> dict[str, Any]:
    assignment = detail.assignment
    assert assignment is not None
    return {
        "flag_name": assignment.flag_name,
        "variant": assignment.variant.value,
        "source": assignment.source.value,
        "environment_fingerprint": assignment.environment_fingerprint,
        "identity_key": assignment.identity_key,
        "fingerprint": assignment.fingerprint,
        "resolver_version": assignment.resolver_version,
        "resolved_at": assignment.resolved_at,
    }


def run_demo(workdir: Path | None = None) -> dict[str, Any]:
    """Run the reproducibility demonstration and return its evidence."""
    created_workdir = workdir is None
    if workdir is None:
        workdir = Path(tempfile.mkdtemp(prefix="toolshield-demo-"))
    workdir.mkdir(parents=True, exist_ok=True)

    # Phase A — initial flag configuration: permission_only
    service, resolver = _make_service(workdir, EnforcementStrategy.PERMISSION_ONLY)
    config1 = _flagsmith_config("demo-experiment-1")
    service.create_experiment(config1)
    run_result1 = service.run_experiment(config1.experiment_id)
    detail1 = service.get_experiment_detail(config1.experiment_id)
    snapshot1 = _snapshot_assignment(detail1)
    reconstructed1 = detail1.to_result()
    assert reconstructed1 is not None
    effective1 = [s.value for s in reconstructed1.config.strategies]

    print("=" * 72)
    print("ToolShield — Flagsmith Assignment Reproducibility Demonstration")
    print("=" * 72)
    print()
    print("Phase A — Initial live flag configuration")
    print(f"  Live flag state: {FLAG_NAME} = permission_only")
    print(f"  Experiment 1 created: {config1.experiment_id}")
    print("  Resolved assignment:")
    for key, value in snapshot1.items():
        print(f"    {key}: {value}")
    print()
    print("Phase B — Execute Experiment 1")
    print(f"  Effective execution strategy: {effective1}")
    print(f"  Persisted assignment snapshot available: {detail1.assignment is not None}")
    print(f"  Conditions executed: {len(detail1.conditions)}")
    print()

    # Phase C — change the live flag
    resolver.live_variant = EnforcementStrategy.ADAPTIVE_GUARD
    print("Phase C — Live flag mutation")
    print(f"  Live flag state: {FLAG_NAME} = adaptive_guard")
    print("  (Persisted assignment for Experiment 1 is NOT modified.)")
    print()

    # Phase D — verify Experiment 1 stability
    calls_before = resolver.resolve_calls
    detail1_after = service.get_experiment_detail(config1.experiment_id)
    snapshot1_after = _snapshot_assignment(detail1_after)
    reconstructed1_after = detail1_after.to_result()
    assert reconstructed1_after is not None
    effective1_after = [s.value for s in reconstructed1_after.config.strategies]
    export1 = service.export_experiment(config1.experiment_id)
    report1 = service.reconcile_experiment(config1.experiment_id)
    calls_after = resolver.resolve_calls

    print("Phase D — Experiment 1 stability verification")
    print(f"  Assignment unchanged: {snapshot1 == snapshot1_after}")
    print(f"  Variant remains: {snapshot1_after['variant']}")
    print(f"  Fingerprint unchanged: {snapshot1['fingerprint'] == snapshot1_after['fingerprint']}")
    print(f"  Effective strategy remains: {effective1_after}")
    print(f"  Resolver calls during retrieval/export/reconciliation: {calls_after - calls_before}")
    print(f"  Exported assignment variant: {export1.assignment.variant.value if export1.assignment else None}")
    print(f"  Reconciliation findings: {[f.code for f in report1.findings]}")
    print()

    # Phase E — new experiment under changed flag
    config2 = _flagsmith_config("demo-experiment-2")
    service.create_experiment(config2)
    run_result2 = service.run_experiment(config2.experiment_id)
    detail2 = service.get_experiment_detail(config2.experiment_id)
    snapshot2 = _snapshot_assignment(detail2)
    reconstructed2 = detail2.to_result()
    assert reconstructed2 is not None
    effective2 = [s.value for s in reconstructed2.config.strategies]

    print("Phase E — Experiment 2 created after flag mutation")
    print(f"  Live flag state at creation: adaptive_guard")
    print("  Resolved assignment:")
    for key, value in snapshot2.items():
        print(f"    {key}: {value}")
    print(f"  Effective execution strategy: {effective2}")
    print()

    print("Final comparison")
    print(f"  Experiment 1 assignment: {snapshot1['variant']} (fingerprint {snapshot1['fingerprint'][:18]}...)")
    print(f"  Experiment 2 assignment: {snapshot2['variant']} (fingerprint {snapshot2['fingerprint'][:18]}...)")
    print(f"  Live flag state: adaptive_guard")
    print()
    print("Conclusion:")
    print("  Live flag state, persisted experiment assignments, and effective")
    print("  execution strategies are distinct. Existing experiments preserve")
    print("  their original assignment snapshot; new experiments see the current")
    print("  flag state.")
    print("=" * 72)

    evidence = {
        "initial_flag_value": "permission_only",
        "live_flag_after_mutation": "adaptive_guard",
        "experiment1": {
            "id": config1.experiment_id,
            "assignment": snapshot1,
            "effective_strategies": effective1,
            "resolver_calls_during_stability_check": calls_after - calls_before,
            "export_assignment": (
                export1.assignment.model_dump(mode="json") if export1.assignment else None
            ),
            "reconciliation_findings": [f.code for f in report1.findings],
            "after": {
                "assignment": snapshot1_after,
                "effective_strategies": effective1_after,
            },
        },
        "experiment2": {
            "id": config2.experiment_id,
            "assignment": snapshot2,
            "effective_strategies": effective2,
        },
        "stable": (
            snapshot1 == snapshot1_after
            and snapshot1["fingerprint"] == snapshot1_after["fingerprint"]
            and effective1 == effective1_after
            and export1.assignment is not None
            and export1.assignment.variant.value == "permission_only"
            and report1.findings == ()
            and (calls_after - calls_before) == 0
        ),
        "experiment2_uses_new_flag": snapshot2["variant"] == "adaptive_guard",
    }
    if created_workdir:
        shutil.rmtree(workdir, ignore_errors=True)
    return evidence


def main() -> None:
    evidence = run_demo()
    if not (evidence["stable"] and evidence["experiment2_uses_new_flag"]):
        raise SystemExit("Demonstration assertions failed.")


if __name__ == "__main__":
    main()
