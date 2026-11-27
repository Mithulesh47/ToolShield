"""P1-18: one-command reset/reseed and additive migration compatibility."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session as SQLSession, select

from backend.app.platform.database import (
    SCHEMA_VERSION,
    create_platform_engine,
    init_database,
)
from backend.app.platform.models import Experiment, SessionRecord
from backend.app.platform.reseed import DEMO_EXPERIMENT_IDS, reset_and_seed


def test_reset_and_seed_requires_confirmation(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="confirmation"):
        reset_and_seed(
            db_path=tmp_path / "db.sqlite3",
            dataset_root=tmp_path / "data",
            confirm=False,
        )
    assert not (tmp_path / "db.sqlite3").exists()
    assert not (tmp_path / "data").exists()


def test_reset_and_seed_is_deterministic_and_ordered(tmp_path: Path) -> None:
    kwargs = {
        "db_path": tmp_path / "db.sqlite3",
        "dataset_root": tmp_path / "data",
        "seed": 20261124,
        "preset": "small",
        "confirm": True,
    }
    first = reset_and_seed(**kwargs)
    second = reset_and_seed(**kwargs)
    assert first == second
    assert first["status"] == "reset_and_seeded"
    assert first["schema_version"] == SCHEMA_VERSION
    assert first["network_or_llm_used"] is False
    assert len(first["predefined_task_spec_ids"]) == 5
    assert len(first["security_fixture_ids"]) == 2
    assert sorted(first["demo_experiment_ids"]) == sorted(DEMO_EXPERIMENT_IDS)
    assert (tmp_path / "data" / "dataset.json").exists()
    assert (tmp_path / "data" / "scenarios.json").exists()

    engine = create_platform_engine(kwargs["db_path"])
    try:
        with engine.begin() as connection:
            version = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
        assert int(version) == SCHEMA_VERSION
        with SQLSession(engine) as db:
            ids = {
                item.id
                for item in db.exec(
                    select(Experiment)
                ).all()
            }
        assert set(DEMO_EXPERIMENT_IDS) <= ids
    finally:
        engine.dispose()


def test_reset_removes_stale_demo_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "db.sqlite3"
    reset_and_seed(
        db_path=db_path, dataset_root=tmp_path / "data", confirm=True
    )
    engine = create_platform_engine(db_path)
    try:
        with SQLSession(engine) as db:
            db.add(
                SessionRecord(
                    experiment_id=DEMO_EXPERIMENT_IDS[0],
                    identity_id="stale",
                    variant="permission_only",
                    source="demo",
                )
            )
            db.commit()
        reset_and_seed(
            db_path=db_path, dataset_root=tmp_path / "data", confirm=True
        )
        with SQLSession(engine) as db:
            rows = db.exec(
                select(SessionRecord)
            ).all()
        assert rows == []
    finally:
        engine.dispose()


def test_cli_requires_explicit_confirm(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "backend.app.platform",
            "reset-and-seed",
            "--db-path",
            str(tmp_path / "cli.sqlite3"),
            "--dataset-root",
            str(tmp_path / "cli-data"),
        ],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[3],
    )
    assert result.returncode == 2
    assert "refusing to reset" in result.stderr


def test_cli_runs_with_confirm(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "backend.app.platform",
            "reset-and-seed",
            "--confirm",
            "RESET",
            "--db-path",
            str(tmp_path / "cli.sqlite3"),
            "--dataset-root",
            str(tmp_path / "cli-data"),
        ],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[3],
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "reset_and_seeded"


def test_v4_to_v5_migration_creates_shadow_store_and_preserves_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "migrate.sqlite3"
    engine = create_platform_engine(db_path)
    try:
        init_database(engine)
        with SQLSession(engine) as db:
            db.add(
                Experiment(
                    id="legacy-v4",
                    name="Legacy",
                    config_json="{}",
                    source="experiment",
                )
            )
            db.commit()
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA user_version = 4")
            connection.execute(
                text("DELETE FROM shadow_evaluations")
            )
            connection.execute(
                text("DROP TABLE shadow_evaluations")
            )
            connection.execute(
                text("DROP TABLE shadow_evaluation_decisions")
            )

        init_database(engine)  # migrates v4 -> v5 (and onward)
        with engine.begin() as connection:
            names = {
                str(row[0])
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).all()
            }
            version = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
        assert {"shadow_evaluations", "shadow_evaluation_decisions"} <= names
        assert int(version) == SCHEMA_VERSION
        with SQLSession(engine) as db:
            assert db.get(Experiment, "legacy-v4") is not None
    finally:
        engine.dispose()


def test_v5_to_v6_migration_adds_approval_and_redteam_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "migrate-v5.sqlite3"
    engine = create_platform_engine(db_path)
    try:
        init_database(engine)
        with SQLSession(engine) as db:
            db.add(
                Experiment(
                    id="legacy-v5", name="Legacy", config_json="{}", source="experiment"
                )
            )
            db.commit()
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA user_version = 5")
            connection.execute(text("DROP TABLE platform_tool_call_approvals"))
            connection.execute(text("DROP TABLE platform_redteam_runs"))
            connection.execute(text("DROP TABLE platform_redteam_results"))

        init_database(engine)
        with engine.begin() as connection:
            names = {
                str(row[0])
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).all()
            }
            version = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
        assert {
            "platform_tool_call_approvals",
            "platform_redteam_runs",
            "platform_redteam_results",
        } <= names
        assert int(version) == SCHEMA_VERSION
        with SQLSession(engine) as db:
            assert db.get(Experiment, "legacy-v5") is not None
    finally:
        engine.dispose()
