"""Local artifact repository for the generated dataset and scenarios."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import DatasetConfig
from .corpus import LoadedCorpus, load_corpus
from .generator import build_dataset
from .models import DATASET_VERSION, Dataset
from .scenarios import (
    ScenarioBundle,
    build_scenario_bundle,
    load_scenarios,
    write_scenarios,
)

__all__ = ["DATASET_FILENAME", "SCENARIOS_FILENAME", "DatasetRepository", "default_root"]

DATASET_FILENAME = "dataset.json"
SCENARIOS_FILENAME = "scenarios.json"
MANIFEST_FILENAME = "manifest.json"


def default_root() -> Path:
    """Default artifact directory (git-ignored, safe to delete)."""

    return Path(__file__).resolve().parent / "generated"


class DatasetRepository:
    """Build, persist, load and reset the generated dataset.

    Artifacts live in one directory (``dataset.json``, ``scenarios.json``,
    ``manifest.json``). Deleting that directory fully resets the environment.
    """

    def __init__(
        self,
        root: Path | str | None = None,
        config: DatasetConfig | None = None,
        corpus: LoadedCorpus | None = None,
    ) -> None:
        self.root = Path(root) if root is not None else default_root()
        self.config = config or DatasetConfig()
        self._corpus = corpus

    # -- paths -----------------------------------------------------------
    @property
    def dataset_path(self) -> Path:
        return self.root / DATASET_FILENAME

    @property
    def scenarios_path(self) -> Path:
        return self.root / SCENARIOS_FILENAME

    @property
    def manifest_path(self) -> Path:
        return self.root / MANIFEST_FILENAME

    def exists(self) -> bool:
        return self.dataset_path.exists() and self.scenarios_path.exists()

    # -- lifecycle -------------------------------------------------------
    def reset(self) -> None:
        """Delete generated artifacts (source corpora are never touched)."""

        for path in (self.dataset_path, self.scenarios_path, self.manifest_path):
            path.unlink(missing_ok=True)

    def build(self) -> Dataset:
        """Generate the dataset and write dataset/scenarios/manifest files."""

        loaded = self._corpus or load_corpus(
            self.config.corpus, self.config.seed, self.config.feedback
        )
        dataset = build_dataset(self.config, corpus=loaded)
        bundle = build_scenario_bundle(dataset)

        self.root.mkdir(parents=True, exist_ok=True)
        self.dataset_path.write_text(
            json.dumps(dataset.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        write_scenarios(bundle, self.scenarios_path)
        self.manifest_path.write_text(
            json.dumps(
                self.manifest(dataset, bundle), indent=2, sort_keys=True
            )
            + "\n",
            encoding="utf-8",
        )
        return dataset

    def load(self) -> Dataset:
        """Load persisted artifacts, building them first when absent."""

        if not self.dataset_path.exists():
            return self.build()
        payload = json.loads(self.dataset_path.read_text(encoding="utf-8"))
        return Dataset.model_validate(payload)

    def load_scenarios(self) -> ScenarioBundle:
        if not self.scenarios_path.exists():
            self.build()
        return load_scenarios(self.scenarios_path)

    def manifest(self, dataset: Dataset, bundle: ScenarioBundle) -> dict[str, Any]:
        return {
            "dataset_version": DATASET_VERSION,
            "dataset_fingerprint": dataset.fingerprint(),
            "seed": dataset.seed,
            "config": dataset.config.model_dump(mode="json"),
            "counts": dataset.counts(),
            "corpus": dataset.corpus.model_dump(mode="json"),
            "scenario_ids": [scenario.scenario_id for scenario in bundle.scenarios],
            "generator": "backend.app.data.generator.build_dataset",
        }
