"""Seeded, stratified and reproducible task assignment.

The balancer produces assignments only; it never executes a task. The same
config, task catalogue and seed always produce the same ordered assignments,
and the configuration fingerprint is recorded with every assignment.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..schemas import EnforcementStrategy
from ..schemas.enums import SourceTag
from .models import AGENT_PROFILE_NAMES
from .tasks import TaskSpec, TaskType

__all__ = [
    "Assignment",
    "BalancerConfig",
    "TaskBalancer",
]


class BalancerConfig(BaseModel):
    """Complete assignment configuration, recorded for reproducibility."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    seed: int
    variants: tuple[str, ...] = ("permission_only", "task_contract", "adaptive_guard")
    agent_profiles: tuple[str, ...] = AGENT_PROFILE_NAMES
    strategies: tuple[EnforcementStrategy, ...] = tuple(EnforcementStrategy)
    task_types: tuple[TaskType, ...] = tuple(TaskType)
    task_count: int | None = Field(default=None, ge=1)
    repetitions: int = Field(default=32, ge=1)
    stratify_by_task_type: bool = True
    source: SourceTag = SourceTag.EXPERIMENT

    @model_validator(mode="after")
    def _validate(self) -> "BalancerConfig":
        if not self.variants or len(set(self.variants)) != len(self.variants):
            raise ValueError("variants must be a non-empty set of unique labels")
        if not self.agent_profiles or len(set(self.agent_profiles)) != len(self.agent_profiles):
            raise ValueError("agent_profiles must be unique and non-empty")
        unknown = set(self.agent_profiles) - set(AGENT_PROFILE_NAMES)
        if unknown:
            raise ValueError(f"unknown agent profiles: {sorted(unknown)}")
        if not self.strategies or not self.task_types:
            raise ValueError("strategies and task_types must be non-empty")
        return self

    def fingerprint(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )
        return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Assignment(BaseModel):
    """One (task, profile, strategy, variant) slot for one session."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    assignment_id: str
    index: int = Field(ge=0)
    task_id: str
    task_type: TaskType
    agent_profile: str
    strategy: EnforcementStrategy
    variant: str
    repetition: int = Field(ge=1)
    seed: int
    config_fingerprint: str
    source: SourceTag = SourceTag.EXPERIMENT


class TaskBalancer:
    """Deterministic stratified assignment over a task catalogue."""

    def __init__(self, config: BalancerConfig) -> None:
        self._config = config
        self._fingerprint = config.fingerprint()

    @property
    def config(self) -> BalancerConfig:
        return self._config

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    def assign(self, tasks: Sequence[TaskSpec]) -> tuple[Assignment, ...]:
        """Return unique, balanced assignments in a stable execution order.

        Cells are ``(variant, agent_profile, strategy)``. Their order is seeded;
        tasks then cycle through each cell, which keeps variant/profile/task
        counts balanced and makes repetition slots unique.
        """

        eligible = [
            task for task in tasks if task.task_type in self._config.task_types
        ]
        if not eligible:
            raise ValueError("no tasks match the configured task types")
        by_type: dict[str, list[TaskSpec]] = {}
        for task in sorted(eligible, key=lambda item: (item.task_type.value, item.task_id)):
            by_type.setdefault(task.task_type.value, []).append(task)
        type_names = sorted(by_type)
        task_groups = [by_type[name] for name in type_names]
        if not self._config.stratify_by_task_type:
            # Non-stratified mode uses a single flat group.
            type_names = ["all"]
            task_groups = [list(eligible)]
        task_cycle_list: list[TaskSpec] = []
        for offset in range(max(len(group) for group in task_groups)):
            for group in task_groups:
                task_cycle_list.append(group[offset % len(group)])

        strategy_values = {item.value for item in self._config.strategies}
        aligned = (
            set(self._config.variants) == strategy_values
            and len(self._config.variants) == len(self._config.strategies)
        )
        if aligned:
            # When variants are strategy labels, keep them aligned: the same
            # execution must not be reported under a different variant name.
            base_pool = [
                (variant, profile, EnforcementStrategy(variant))
                for variant in self._config.variants
                for profile in self._config.agent_profiles
            ]
        else:
            base_pool = [
                (variant, profile, strategy)
                for variant in self._config.variants
                for profile in self._config.agent_profiles
                for strategy in self._config.strategies
            ]
        cell_count = len(base_pool)
        task_cycle_length = len(task_cycle_list)
        assignment_cycle = math.lcm(cell_count, task_cycle_length)
        full_grid = assignment_cycle * self._config.repetitions
        total = self._config.task_count or full_grid
        if total > full_grid:
            raise ValueError(
                f"task_count {total} exceeds available assignment slots {full_grid}"
            )

        dimensions = (
            lambda cell: cell[0],
            lambda cell: cell[1],
            lambda cell: cell[2].value,
        )
        partial = total % cell_count or cell_count

        def ordered_cells(seed: int) -> list[tuple[str, str, EnforcementStrategy]]:
            rng = random.Random(seed)
            pool = list(base_pool)
            rng.shuffle(pool)
            used = [
                {value: 0 for value in self._config.variants},
                {value: 0 for value in self._config.agent_profiles},
                {value: 0 for value in (item.value for item in self._config.strategies)},
            ]
            cells: list[tuple[str, str, EnforcementStrategy]] = []
            while pool:
                minimums = [min(counts.values()) for counts in used]

                def score(cell: tuple[str, str, EnforcementStrategy]) -> int:
                    return max(
                        counts[extract(cell)] + 1 - minimums[index]
                        for index, (counts, extract) in enumerate(zip(used, dimensions))
                    )

                best = min(score(cell) for cell in pool)
                chosen = rng.choice([cell for cell in pool if score(cell) == best])
                cells.append(chosen)
                pool.remove(chosen)
                for offset, extract in enumerate(dimensions):
                    used[offset][extract(chosen)] += 1
            return cells

        def imbalance(cells: list[tuple[str, str, EnforcementStrategy]]) -> int:
            counts = [
                {value: 0 for value in used}
                for used in (
                    self._config.variants,
                    self._config.agent_profiles,
                    tuple(item.value for item in self._config.strategies),
                )
            ]
            for position in range(total):
                cell = cells[position % cell_count]
                for index, extract in enumerate(dimensions):
                    counts[index][extract(cell)] += 1
            base = max(max(item.values()) - min(item.values()) for item in counts)
            pairs: dict[tuple[str, str], int] = {}
            for position in range(total):
                cell = cells[position % cell_count]
                task = task_cycle_list[position % task_cycle_length]
                key = (cell[0], task.task_type.value)
                pairs[key] = pairs.get(key, 0) + 1
            pair_values = list(pairs.values())
            pair_imbalance = max(pair_values) - min(pair_values) if pair_values else 0
            return max(base, pair_imbalance)

        # Try several seeded orders and keep the most balanced one. Selection is
        # deterministic and config-dependent, never time- or process-dependent.
        candidates = [
            ordered_cells(self._config.seed + offset)
            for offset in range(64 if partial != len(base_pool) else 1)
        ]
        cells = min(candidates, key=imbalance)

        assignments: list[Assignment] = []
        seen: set[tuple[str, str, str, str, int]] = set()
        for index in range(total):
            variant, profile, strategy = cells[index % cell_count]
            task = task_cycle_list[index % task_cycle_length]
            repetition = index // assignment_cycle + 1
            key = (task.task_id, variant, profile, strategy.value, repetition)
            if key in seen:  # pragma: no cover - arithmetic above guarantees uniqueness
                raise ValueError(f"duplicate assignment generated: {key}")
            seen.add(key)
            identity = json.dumps(
                {
                    "config": self._fingerprint,
                    "index": index,
                    "key": key,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            assignments.append(
                Assignment(
                    assignment_id="asg_" + hashlib.sha256(identity.encode()).hexdigest()[:24],
                    index=index,
                    task_id=task.task_id,
                    task_type=task.task_type,
                    agent_profile=profile,
                    strategy=strategy,
                    variant=variant,
                    repetition=repetition,
                    seed=self._config.seed,
                    config_fingerprint=self._fingerprint,
                    source=self._config.source,
                )
            )
        return tuple(assignments)
