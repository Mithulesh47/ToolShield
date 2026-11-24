"""CLI for building, inspecting and resetting the Northstar dataset.

Examples::

    python -m backend.app.data build --preset small
    python -m backend.app.data show
    python -m backend.app.data reset
    python -m backend.app.data build --preset standard --seed 42
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import CorpusKind, CorpusSpec, DatasetConfig
from .repository import DatasetRepository


def _config(args: argparse.Namespace) -> DatasetConfig:
    preset = {
        "small": DatasetConfig.small,
        "standard": DatasetConfig.standard,
        "large": DatasetConfig.large,
    }[args.preset]
    base = preset(seed=args.seed)
    if args.corpus_path:
        spec = CorpusSpec(
            kind=CorpusKind(args.corpus_kind),
            path=args.corpus_path,
            text_field=args.text_field,
            source_id=args.source_id or Path(args.corpus_path).stem,
            license=args.license or "UNSPECIFIED - verify before use",
            attribution=args.attribution or "UNSPECIFIED - add attribution",
        )
        base = base.model_copy(update={"corpus": spec})
    return base


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.app.data")
    parser.add_argument("command", choices=("build", "show", "reset"))
    parser.add_argument("--root", default=None, help="artifact directory")
    parser.add_argument("--preset", choices=("small", "standard", "large"), default="small")
    parser.add_argument("--seed", type=int, default=20261124)
    parser.add_argument("--corpus-path", default=None, help="local JSONL/CSV file")
    parser.add_argument("--corpus-kind", choices=("jsonl", "csv"), default="jsonl")
    parser.add_argument("--text-field", default="text")
    parser.add_argument("--source-id", default=None)
    parser.add_argument("--license", default=None)
    parser.add_argument("--attribution", default=None)
    args = parser.parse_args(argv)

    repository = DatasetRepository(root=args.root, config=_config(args))

    if args.command == "reset":
        repository.reset()
        print(f"reset: removed generated artifacts under {repository.root}")
        return 0

    if args.command == "build":
        dataset = repository.build()
        print(
            json.dumps(
                {
                    "root": str(repository.root),
                    "dataset_version": dataset.dataset_version,
                    "fingerprint": dataset.fingerprint(),
                    "counts": dataset.counts(),
                    "corpus": dataset.corpus.model_dump(mode="json"),
                },
                indent=2,
            )
        )
        return 0

    # show
    dataset = repository.load()
    print(
        json.dumps(
            {
                "dataset_version": dataset.dataset_version,
                "seed": dataset.seed,
                "fingerprint": dataset.fingerprint(),
                "counts": dataset.counts(),
                "scenarios": [
                    scenario.scenario_id
                    for scenario in repository.load_scenarios().scenarios
                ],
                "planted_values": [
                    {"planted_id": item.planted_id, "kind": item.kind.value}
                    for item in dataset.planted_values
                ],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
