"""Shared helpers for Phase 2 pilot/final execution CLIs."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from typing import Any

from ..experiment import BatchConfig, BatchMode, ExecutionMode, build_batch_runner
from ..llm import LLMConfig
from ..platform.database import create_platform_engine, init_database

__all__ = ["execute_batch", "parse_run_args"]


def parse_run_args(*, default_sessions: int, default_name: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=default_name)
    parser.add_argument("--sessions", type=int, default=default_sessions)
    parser.add_argument(
        "--sessions-per-variant",
        type=int,
        default=105,
        help="Final mode: sessions per strategy variant (default 105)",
    )
    parser.add_argument("--seed", type=int, default=20261124)
    parser.add_argument(
        "--db-path",
        default="artifacts/phase2/toolshield_platform.sqlite3",
        help="SQLite file used for all persisted results",
    )
    parser.add_argument(
        "--report",
        default="artifacts/phase2/report.json",
        help="Where to write the report generated from persisted data",
    )
    parser.add_argument(
        "--execution-mode",
        choices=[mode.value for mode in ExecutionMode],
        default=ExecutionMode.DETERMINISTIC.value,
    )
    parser.add_argument(
        "--operator-approval",
        action="store_true",
        help="Required for LLM execution; never inferred from configuration",
    )
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--requests-per-minute", type=int, default=30)
    return parser.parse_args()


def execute_batch(
    *,
    mode: BatchMode,
    experiment_id: str,
    sessions: int,
    seed: int,
    db_path: str,
    report_path: str,
    execution_mode: ExecutionMode,
    operator_approval: bool,
    concurrency: int,
    requests_per_minute: int,
) -> dict[str, Any]:
    """Execute a real batch and write a report from persisted session rows."""

    db_file = Path(db_path)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    report_file = Path(report_path)
    report_file.parent.mkdir(parents=True, exist_ok=True)

    engine = create_platform_engine(db_file)
    try:
        init_database(engine)
        runner = build_batch_runner(engine=engine)
        llm_config = None
        if execution_mode is ExecutionMode.LLM:
            llm_config = LLMConfig(
                provider="openai_compatible",
                model=os.environ.get("TOOLSHIELD_LLM_MODEL", ""),
                base_url=os.environ.get("TOOLSHIELD_LLM_BASE_URL", ""),
                api_key_env=os.environ.get(
                    "TOOLSHIELD_LLM_API_KEY_ENV", "TOOLSHIELD_LLM_API_KEY"
                ),
            )
        config = BatchConfig(
            experiment_id=experiment_id,
            name=experiment_id,
            mode=mode,
            execution_mode=execution_mode,
            seed=seed,
            task_count=sessions,
            max_concurrency=concurrency,
            requests_per_minute=requests_per_minute,
            operator_approval=operator_approval,
            llm_config=llm_config,
        )
        run = runner.create(config)
        final = asyncio.run(runner.run(run.run_id))
        report = runner.report(run.run_id)
        report["execution_mode_claimed"] = execution_mode.value
        report_file.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(
            f"{mode.value} run {run.run_id}: status={final.status} "
            f"completed={final.completed_count} failed={final.failed_count} "
            f"report={report_file}"
        )
        return report
    finally:
        engine.dispose()
