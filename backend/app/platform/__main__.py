"""Platform CLI.

    python -m backend.app.platform reset-and-seed --confirm RESET
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .reseed import reset_and_seed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.app.platform")
    sub = parser.add_subparsers(dest="command", required=True)
    command = sub.add_parser(
        "reset-and-seed", help="reset demo data and recreate deterministic seed data"
    )
    command.add_argument(
        "--confirm",
        default="",
        help="type RESET to authorise deletion of demo artifacts and the demo database",
    )
    command.add_argument("--db-path", default=None)
    command.add_argument("--dataset-root", default=None)
    command.add_argument("--seed", type=int, default=None)
    command.add_argument(
        "--preset", choices=("small", "standard", "large"), default="small"
    )
    args = parser.parse_args(argv)

    if args.confirm != "RESET":
        print("refusing to reset: pass --confirm RESET explicitly", file=sys.stderr)
        return 2

    from ..experiment.models import DEFAULT_DATASET_SEED

    report = reset_and_seed(
        db_path=Path(args.db_path) if args.db_path else None,
        dataset_root=Path(args.dataset_root) if args.dataset_root else None,
        seed=args.seed if args.seed is not None else DEFAULT_DATASET_SEED,
        preset=args.preset,
        confirm=True,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
