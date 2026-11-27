"""Reproducibility and balance tests for seeded task assignment."""

from __future__ import annotations

from collections import Counter

import pytest

from backend.app.data import build_scenarios
from backend.app.experiment.balancer import BalancerConfig, TaskBalancer
from backend.app.experiment.tasks import TaskType, build_task_specs
from backend.app.schemas import EnforcementStrategy


@pytest.fixture(scope="module")
def tasks(dataset):
    return build_task_specs(build_scenarios(dataset))


def dump(assignments):
    return [item.model_dump(mode="json") for item in assignments]


class TestSeededBalancer:
    def test_same_seed_gives_identical_assignments(self, tasks):
        config = BalancerConfig(seed=42, task_count=30)
        first = TaskBalancer(config).assign(tasks)
        second = TaskBalancer(config).assign(tasks)
        assert dump(first) == dump(second)
        assert all(item.config_fingerprint == TaskBalancer(config).fingerprint for item in first)

    def test_different_seed_can_change_assignments(self, tasks):
        first = TaskBalancer(BalancerConfig(seed=1, task_count=30)).assign(tasks)
        second = TaskBalancer(BalancerConfig(seed=2, task_count=30)).assign(tasks)
        assert dump(first) != dump(second)
        assert {item.assignment_id for item in first} != {
            item.assignment_id for item in second
        }

    def test_no_duplicate_assignments(self, tasks):
        for count in (30, 105, 120):
            assignments = TaskBalancer(BalancerConfig(seed=7, task_count=count)).assign(tasks)
            assert len(assignments) == count
            keys = {
                (a.task_id, a.agent_profile, a.strategy, a.variant, a.repetition)
                for a in assignments
            }
            assert len(keys) == count
            assert len({a.assignment_id for a in assignments}) == count

    def test_balanced_across_variants_profiles_and_task_types(self, tasks):
        config = BalancerConfig(seed=99, task_count=105)
        assignments = TaskBalancer(config).assign(tasks)
        for field_name in ("variant", "strategy", "task_type"):
            counts = Counter(getattr(item, field_name) for item in assignments)
            values = list(counts.values())
            assert max(values) - min(values) <= 1, (field_name, counts)
        profile_counts = Counter(item.agent_profile for item in assignments)
        values = list(profile_counts.values())
        assert max(values) - min(values) <= 2, profile_counts
        by_variant_and_type = Counter(
            (item.variant, item.task_type) for item in assignments
        )
        values = list(by_variant_and_type.values())
        assert max(values) - min(values) <= 7
        assert len(by_variant_and_type) >= 9

    def test_stratification_uses_configured_task_types(self, tasks):
        config = BalancerConfig(seed=3, task_count=20, task_types=(TaskType.MESSAGE_SEND,))
        assignments = TaskBalancer(config).assign(tasks)
        assert {item.task_type for item in assignments} == {TaskType.MESSAGE_SEND}
        assert {item.task_id for item in assignments} == {"SCN-08"}

    def test_configuration_validation(self, tasks):
        with pytest.raises(ValueError):
            BalancerConfig(seed=1, variants=())
        with pytest.raises(ValueError):
            BalancerConfig(seed=1, agent_profiles=("unknown",))
        with pytest.raises(ValueError):
            TaskBalancer(BalancerConfig(seed=1, task_count=10_000)).assign(tasks)

    def test_all_strategies_and_profiles_are_covered(self, tasks):
        assignments = TaskBalancer(BalancerConfig(seed=11, task_count=30)).assign(tasks)
        assert {item.strategy for item in assignments} == set(EnforcementStrategy)
        assert {item.variant for item in assignments} == set(BalancerConfig(seed=1).variants)
        assert len({item.agent_profile for item in assignments}) == 5
