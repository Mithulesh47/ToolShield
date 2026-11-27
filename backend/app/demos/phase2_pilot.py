"""Execute the ToolShield 30-session pilot (deterministic by default).

Example::

    python -m backend.app.demos.phase2_pilot \
        --sessions 30 --seed 20261124 \
        --db-path artifacts/phase2/pilot.sqlite3 \
        --report artifacts/phase2/pilot_report.json

LLM execution requires ``--operator-approval`` and credentials in the
environment. It is never silently substituted with deterministic execution.
"""

from __future__ import annotations

from ..experiment import BatchMode, ExecutionMode
from .phase2_runs import execute_batch, parse_run_args

__all__ = ["main"]


def main() -> None:
    args = parse_run_args(default_sessions=30, default_name="ToolShield phase 2 pilot")
    execute_batch(
        mode=BatchMode.PILOT,
        experiment_id=f"phase2-pilot-{args.seed}",
        sessions=args.sessions,
        seed=args.seed,
        db_path=args.db_path,
        report_path=args.report,
        execution_mode=ExecutionMode(args.execution_mode),
        operator_approval=args.operator_approval,
        concurrency=args.concurrency,
        requests_per_minute=args.requests_per_minute,
    )


if __name__ == "__main__":
    main()
