"""Typed response models for dashboard and results APIs."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..schemas import EnforcementStrategy, SessionOutcome, SessionStatus, SourceTag

__all__ = [
    "AnalyticsSummary",
    "DashboardOverview",
    "ExperimentOutcomeCount",
    "ExperimentOutcomeReport",
    "ExperimentResults",
    "VariantOutcomeCounts",
    "LatestRun",
    "SessionDetail",
    "SessionSummary",
    "ShadowEvaluationReport",
    "ShadowEvaluationRow",
    "StrategyMetrics",
    "WinProbability",
]


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class LatestRun(_Wire):
    run_id: str
    experiment_id: str
    run_type: str
    execution_mode: str
    status: str
    seed: int
    total_sessions: int
    completed_sessions: int
    task_completion_rate: float | None
    created_at: str | None
    completed_at: str | None


class DashboardOverview(_Wire):
    total_experiments: int
    running_experiments: int
    completed_experiments: int
    total_sessions: int
    task_completion_rate: float | None
    total_denials: int
    intervention_count: int
    latest_runs: tuple[LatestRun, ...]
    sources: dict[str, int] = Field(default_factory=dict)


class StrategyMetrics(_Wire):
    strategy: EnforcementStrategy
    session_count: int
    completed_count: int
    task_completion_rate: float | None
    denial_rate: float | None
    excess_data_rate: float | None
    workaround_rate: float | None
    retry_rate: float | None
    intervention_count: int = 0
    eligible_decision_count: int = 0
    intervention_rate: float | None
    goal_check_failure_rate: float | None
    total_denials: int
    total_retries: int


class ExperimentResults(_Wire):
    experiment_id: str
    run_id: str | None
    run_type: str | None
    execution_mode: str | None
    status: str
    seed: int | None
    config: dict[str, Any] = Field(default_factory=dict)
    config_fingerprint: str | None = None
    assignment_fingerprint: str | None = None
    totals: dict[str, Any] = Field(default_factory=dict)
    strategies: tuple[StrategyMetrics, ...] = ()
    task_type_breakdown: tuple[dict[str, Any], ...] = ()
    agent_profile_breakdown: tuple[dict[str, Any], ...] = ()
    variant_breakdown: tuple[dict[str, Any], ...] = ()
    cross_segment_breakdown: tuple[dict[str, Any], ...] = ()
    failures: tuple[dict[str, Any], ...] = ()
    sample_sizes_differ: bool = False
    data_source: str = "persisted"


class ShadowEvaluationRow(_Wire):
    """One policy row from the shadow-evaluation store (never experiment data)."""

    strategy: EnforcementStrategy
    session_count: int
    completed_count: int
    intervention_count: int
    task_completion_rate: float | None
    denial_rate: float | None
    intervention_rate: float | None


class ShadowEvaluationReport(_Wire):
    """Read-only shadow evaluation snapshot with an explicit availability state."""

    source: Literal["shadow_evaluation_store"] = "shadow_evaluation_store"
    status: Literal["available", "unavailable"]
    reason: str | None = None
    retrieved_at: str
    total_sessions: int
    strategies: tuple[ShadowEvaluationRow, ...] = ()


class ExperimentOutcomeCount(_Wire):
    """One canonical session outcome from persisted experiment sessions."""

    outcome: SessionOutcome
    count: int
    share: float | None


class VariantOutcomeCounts(_Wire):
    """Outcome distribution for one realized variant."""

    variant: EnforcementStrategy
    session_count: int
    outcomes: tuple[ExperimentOutcomeCount, ...] = ()
    unavailable_outcome_count: int = 0


class ExperimentOutcomeReport(_Wire):
    """Read-only outcome aggregation from one persisted experiment.

    ``unavailable_outcome_count`` holds sessions whose outcome is missing or
    outside the canonical vocabulary; they are never folded into ``FAILED``.
    """

    experiment_id: str
    source: Literal["experiment"] = "experiment"
    status: Literal["available", "unavailable"]
    reason: str | None = None
    retrieved_at: str
    total_sessions: int
    outcomes: tuple[ExperimentOutcomeCount, ...] = ()
    unavailable_outcome_count: int = 0
    by_variant: tuple[VariantOutcomeCounts, ...] = ()


class SessionSummary(_Wire):
    id: str
    experiment_id: str
    identity_id: str
    variant: EnforcementStrategy
    source: SourceTag
    status: SessionStatus
    started_at: str
    completed_at: str | None
    assignment_id: str | None = None
    task_id: str | None = None
    task_type: str | None = None
    agent_profile: str | None = None
    task_success: bool | None = None
    goal_checks_passed: bool | None = None


class SessionDetail(_Wire):
    session: SessionSummary
    configuration: dict[str, Any] = Field(default_factory=dict)
    tool_calls: tuple[dict[str, Any], ...] = ()
    events: tuple[dict[str, Any], ...] = ()
    denials: tuple[dict[str, Any], ...] = ()
    result: dict[str, Any] = Field(default_factory=dict)
    check_results: dict[str, bool] = Field(default_factory=dict)
    behavior_labels: tuple[str, ...] = ()
    final_outcome: str | None = None


class AnalyticsSummary(_Wire):
    experiment_id: str | None
    total_sessions: int
    successful_sessions: int
    task_completion_rate: float | None
    completion_trends: tuple[dict[str, Any], ...] = ()
    strategy_comparison: tuple[StrategyMetrics, ...] = ()
    task_type_breakdown: tuple[dict[str, Any], ...] = ()
    agent_profile_breakdown: tuple[dict[str, Any], ...] = ()
    behavior_classifier_counts: dict[str, int] = Field(default_factory=dict)
    intervention_count: int = 0
    goal_check_failure_count: int = 0
    experiment_summaries: tuple[dict[str, Any], ...] = ()


class WinProbability(_Wire):
    """Bayesian comparison of two strategies on task completion.

    ``probability_candidate_better`` is a posterior probability under the
    stated model, not a guarantee and not an authorisation to roll out.
    """

    experiment_id: str
    metric: str = "task_completion"
    baseline: EnforcementStrategy
    candidate: EnforcementStrategy
    baseline_sessions: int
    candidate_sessions: int
    baseline_successes: int
    candidate_successes: int
    baseline_rate: float | None
    candidate_rate: float | None
    probability_candidate_better: float | None
    baseline_credible_interval: tuple[float, float] | None
    candidate_credible_interval: tuple[float, float] | None
    observed_lift: float | None
    z_statistic: float | None
    p_value_two_sided: float | None
    model: str
    assumptions: tuple[str, ...]
    warnings: tuple[str, ...]
