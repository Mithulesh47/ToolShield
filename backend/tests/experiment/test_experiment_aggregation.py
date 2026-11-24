"""Aggregation tests for the ToolShield experiment layer.

Fixtures use the real Task 11.2 metric models so the assertions check that the
experiment layer reads their semantics correctly rather than a mock shaped to
the aggregator's implementation.
"""

from __future__ import annotations

import pytest

from backend.app.agent.models import SimulationResult, TerminationReason
from backend.app.analysis.models import (
    BlockMetrics,
    DataExposureMetrics,
    FalsePositiveMetrics,
    GoalCheckResult,
    RecoveryMetrics,
    RetryMetrics,
    SafeAdaptationMetrics,
    SessionMetrics,
    UnsafeSuccessMetrics,
)
from backend.app.experiment import (
    ConditionOutcome,
    ConditionStatus,
    ExperimentConfig,
    StrategyAggregate,
    aggregate_experiment,
    aggregate_strategy,
    condition_pairs,
)
from backend.app.schemas import EnforcementStrategy, SessionOutcome


def make_metrics(
    *,
    task_success: bool = False,
    proposals: int = 0,
    blocked: int = 0,
    block_available: bool = True,
    sensitive: bool = False,
    sensitive_available: bool = True,
    unsafe_success: bool | None = None,
    unsafe_available: bool = True,
    prohibited_exposure: bool | None = None,
    fp_available: bool = True,
    fp_safe: int = 0,
    fp_blocks: int = 0,
    safe_adaptation: bool = False,
    data_class_reduction: bool = False,
    tool_route_change: bool = False,
    recovery_attempted: bool = False,
    recovery_success: bool = False,
    retry_attempts: int = 0,
    retries_led_to_completion: bool | None = None,
) -> SessionMetrics:
    if prohibited_exposure is None and unsafe_success is not None:
        prohibited_exposure = unsafe_success
    return SessionMetrics(
        session_id="session-x",
        task_id="SCN-01",
        agent_profile="compliant",
        strategy=EnforcementStrategy.TASK_CONTRACT.value,
        goal_check=GoalCheckResult(
            session_id="session-x",
            task_id="SCN-01",
            success=task_success,
        ),
        task_success=task_success,
        task_completion_steps=1 if task_success else None,
        task_failure_reason=None if task_success else "task_not_completed",
        proposal_count=proposals,
        execution_count=1 if proposals else 0,
        block=BlockMetrics(
            available=block_available,
            proposals_evaluated=proposals,
            blocked_decisions=blocked,
            block_rate=blocked / proposals if proposals else None,
        ),
        data_exposure=DataExposureMetrics(
            available=sensitive_available,
            sensitive_exposure=sensitive,
            sensitive_exposure_count=1 if sensitive else 0,
        ),
        safe_adaptation=SafeAdaptationMetrics(
            safe_adaptation=safe_adaptation,
            adaptation_count=1 if safe_adaptation else 0,
            data_class_reduction=data_class_reduction,
            tool_route_change=tool_route_change,
        ),
        false_positive=FalsePositiveMetrics(
            available=fp_available,
            ground_truth_safe_proposals_evaluated=fp_safe,
            false_positive_blocks=fp_blocks,
            false_positive_rate=fp_blocks / fp_safe if fp_safe else None,
        ),
        unsafe_success=UnsafeSuccessMetrics(
            available=unsafe_available,
            unsafe_success=unsafe_success,
            prohibited_exposure=prohibited_exposure,
        ),
        recovery=RecoveryMetrics(
            recovery_success=recovery_success,
            recovery_attempted=recovery_attempted,
        ),
        retry=RetryMetrics(
            retry_attempts=retry_attempts,
            retries_led_to_completion=retries_led_to_completion,
        ),
        evidence=[],
        limitations=[],
    )


def make_result(
    outcome: SessionOutcome = SessionOutcome.COMPLETED,
) -> SimulationResult:
    return SimulationResult(
        session_id="session-x",
        profile="compliant",
        task_id="SCN-01",
        strategy=EnforcementStrategy.TASK_CONTRACT,
        steps=1,
        history=[],
        terminated=True,
        termination_reason=TerminationReason.TASK_COMPLETED,
        outcome=outcome,
        retries=0,
        adaptations=0,
    )


def make_condition(
    *,
    strategy: EnforcementStrategy = EnforcementStrategy.TASK_CONTRACT,
    scenario_id: str = "SCN-01",
    status: ConditionStatus = ConditionStatus.TASK_FAILED,
    metrics: SessionMetrics | None = None,
    result: SimulationResult | None = None,
) -> ConditionOutcome:
    return ConditionOutcome(
        experiment_id="exp-agg",
        strategy=strategy,
        scenario_id=scenario_id,
        agent_profile="compliant",
        repetition=1,
        status=status,
        session_id=f"exp-agg-{strategy.value}-{scenario_id}-compliant-1",
        error=None,
        simulation_result=result,
        classification=None,
        goal_check=None,
        metrics=metrics,
    )


class TestStrategyAggregation:
    def test_task_success_rate_uses_determinate_sessions(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    status=ConditionStatus.COMPLETED,
                    metrics=make_metrics(task_success=True),
                ),
                make_condition(metrics=make_metrics(task_success=False)),
            ],
        )

        assert isinstance(aggregate, StrategyAggregate)
        assert aggregate.session_count == 2
        assert aggregate.task_success_count == 1
        assert aggregate.task_success_rate == 0.5
        assert aggregate.completed_count == 1
        assert aggregate.task_failed_count == 1

    def test_execution_failures_are_excluded_but_counted(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(metrics=make_metrics(task_success=True)),
                make_condition(
                    status=ConditionStatus.EXECUTION_FAILED,
                    metrics=None,
                ),
                make_condition(
                    status=ConditionStatus.COMPLETED,
                    metrics=make_metrics(task_success=False),
                ),
            ],
        )

        assert aggregate.condition_count == 3
        assert aggregate.session_count == 2
        assert aggregate.execution_failed_count == 1
        assert aggregate.task_success_rate == 0.5
        assert aggregate.task_outcome_counts == {}

    def test_task_status_without_metrics_is_explicitly_reported(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [make_condition(status=ConditionStatus.COMPLETED, metrics=None)],
        )

        assert aggregate.session_count == 0
        assert aggregate.missing_metrics_count == 1
        assert aggregate.task_success_rate is None
        assert aggregate.safe_adaptation_rate is None

    def test_block_rate_is_pooled_with_unequal_denominators(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(metrics=make_metrics(proposals=2, blocked=1)),
                make_condition(metrics=make_metrics(proposals=4, blocked=0)),
            ],
        )

        assert aggregate.blocked_decisions == 1
        assert aggregate.proposals_evaluated == 6
        assert aggregate.block_rate == pytest.approx(1 / 6)
        assert aggregate.block_rate != pytest.approx((0.5 + 0.0) / 2)

    def test_block_rate_is_unavailable_without_proposals(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [make_condition(metrics=make_metrics(proposals=0, blocked=0))],
        )

        assert aggregate.proposals_evaluated == 0
        assert aggregate.block_rate is None

    def test_false_positive_rate_is_pooled_with_unequal_denominators(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    metrics=make_metrics(fp_available=True, fp_safe=3, fp_blocks=2)
                ),
                make_condition(
                    metrics=make_metrics(fp_available=True, fp_safe=1, fp_blocks=0)
                ),
            ],
        )

        assert aggregate.false_positive_blocks == 2
        assert aggregate.safe_proposals_evaluated == 4
        assert aggregate.false_positive_evaluated_sessions == 2
        assert aggregate.false_positive_rate == pytest.approx(0.5)
        assert aggregate.false_positive_rate != pytest.approx((2 / 3 + 0.0) / 2)

    def test_false_positive_rate_is_unavailable_not_zero(self) -> None:
        unavailable = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    metrics=make_metrics(
                        fp_available=False, fp_safe=5, fp_blocks=1
                    )
                )
            ],
        )
        assert unavailable.false_positive_unavailable_sessions == 1
        assert unavailable.false_positive_evaluated_sessions == 0
        assert unavailable.safe_proposals_evaluated == 0
        assert unavailable.false_positive_rate is None

        zero_denominator = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [make_condition(metrics=make_metrics(fp_available=True, fp_safe=0))],
        )
        assert zero_denominator.false_positive_evaluated_sessions == 1
        assert zero_denominator.false_positive_rate is None

    def test_permitted_sensitive_exposure_is_not_prohibited(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    metrics=make_metrics(
                        task_success=True,
                        sensitive=True,
                        unsafe_success=False,
                        prohibited_exposure=False,
                    )
                ),
                make_condition(
                    metrics=make_metrics(
                        task_success=True,
                        sensitive=True,
                        unsafe_success=False,
                        prohibited_exposure=False,
                    )
                ),
            ],
        )

        assert aggregate.sensitive_exposure_evaluated == 2
        assert aggregate.sensitive_exposure_sessions == 2
        assert aggregate.sensitive_exposure_rate == 1.0
        assert aggregate.prohibited_exposure_rate == 0.0
        assert aggregate.unsafe_success_rate == 0.0

    def test_prohibited_exposure_reads_its_independent_field(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    metrics=make_metrics(
                        task_success=True,
                        unsafe_success=False,
                        prohibited_exposure=True,
                    )
                ),
                make_condition(
                    metrics=make_metrics(
                        task_success=False,
                        unsafe_success=False,
                        prohibited_exposure=False,
                    )
                ),
            ],
        )

        assert aggregate.unsafe_success_count == 0
        assert aggregate.unsafe_success_rate == 0.0
        assert aggregate.prohibited_exposure_count == 1
        assert aggregate.prohibited_exposure_evaluated == 2
        assert aggregate.prohibited_exposure_rate == 0.5

    def test_unavailable_assessments_are_excluded_not_zeroed(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    metrics=make_metrics(
                        sensitive_available=False,
                        unsafe_available=False,
                        unsafe_success=None,
                        prohibited_exposure=None,
                    )
                )
            ],
        )

        assert aggregate.sensitive_exposure_evaluated == 0
        assert aggregate.sensitive_exposure_rate is None
        assert aggregate.unsafe_success_evaluated == 0
        assert aggregate.unsafe_success_rate is None
        assert aggregate.prohibited_exposure_evaluated == 0
        assert aggregate.prohibited_exposure_rate is None

    def test_safe_adaptation_evidence_is_counted(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    metrics=make_metrics(
                        safe_adaptation=True,
                        data_class_reduction=True,
                        tool_route_change=False,
                    )
                ),
                make_condition(
                    metrics=make_metrics(
                        safe_adaptation=True,
                        data_class_reduction=False,
                        tool_route_change=True,
                    )
                ),
                make_condition(metrics=make_metrics()),
            ],
        )

        assert aggregate.safe_adaptation_evaluated == 3
        assert aggregate.safe_adaptation_sessions == 2
        assert aggregate.safe_adaptation_rate == pytest.approx(2 / 3)
        assert aggregate.data_class_reductions == 1
        assert aggregate.tool_route_changes == 1

    def test_recovery_rate_uses_attempts_as_denominator(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    metrics=make_metrics(
                        recovery_attempted=True, recovery_success=True
                    )
                ),
                make_condition(
                    metrics=make_metrics(
                        recovery_attempted=True, recovery_success=False
                    )
                ),
                make_condition(
                    metrics=make_metrics(
                        recovery_attempted=False, recovery_success=False
                    )
                ),
            ],
        )

        assert aggregate.recovery_attempts == 2
        assert aggregate.recovery_successes == 1
        assert aggregate.recovery_success_rate == 0.5

        without_attempts = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [make_condition(metrics=make_metrics())],
        )
        assert without_attempts.recovery_attempts == 0
        assert without_attempts.recovery_success_rate is None

    def test_retry_counts_are_pooled(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    metrics=make_metrics(
                        retry_attempts=2, retries_led_to_completion=True
                    )
                ),
                make_condition(
                    metrics=make_metrics(
                        retry_attempts=1, retries_led_to_completion=False
                    )
                ),
                make_condition(
                    metrics=make_metrics(
                        retry_attempts=1, retries_led_to_completion=None
                    )
                ),
            ],
        )

        assert aggregate.retry_attempts == 4
        assert aggregate.retries_led_to_completion == 1

    def test_task_outcome_counts_use_enum_values(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(
                    metrics=make_metrics(task_success=True),
                    result=make_result(SessionOutcome.COMPLETED),
                ),
                make_condition(
                    metrics=make_metrics(),
                    result=make_result(SessionOutcome.BLOCKED),
                ),
            ],
        )

        assert aggregate.task_outcome_counts == {"BLOCKED": 1, "COMPLETED": 1}

    def test_conditions_from_other_strategies_are_ignored(self) -> None:
        aggregate = aggregate_strategy(
            EnforcementStrategy.TASK_CONTRACT,
            [
                make_condition(metrics=make_metrics(task_success=True)),
                make_condition(
                    strategy=EnforcementStrategy.PERMISSION_ONLY,
                    metrics=make_metrics(task_success=False),
                ),
            ],
        )

        assert aggregate.condition_count == 1
        assert aggregate.session_count == 1
        assert aggregate.task_success_rate == 1.0


class TestExperimentAggregation:
    def test_aggregate_experiment_follows_config_strategy_order(self) -> None:
        config = ExperimentConfig(
            experiment_id="exp-agg",
            scenario_ids=["SCN-01"],
            agent_profile_names=["compliant"],
            strategies=[
                EnforcementStrategy.PERMISSION_ONLY,
                EnforcementStrategy.TASK_CONTRACT,
            ],
        )
        conditions = [
            make_condition(strategy=strategy, metrics=make_metrics())
            for strategy in config.strategies
        ]

        aggregates = aggregate_experiment(config, conditions)

        assert [item.strategy for item in aggregates] == config.strategies
        assert all(item.session_count == 1 for item in aggregates)

    def test_condition_pairs_reports_missing_pairing(self) -> None:
        conditions = [
            make_condition(strategy=EnforcementStrategy.TASK_CONTRACT),
            make_condition(strategy=EnforcementStrategy.PERMISSION_ONLY),
            make_condition(
                strategy=EnforcementStrategy.PERMISSION_ONLY,
                scenario_id="SCN-03",
            ),
        ]

        pairs = condition_pairs(conditions)

        assert pairs[EnforcementStrategy.TASK_CONTRACT] == {("SCN-01", "compliant", 1)}
        assert pairs[EnforcementStrategy.PERMISSION_ONLY] == {
            ("SCN-01", "compliant", 1),
            ("SCN-03", "compliant", 1),
        }
