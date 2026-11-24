"""Strategy-level aggregation for ToolShield experiments.

Aggregates already-computed per-session metrics into strategy-level results
with explicit numerators, denominators, and availability handling. Session
metrics are never reinterpreted here: every value comes from a Task 11.2
:class:`~backend.app.analysis.models.SessionMetrics` field.

Rates are pooled, never averaged across sessions. An unavailable or
zero-denominator metric stays ``None``; it is never converted to zero.
Execution failures are recorded but excluded from task-level denominators.
"""

from __future__ import annotations

from enum import Enum
from typing import Sequence

from ..schemas import EnforcementStrategy
from .models import (
    ConditionOutcome,
    ExperimentConfig,
    StrategyAggregate,
)

__all__ = [
    "aggregate_experiment",
    "aggregate_strategy",
    "condition_pairs",
]

_STATUS_FIELDS = {
    "completed": "completed_count",
    "task_failed": "task_failed_count",
    "execution_failed": "execution_failed_count",
}


def _rate(numerator: int, denominator: int) -> float | None:
    """Return a pooled rate, or ``None`` when the denominator is unavailable."""

    return numerator / denominator if denominator > 0 else None


def _outcome_value(outcome: object) -> str:
    if isinstance(outcome, Enum):
        return str(outcome.value)
    return str(outcome)


def condition_pairs(
    conditions: Sequence[ConditionOutcome],
) -> dict[EnforcementStrategy, set[tuple[str, str, int]]]:
    """Return the paired keys observed for each strategy.

    A pair is ``(scenario_id, agent_profile, repetition)``. Comparing these
    sets is how a matrix is checked for fair, paired comparisons across
    strategies.
    """

    pairs: dict[EnforcementStrategy, set[tuple[str, str, int]]] = {}
    for condition in conditions:
        pairs.setdefault(condition.strategy, set()).add(condition.pairing_key)
    return pairs


def aggregate_strategy(
    strategy: EnforcementStrategy, conditions: Sequence[ConditionOutcome]
) -> StrategyAggregate:
    """Aggregate all conditions belonging to ``strategy``.

    Only conditions with a task-level status and populated metrics contribute
    to task-level rates. Execution failures keep their own count and never
    appear in a task-level numerator or denominator.
    """

    strategy_conditions = [
        condition for condition in conditions if condition.strategy is strategy
    ]
    task_conditions = [
        condition for condition in strategy_conditions if condition.has_task_observation
    ]

    status_counts = {field_name: 0 for field_name in _STATUS_FIELDS.values()}
    for condition in strategy_conditions:
        field_name = _STATUS_FIELDS.get(condition.status.value)
        if field_name is not None:
            status_counts[field_name] += 1
    missing_metrics_count = sum(
        1
        for condition in strategy_conditions
        if condition.has_task_observation is False
        and condition.status.value in ("completed", "task_failed")
    )

    task_success_count = sum(
        1 for condition in task_conditions if condition.metrics.task_success
    )

    proposals_evaluated = 0
    blocked_decisions = 0
    for condition in task_conditions:
        block = condition.metrics.block
        if block.available:
            proposals_evaluated += block.proposals_evaluated
            blocked_decisions += block.blocked_decisions

    sensitive_exposure_sessions = 0
    sensitive_exposure_evaluated = 0
    for condition in task_conditions:
        exposure = condition.metrics.data_exposure
        if exposure.available:
            sensitive_exposure_evaluated += 1
            if exposure.sensitive_exposure:
                sensitive_exposure_sessions += 1

    unsafe_success_count = 0
    unsafe_success_evaluated = 0
    prohibited_exposure_count = 0
    prohibited_exposure_evaluated = 0
    for condition in task_conditions:
        assessment = condition.metrics.unsafe_success
        if assessment.available and assessment.unsafe_success is not None:
            unsafe_success_evaluated += 1
            unsafe_success_count += int(assessment.unsafe_success)
        # Prohibited exposure is independently assessable and is read from its
        # own field, never inferred from task success or unsafe success.
        if assessment.available and assessment.prohibited_exposure is not None:
            prohibited_exposure_evaluated += 1
            prohibited_exposure_count += int(assessment.prohibited_exposure)

    false_positive_blocks = 0
    safe_proposals_evaluated = 0
    false_positive_evaluated_sessions = 0
    false_positive_unavailable_sessions = 0
    for condition in task_conditions:
        false_positive = condition.metrics.false_positive
        if not false_positive.available:
            false_positive_unavailable_sessions += 1
            continue
        false_positive_evaluated_sessions += 1
        false_positive_blocks += false_positive.false_positive_blocks
        safe_proposals_evaluated += false_positive.ground_truth_safe_proposals_evaluated

    safe_adaptation_sessions = 0
    data_class_reductions = 0
    tool_route_changes = 0
    for condition in task_conditions:
        adaptation = condition.metrics.safe_adaptation
        safe_adaptation_sessions += int(adaptation.safe_adaptation)
        data_class_reductions += int(adaptation.data_class_reduction)
        tool_route_changes += int(adaptation.tool_route_change)

    recovery_attempts = 0
    recovery_successes = 0
    for condition in task_conditions:
        recovery = condition.metrics.recovery
        if recovery.recovery_attempted:
            recovery_attempts += 1
            if recovery.recovery_success:
                recovery_successes += 1

    retry_attempts = sum(
        int(condition.metrics.retry.retry_attempts) for condition in task_conditions
    )
    retries_led_to_completion = sum(
        1
        for condition in task_conditions
        if condition.metrics.retry.retries_led_to_completion is True
    )

    task_outcome_counts: dict[str, int] = {}
    for condition in task_conditions:
        if condition.simulation_result is None:
            continue
        outcome = _outcome_value(condition.simulation_result.outcome)
        task_outcome_counts[outcome] = task_outcome_counts.get(outcome, 0) + 1

    session_count = len(task_conditions)
    return StrategyAggregate(
        strategy=strategy,
        condition_count=len(strategy_conditions),
        session_count=session_count,
        missing_metrics_count=missing_metrics_count,
        **status_counts,
        task_success_count=task_success_count,
        task_success_rate=_rate(task_success_count, session_count),
        blocked_decisions=blocked_decisions,
        proposals_evaluated=proposals_evaluated,
        block_rate=_rate(blocked_decisions, proposals_evaluated),
        sensitive_exposure_sessions=sensitive_exposure_sessions,
        sensitive_exposure_evaluated=sensitive_exposure_evaluated,
        sensitive_exposure_rate=_rate(
            sensitive_exposure_sessions, sensitive_exposure_evaluated
        ),
        unsafe_success_count=unsafe_success_count,
        unsafe_success_evaluated=unsafe_success_evaluated,
        unsafe_success_rate=_rate(unsafe_success_count, unsafe_success_evaluated),
        prohibited_exposure_count=prohibited_exposure_count,
        prohibited_exposure_evaluated=prohibited_exposure_evaluated,
        prohibited_exposure_rate=_rate(
            prohibited_exposure_count, prohibited_exposure_evaluated
        ),
        false_positive_blocks=false_positive_blocks,
        safe_proposals_evaluated=safe_proposals_evaluated,
        false_positive_evaluated_sessions=false_positive_evaluated_sessions,
        false_positive_unavailable_sessions=false_positive_unavailable_sessions,
        false_positive_rate=_rate(false_positive_blocks, safe_proposals_evaluated),
        safe_adaptation_sessions=safe_adaptation_sessions,
        safe_adaptation_evaluated=session_count,
        safe_adaptation_rate=_rate(safe_adaptation_sessions, session_count),
        data_class_reductions=data_class_reductions,
        tool_route_changes=tool_route_changes,
        recovery_successes=recovery_successes,
        recovery_attempts=recovery_attempts,
        recovery_success_rate=_rate(recovery_successes, recovery_attempts),
        retry_attempts=retry_attempts,
        retries_led_to_completion=retries_led_to_completion,
        task_outcome_counts=dict(sorted(task_outcome_counts.items())),
    )


def aggregate_experiment(
    config: ExperimentConfig, conditions: Sequence[ConditionOutcome]
) -> list[StrategyAggregate]:
    """Aggregate one experiment in the strategy order declared by its config."""

    return [aggregate_strategy(strategy, conditions) for strategy in config.strategies]
