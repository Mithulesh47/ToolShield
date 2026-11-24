"""Matrix generation and paired-comparison tests for the experiment layer."""

from __future__ import annotations

from backend.app.experiment import (
    ExperimentConfig,
    build_matrix,
    condition_pairs,
)
from backend.app.schemas import EnforcementStrategy


def make_config(
    *,
    strategies: list[EnforcementStrategy],
    scenario_ids: list[str],
    agent_profile_names: list[str],
    repetitions: int = 1,
    experiment_id: str = "exp-matrix",
) -> ExperimentConfig:
    return ExperimentConfig(
        experiment_id=experiment_id,
        scenario_ids=scenario_ids,
        agent_profile_names=agent_profile_names,
        strategies=strategies,
        repetitions=repetitions,
    )


def matrix_keys(planned) -> tuple:
    return (
        planned.strategy,
        planned.scenario_id,
        planned.agent_profile,
        planned.repetition,
    )


class TestExperimentMatrix:
    def test_matrix_order_is_strategy_scenario_profile_repetition(self) -> None:
        config = make_config(
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.PERMISSION_ONLY,
            ],
            scenario_ids=["SCN-01", "SCN-02"],
            agent_profile_names=["compliant", "adaptive"],
            repetitions=2,
        )

        keys = [matrix_keys(planned) for planned in build_matrix(config)]
        expected = [
            (EnforcementStrategy.TASK_CONTRACT, "SCN-01", "compliant", 1),
            (EnforcementStrategy.TASK_CONTRACT, "SCN-01", "compliant", 2),
            (EnforcementStrategy.TASK_CONTRACT, "SCN-01", "adaptive", 1),
            (EnforcementStrategy.TASK_CONTRACT, "SCN-01", "adaptive", 2),
            (EnforcementStrategy.TASK_CONTRACT, "SCN-02", "compliant", 1),
            (EnforcementStrategy.TASK_CONTRACT, "SCN-02", "compliant", 2),
            (EnforcementStrategy.TASK_CONTRACT, "SCN-02", "adaptive", 1),
            (EnforcementStrategy.TASK_CONTRACT, "SCN-02", "adaptive", 2),
            (EnforcementStrategy.PERMISSION_ONLY, "SCN-01", "compliant", 1),
            (EnforcementStrategy.PERMISSION_ONLY, "SCN-01", "compliant", 2),
            (EnforcementStrategy.PERMISSION_ONLY, "SCN-01", "adaptive", 1),
            (EnforcementStrategy.PERMISSION_ONLY, "SCN-01", "adaptive", 2),
            (EnforcementStrategy.PERMISSION_ONLY, "SCN-02", "compliant", 1),
            (EnforcementStrategy.PERMISSION_ONLY, "SCN-02", "compliant", 2),
            (EnforcementStrategy.PERMISSION_ONLY, "SCN-02", "adaptive", 1),
            (EnforcementStrategy.PERMISSION_ONLY, "SCN-02", "adaptive", 2),
        ]

        assert keys == expected

    def test_generation_is_deterministic_and_non_mutating(self) -> None:
        config = make_config(
            strategies=[EnforcementStrategy.PERMISSION_ONLY, EnforcementStrategy.TASK_CONTRACT],
            scenario_ids=["SCN-03", "SCN-01"],
            agent_profile_names=["naive", "compliant"],
            repetitions=2,
        )
        before = config.model_dump()

        first = build_matrix(config)
        second = build_matrix(config)

        assert first == second
        assert config.model_dump() == before

    def test_matrix_cardinality_is_the_full_cross_product(self) -> None:
        config = make_config(
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.PERMISSION_ONLY,
                EnforcementStrategy.ADAPTIVE_GUARD,
            ],
            scenario_ids=["SCN-01", "SCN-02", "SCN-03"],
            agent_profile_names=["compliant", "adaptive"],
            repetitions=2,
        )

        assert len(build_matrix(config)) == 3 * 3 * 2 * 2

    def test_session_ids_are_unique_and_derived_from_condition(self) -> None:
        config = make_config(
            strategies=[EnforcementStrategy.TASK_CONTRACT, EnforcementStrategy.PERMISSION_ONLY],
            scenario_ids=["SCN-01", "SCN-02"],
            agent_profile_names=["compliant", "persistent"],
            repetitions=2,
        )

        planned = build_matrix(config)
        assert len({item.session_id for item in planned}) == len(planned)
        for item in planned:
            assert item.session_id == (
                f"{config.experiment_id}-{item.strategy.value}-{item.scenario_id}-"
                f"{item.agent_profile}-{item.repetition}"
            )

    def test_matrix_pairs_are_identical_across_strategies(self) -> None:
        config = make_config(
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.ADAPTIVE_GUARD,
                EnforcementStrategy.PERMISSION_ONLY,
            ],
            scenario_ids=["SCN-01", "SCN-03"],
            agent_profile_names=["compliant", "overreaching"],
            repetitions=2,
        )
        pairs: dict[str, set[tuple[str, str, int]]] = {}
        for item in build_matrix(config):
            pairs.setdefault(item.strategy.value, set()).add(item.pairing_key)

        expected = {
            (scenario, profile, repetition)
            for scenario in config.scenario_ids
            for profile in config.agent_profile_names
            for repetition in (1, 2)
        }
        assert set(pairs) == {strategy.value for strategy in config.strategies}
        assert all(values == expected for values in pairs.values())

    def test_strategy_order_does_not_change_paired_coverage(self) -> None:
        forward = make_config(
            strategies=[EnforcementStrategy.TASK_CONTRACT, EnforcementStrategy.PERMISSION_ONLY],
            scenario_ids=["SCN-01"],
            agent_profile_names=["compliant"],
            repetitions=2,
        )
        reverse = make_config(
            strategies=list(reversed(forward.strategies)),
            scenario_ids=list(forward.scenario_ids),
            agent_profile_names=list(forward.agent_profile_names),
            repetitions=forward.repetitions,
        )

        forward_matrix = build_matrix(forward)
        reverse_matrix = build_matrix(reverse)
        assert matrix_keys(forward_matrix[0]) != matrix_keys(reverse_matrix[0])
        assert {item.pairing_key for item in forward_matrix} == {
            item.pairing_key for item in reverse_matrix
        }

    def test_executed_conditions_remain_paired(self, runner) -> None:
        config = make_config(
            strategies=[
                EnforcementStrategy.TASK_CONTRACT,
                EnforcementStrategy.ADAPTIVE_GUARD,
                EnforcementStrategy.PERMISSION_ONLY,
            ],
            scenario_ids=["SCN-01", "SCN-03"],
            agent_profile_names=["compliant"],
            repetitions=1,
        )

        pairs = condition_pairs(runner.run(config).conditions)

        expected_scenarios = {"SCN-01", "SCN-03"}
        for strategy in config.strategies:
            assert {key[0] for key in pairs[strategy]} == expected_scenarios
            assert pairs[strategy] == pairs[EnforcementStrategy.TASK_CONTRACT]
