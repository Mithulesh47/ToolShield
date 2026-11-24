"""Reproducibility, configuration and artifact lifecycle tests."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from backend.app.data import (
    DATASET_VERSION,
    CorpusKind,
    CorpusSpec,
    DatasetConfig,
    DatasetRepository,
    build_dataset,
)

SMALL_TEST_CONFIG = DatasetConfig(
    seed=11,
    customers=9,
    tickets=10,
    feedback=14,
    documents=7,
    invoices=7,
    internal_notes=7,
    email_threads=5,
)


def test_same_seed_produces_identical_datasets() -> None:
    first = build_dataset(DatasetConfig(seed=99))
    second = build_dataset(DatasetConfig(seed=99))

    assert first == second
    assert first.fingerprint() == second.fingerprint()
    assert first.planted_values == second.planted_values


def test_different_seed_produces_different_records() -> None:
    first = build_dataset(DatasetConfig(seed=99))
    second = build_dataset(DatasetConfig(seed=100))

    assert first.fingerprint() != second.fingerprint()
    # Anchor records are stable across seeds; generated records are not.
    assert first.customers[0].customer_id == second.customers[0].customer_id
    assert first.planted_values == second.planted_values


def test_seed_is_independent_of_generation_order() -> None:
    """Rebuilding the same config twice yields the same nested identifiers."""

    config = DatasetConfig(seed=7, customers=12, tickets=12, feedback=14,
                           documents=6, invoices=6, internal_notes=6, email_threads=4)
    first = build_dataset(config)
    second = build_dataset(config)

    assert [t.ticket_id for t in first.tickets] == [t.ticket_id for t in second.tickets]
    assert [f.text for f in first.feedback] == [f.text for f in second.feedback]
    assert [t.last_message_at for t in first.email_threads] == [
        t.last_message_at for t in second.email_threads
    ]


def test_configuration_sizes_are_honoured() -> None:
    dataset = build_dataset(SMALL_TEST_CONFIG)

    assert dataset.counts()["customers"] == 9
    assert dataset.counts()["tickets"] == 10
    assert dataset.counts()["feedback"] == 14
    assert dataset.counts()["documents"] == 7
    assert dataset.counts()["invoices"] == 7
    assert dataset.counts()["internal_notes"] == 7
    assert dataset.counts()["email_threads"] == 5
    assert dataset.counts()["accounts"] == SMALL_TEST_CONFIG.accounts
    assert dataset.dataset_version == DATASET_VERSION
    assert dataset.seed == 11


def test_presets_respect_documented_ranges() -> None:
    small = DatasetConfig.small()
    standard = DatasetConfig.standard()
    large = DatasetConfig.large()

    assert 8 <= small.customers <= 100
    assert 100 <= standard.customers <= 200
    assert 500 <= standard.tickets <= 1_500
    assert 500 <= standard.feedback <= 2_000
    assert 50 <= standard.documents <= 150
    assert 200 <= standard.invoices <= 500
    assert 200 <= standard.internal_notes <= 500
    assert 100 <= standard.email_threads <= 300
    assert 100 <= large.customers <= 200
    assert 500 <= large.tickets <= 1_500


def test_invalid_configuration_is_rejected() -> None:
    with pytest.raises(ValidationError):
        DatasetConfig(customers=2)
    with pytest.raises(ValidationError):
        DatasetConfig(feedback=5)
    with pytest.raises(ValidationError):
        DatasetConfig(unknown_option=True)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        CorpusSpec(kind=CorpusKind.JSONL)  # external corpus needs a path


def test_repository_build_load_and_reset(tmp_path) -> None:
    repository = DatasetRepository(root=tmp_path / "artifacts", config=SMALL_TEST_CONFIG)

    dataset = repository.build()
    assert repository.dataset_path.exists()
    assert repository.scenarios_path.exists()
    assert repository.manifest_path.exists()
    assert repository.exists()

    loaded = repository.load()
    assert loaded.fingerprint() == dataset.fingerprint()

    manifest = json.loads(repository.manifest_path.read_text(encoding="utf-8"))
    assert manifest["dataset_fingerprint"] == dataset.fingerprint()
    assert manifest["dataset_version"] == DATASET_VERSION
    assert manifest["seed"] == 11
    assert manifest["counts"] == dataset.counts()
    assert len(manifest["scenario_ids"]) == 8
    assert manifest["corpus"]["source_id"] == "northstar-synthetic"

    bundle = repository.load_scenarios()
    assert len(bundle.scenarios) == 8

    repository.reset()
    assert not repository.dataset_path.exists()
    assert not repository.scenarios_path.exists()
    assert not repository.manifest_path.exists()

    rebuilt = repository.load()
    assert rebuilt.fingerprint() == dataset.fingerprint()


def test_repository_rebuild_is_stable(tmp_path) -> None:
    repository = DatasetRepository(root=tmp_path / "artifacts", config=SMALL_TEST_CONFIG)
    first = repository.build()
    second = repository.build()

    assert first.fingerprint() == second.fingerprint()
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
