"""Reproducibility demonstration for Flagsmith assignment snapshots."""

from __future__ import annotations

import tempfile
from pathlib import Path

from backend.app.demos.assignment_reproducibility import run_demo


def test_assignment_reproducibility_demo() -> None:
    with tempfile.TemporaryDirectory() as directory:
        evidence = run_demo(Path(directory))

    assert evidence["initial_flag_value"] == "permission_only"
    assert evidence["live_flag_after_mutation"] == "adaptive_guard"

    experiment1 = evidence["experiment1"]
    assert experiment1["assignment"]["variant"] == "permission_only"
    assert experiment1["effective_strategies"] == ["permission_only"]
    assert experiment1["resolver_calls_during_stability_check"] == 0
    assert experiment1["export_assignment"]["variant"] == "permission_only"
    assert experiment1["reconciliation_findings"] == []
    assert experiment1["after"]["assignment"] == experiment1["assignment"]
    assert experiment1["after"]["effective_strategies"] == ["permission_only"]

    experiment2 = evidence["experiment2"]
    assert experiment2["assignment"]["variant"] == "adaptive_guard"
    assert experiment2["effective_strategies"] == ["adaptive_guard"]
    assert experiment2["assignment"]["source"] == "flagsmith"

    assert evidence["stable"] is True
    assert evidence["experiment2_uses_new_flag"] is True


def test_assignment_reproducibility_demo_is_repeatable() -> None:
    results = []
    for _ in range(2):
        with tempfile.TemporaryDirectory() as directory:
            evidence = run_demo(Path(directory))
            results.append(evidence)
    assert results[0]["experiment1"]["assignment"]["fingerprint"] == results[1]["experiment1"]["assignment"]["fingerprint"]
    assert results[0]["experiment2"]["assignment"]["fingerprint"] == results[1]["experiment2"]["assignment"]["fingerprint"]
    assert results[0]["stable"] is True
    assert results[1]["stable"] is True