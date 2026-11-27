"""Execute a final Phase 2 batch with ~105 sessions per variant.

The default execution mode is deterministic, so no external model credentials
are required. LLM execution requires explicit ``--operator-approval`` and a
configured provider; the infrastructure supports the batch size but will never
launch a large external run implicitly.

Example::

    python -m backend.app.demos.phase2_final \
        --sessions-per-variant 105 --seed 20261124 \
        --db-path artifacts/phase2/final.sqlite3 \
        --report artifacts/phase2/final_report.json
"""

from __future__ import annotations

from ..experiment import BatchMode, ExecutionMode
from .phase2_runs import execute_batch, parse_run_args

__all__ = ["main"]


def main() -> None:
    args = parse_run_args(default_sessions=315, default_name="ToolShield phase 2 final")
    sessions = args.sessions_per_variant * 3
    execute_batch(
        mode=BatchMode.FINAL,
        experiment_id=f"phase2-final-{args.seed}",
        sessions=sessions,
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
