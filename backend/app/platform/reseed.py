"""One-command, deterministic demo reset and reseed.

Run::

    python -m backend.app.platform reset-and-seed --confirm RESET

The command resets generated dataset artifacts, drops and recreates the
platform SQLite schema (applying all migrations), then rebuilds and validates
the seed catalogue: security fixtures, five predefined TaskSpec contracts and
the two demo experiment containers. It is explicit and deterministic: without
``--confirm RESET`` nothing is deleted, and no network or LLM provider is used.

The separate ``python -m backend.app.data build|reset`` commands are preserved.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlmodel import Session as SQLSession

from ..data.config import DatasetConfig
from ..data.repository import DatasetRepository
from ..demos.block_adapt import BLOCK_ADAPT_EXPERIMENT_ID
from ..experiment.models import DEFAULT_DATASET_SEED
from ..fixtures.security import (
    SECURITY_FIXTURE_IDS,
    build_security_fixtures,
    load_security_fixtures,
)
from ..schemas.task_specs import PREDEFINED_TASK_SPECS
from .database import (
    SCHEMA_VERSION,
    create_platform_engine,
    init_database,
    reset_database,
    session_scope,
)
from .models import SourceTag
from .services import PlatformExperimentService

__all__ = ["reset_and_seed", "DEMO_EXPERIMENT_IDS"]

DEMO_EXPERIMENT_IDS: tuple[str, ...] = (
    BLOCK_ADAPT_EXPERIMENT_ID,
    "demo-redteam-arena",
)


def reset_and_seed(
    *,
    db_path: str | Path | None = None,
    dataset_root: str | Path | None = None,
    seed: int = DEFAULT_DATASET_SEED,
    preset: str = "small",
    confirm: bool = False,
) -> dict[str, Any]:
    """Reset the demo environment and recreate all deterministic seed data."""

    if not confirm:
        raise ValueError("reset-and-seed requires explicit confirmation (confirm=True)")

    presets = {
        "small": DatasetConfig.small,
        "standard": DatasetConfig.standard,
        "large": DatasetConfig.large,
    }
    if preset not in presets:
        raise ValueError(f"unknown preset: {preset!r}")

    config = presets[preset](seed=seed)
    repository = DatasetRepository(root=dataset_root, config=config)

    # 1. Dataset artifacts first: fixtures validate against the rebuilt data.
    repository.reset()
    dataset = repository.build()
    bundle = repository.load_scenarios()

    # 2. Database reset followed by all migrations on the clean schema.
    engine = create_platform_engine(db_path)
    try:
        reset_database(engine)
        init_database(engine)

        # 3. Validate fixtures against the rebuilt dataset.
        documents = load_security_fixtures()
        fixtures = build_security_fixtures(dataset)
        if len(documents) != len(SECURITY_FIXTURE_IDS) or len(fixtures) != len(
            SECURITY_FIXTURE_IDS
        ):
            raise RuntimeError("security fixture catalogue is incomplete")
        if {item.fixture_id for item in documents} != set(SECURITY_FIXTURE_IDS):
            raise RuntimeError("security fixture identifiers do not match")
        if len(PREDEFINED_TASK_SPECS) != 5:
            raise RuntimeError("five predefined task specs are required")

        # 4. Seed deterministic demo containers (no demo tool executions).
        with session_scope(engine) as db:
            for experiment_id in DEMO_EXPERIMENT_IDS:
                _ensure_demo_experiment(db, experiment_id)

        report: dict[str, Any] = {
            "status": "reset_and_seeded",
            "confirmed": True,
            "schema_version": SCHEMA_VERSION,
            "dataset_root": str(repository.root),
            "dataset_version": dataset.dataset_version,
            "dataset_fingerprint": dataset.fingerprint(),
            "seed": seed,
            "preset": preset,
            "scenario_count": len(bundle.scenarios),
            "planted_value_count": len(dataset.planted_values),
            "security_fixture_ids": list(SECURITY_FIXTURE_IDS),
            "predefined_task_spec_ids": [item.spec_id for item in PREDEFINED_TASK_SPECS],
            "demo_experiment_ids": list(DEMO_EXPERIMENT_IDS),
            "network_or_llm_used": False,
        }
        return report
    finally:
        engine.dispose()


def _ensure_demo_experiment(db: SQLSession, experiment_id: str) -> None:
    service = PlatformExperimentService()
    try:
        service.get(db, experiment_id)
    except Exception:
        db.rollback()
        service.create(
            db,
            experiment_id=experiment_id,
            name=f"Demo container: {experiment_id}",
            description="Seeded for deterministic demonstrations; not experiment data.",
            config={"demo": True},
            source=SourceTag.DEMO,
        )
