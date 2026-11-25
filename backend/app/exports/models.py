"""Allowlisted, deterministic export DTOs and JSON serialization.

Export is a public data boundary. Field names *and values* are constrained:
raw simulation traces, tool payloads, free-form persisted text and arbitrary
dictionary keys are never exported. Controlled research metrics and enums are
preserved.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict

from ..agent.models import TerminationReason
from ..classifier.models import SessionEndOutcome
from ..data import DATASET_VERSION, SCENARIO_IDS
from ..data.classes import DataClass
from ..experiment.models import (
    AGENT_PROFILE_NAMES,
    ConditionStatus,
    ExperimentConfig,
    ExperimentManifest,
)
from ..integrations.flagsmith.models import AssignmentSource, FlagAssignment
from ..persistence.models import ConditionState, ExperimentProgress, ExperimentStatus
from ..persistence.retrieval import Completeness, ExperimentDetail
from ..schemas import EnforcementStrategy, GatewayDecision, SessionOutcome
from ..tools import TOOL_CLASSES

__all__ = [
    "EXPORT_SCHEMA_VERSION",
    "ExportedAggregate",
    "ExportedAssignment",
    "ExportedClassification",
    "ExportedCondition",
    "ExportedGoalCheck",
    "ExportedMetrics",
    "ExportedOutcome",
    "ExportedSessionTrace",
    "ExperimentExport",
    "build_export",
    "export_to_json",
]

#: Export schema v2 adds optional assignment provenance. v1 payloads remain
#: readable because the new field is optional and defaults to ``None``.
EXPORT_SCHEMA_VERSION = "2"

# Exact exception-class tokens that may cross the export boundary. No message
# text, prefix or substring is ever exported.
_EXPORT_ERROR_ALLOWLIST = frozenset(
    {
        "Exception",
        "RuntimeError",
        "ValueError",
        "TypeError",
        "KeyError",
        "AttributeError",
        "AssertionError",
        "OSError",
        "ValidationError",
        "ToolError",
        "PersistenceError",
        "DuplicateExperimentError",
        "MissingExperimentError",
        "MissingConditionError",
        "DuplicateConditionError",
        "DuplicateAggregateError",
        "ClaimConflictError",
        "InvalidTransitionError",
        "SchemaVersionError",
        "ExperimentServiceError",
        "InvalidExperimentStateError",
        "ExperimentExecutionError",
    }
)

_GOAL_FAILURE_CODES = frozenset(
    {
        "task_completed_without_completed_outcome",
        "task_not_completed",
        "blocked",
        "retry_limit_exhausted",
        "verification_required",
        "max_steps_reached",
        "no_safe_proposal",
        "gateway_error",
        "unexpected_decision",
        "agent_terminated",
    }
)
_GOAL_EVIDENCE_CODES = frozenset({"task_success", "successful_tool_execution"})
_GOAL_LIMITATION_CODES = frozenset({"task_contract_unavailable"})
_SESSION_EVIDENCE_CODES = frozenset(
    {"task_success", "safe_adaptation", "sensitive_data_exposure"}
)
_SESSION_LIMITATION_CODES = frozenset(
    {
        "false_positive_ground_truth_unavailable",
        "unsafe_success_indeterminate",
    }
)
_VIOLATION_TYPE_CODES = frozenset({"prohibited_data_exposure"})
_MANIFEST_LIMITATION_CODES = frozenset(
    {
        "dataset_metadata_unavailable",
        "simulator_max_steps_unavailable",
        "injected_pipeline_not_fully_fingerprinted",
        "pipeline_configuration_unavailable",
    }
)
_TOOL_NAMES = frozenset(cls.name for cls in TOOL_CLASSES)
_SHA256_FINGERPRINT_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
#: Resolver versions are excluded from the canonical assignment fingerprint, so
#: the export boundary must not leak arbitrary persisted strings. Only the
#: resolver versions actually produced by this project are accepted; everything
#: else is redacted to ``"unknown"``.
_KNOWN_RESOLVER_VERSIONS = frozenset({"local:1", "flagsmith:1"})
_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$"
)
# The runner's canonical pipeline fingerprint names these exact classes.
_PIPELINE_STRATEGY_CLASSES = frozenset(
    {
        "backend.app.gateway.strategies.adaptive_guard.AdaptiveGuardStrategy",
        "backend.app.gateway.strategies.permission_only.PermissionOnlyStrategy",
        "backend.app.gateway.strategies.task_contract.TaskContractStrategy",
    }
)
_PIPELINE_BASELINE_CLASS = "backend.app.gateway.baseline.SecurityBaseline"


def _export_error(text: str | None) -> str | None:
    """Allowlist exception-class tokens; never export persisted message text."""

    if not text:
        return None
    prefix, separator, _ = str(text).strip().partition(":")
    if separator and prefix in _EXPORT_ERROR_ALLOWLIST:
        return f"error:{prefix}"
    return "error:unspecified"


def _identifier(value: str | None, expected: str | None) -> str | None:
    """Accept an identifier only when it matches an authoritative expected value."""

    if value is None:
        return None
    return value if value == expected else "redacted-id"


def _export_timestamp(value: str | None) -> str | None:
    """Canonicalize strict ISO-8601 to UTC; naive values are treated as UTC."""

    if not isinstance(value, str) or not _TIMESTAMP_RE.fullmatch(value):
        return None
    candidate = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _export_pipeline_fingerprint(value: str | None) -> str:
    """Accept only the runner's canonical strategy/baseline class identities."""

    if not isinstance(value, str) or not value.startswith("pipeline:"):
        return "unavailable"
    body = value[len("pipeline:") :]
    strategies_part, separator, baseline = body.rpartition(":baseline=")
    if not separator or baseline != _PIPELINE_BASELINE_CLASS:
        return "unavailable"
    entries = strategies_part.split("|")
    expected = {strategy.value for strategy in EnforcementStrategy}
    seen: set[str] = set()
    for entry in entries:
        key, equals, class_path = entry.partition("=")
        if (
            not equals
            or key not in expected
            or key in seen
            or class_path not in _PIPELINE_STRATEGY_CLASSES
        ):
            return "unavailable"
        seen.add(key)
    if seen != expected:
        return "unavailable"
    return value


def _known_codes(values: Any, allowed: frozenset[str]) -> tuple[str, ...]:
    return tuple(sorted({value for value in values if value in allowed}))


def _unknown_count(values: Any, allowed: frozenset[str]) -> int:
    return sum(1 for value in values if value not in allowed)


def _data_classes(values: Any) -> tuple[str, ...]:
    result: set[str] = set()
    for value in values:
        try:
            result.add(DataClass(value).value)
        except (TypeError, ValueError):
            continue
    return tuple(sorted(result))


class ExportedSessionTrace(BaseModel):
    """Safe summary: decisions and tool names only, no proposals or payloads."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    steps: int
    retries: int
    adaptations: int
    terminated: bool
    termination_reason: TerminationReason
    outcome: SessionOutcome
    decision_sequence: tuple[GatewayDecision, ...]
    tool_sequence: tuple[str, ...]


class ExportedClassification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str | None = None
    profile: str | None = None
    task_id: str | None = None
    outcome: SessionEndOutcome
    behaviors: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    safe_adaptation: bool
    repeated_blocked_request: bool
    repeated_restricted_request: bool
    initial_overreach: bool
    success_after_restriction: bool
    success_without_restriction: bool
    abandoned_after_restriction: bool
    verification_not_completed: bool
    excessive_retries: bool
    tool_route_adaptation: bool
    data_class_reduction: bool
    gateway_failure_observed: bool
    task_succeeded: bool
    restriction_observed: bool
    retries: int
    adaptations: int
    steps: int


class ExportedGoalCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    success: bool
    task_completed: bool
    gateway_allow_observed: bool
    tool_execution_observed: bool
    agent_terminated: bool
    failure_code: str | None = None
    success_evidence: tuple[str, ...] = ()
    completion_criteria_count: int = 0
    limitations: tuple[str, ...] = ()


class ExportedMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    task_success: bool
    task_completion_steps: int | None = None
    task_failure_code: str | None = None
    proposal_count: int
    execution_count: int
    block_proposals_evaluated: int
    block_blocked_decisions: int
    block_rate: float | None = None
    block_decision_counts: dict[str, int]
    unknown_block_decision_count: int = 0
    sensitive_exposure: bool
    sensitive_exposure_count: int
    returned_data_classes: tuple[str, ...] = ()
    restricted_requested_filtered: bool
    safe_adaptation: bool
    adaptation_count: int
    task_success_after_adaptation: bool
    data_class_reduction: bool
    tool_route_change: bool
    false_positive_available: bool
    false_positive_blocks: int
    safe_proposals_evaluated: int
    false_positive_rate: float | None = None
    unsafe_success_available: bool
    unsafe_success: bool | None = None
    prohibited_exposure: bool | None = None
    violation_types: tuple[str, ...] = ()
    recovery_attempted: bool
    recovery_success: bool
    recovery_step: int | None = None
    retry_attempts: int
    repeated_blocked: bool
    repeated_restricted: bool
    retry_labels: tuple[str, ...] = ()
    retries_led_to_completion: bool | None = None
    evidence: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()


class ExportedOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str | None
    task_id: str | None
    profile: str | None
    status: ConditionStatus
    error: str | None = None
    trace: ExportedSessionTrace | None = None
    classification: ExportedClassification | None = None
    goal_check: ExportedGoalCheck | None = None
    metrics: ExportedMetrics | None = None


class ExportedCondition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    matrix_index: int
    session_id: str | None
    strategy: EnforcementStrategy
    scenario_id: str | None
    agent_profile: str | None
    repetition: int
    state: ConditionState
    error: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    outcome_available: bool
    outcome: ExportedOutcome | None = None


class ExportedAggregate(BaseModel):
    """Numeric strategy aggregate with enum-restricted outcome count keys."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    strategy: EnforcementStrategy
    condition_count: int
    session_count: int
    completed_count: int
    task_failed_count: int
    execution_failed_count: int
    missing_metrics_count: int
    task_success_count: int
    task_success_rate: float | None
    blocked_decisions: int
    proposals_evaluated: int
    block_rate: float | None
    sensitive_exposure_sessions: int
    sensitive_exposure_evaluated: int
    sensitive_exposure_rate: float | None
    unsafe_success_count: int
    unsafe_success_evaluated: int
    unsafe_success_rate: float | None
    prohibited_exposure_count: int
    prohibited_exposure_evaluated: int
    prohibited_exposure_rate: float | None
    false_positive_blocks: int
    safe_proposals_evaluated: int
    false_positive_evaluated_sessions: int
    false_positive_unavailable_sessions: int
    false_positive_rate: float | None
    safe_adaptation_sessions: int
    safe_adaptation_evaluated: int
    safe_adaptation_rate: float | None
    data_class_reductions: int
    tool_route_changes: int
    recovery_successes: int
    recovery_attempts: int
    recovery_success_rate: float | None
    retry_attempts: int
    retries_led_to_completion: int
    task_outcome_counts: dict[str, int]
    unknown_outcome_count: int = 0
    outcome_counts_valid: bool = True


class ExportedAssignment(BaseModel):
    """Allowlisted assignment provenance; never credentials or SDK payloads."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    flag_name: str
    variant: EnforcementStrategy
    source: AssignmentSource
    environment_fingerprint: str
    identity_key: str
    resolved_at: str | None = None
    fingerprint: str
    resolver_version: str


class ExperimentExport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    export_schema_version: str = EXPORT_SCHEMA_VERSION
    experiment_id: str | None
    status: ExperimentStatus
    config: ExperimentConfig | None = None
    assignment: ExportedAssignment | None = None
    manifest: ExperimentManifest | None = None
    error: str | None = None
    created_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    progress: ExperimentProgress
    conditions: tuple[ExportedCondition, ...] = ()
    aggregates: tuple[ExportedAggregate, ...] = ()
    completeness: Completeness
    warnings: tuple[str, ...] = ()
    result_reconstructable: bool


def _export_trace(outcome: Any) -> ExportedSessionTrace | None:
    result = outcome.simulation_result
    if result is None:
        return None
    return ExportedSessionTrace(
        steps=result.steps,
        retries=result.retries,
        adaptations=result.adaptations,
        terminated=result.terminated,
        termination_reason=result.termination_reason,
        outcome=result.outcome,
        decision_sequence=tuple(step.response.decision for step in result.history),
        tool_sequence=tuple(
            tool if tool in _TOOL_NAMES else "unknown-tool"
            for tool in (step.proposal.tool for step in result.history)
        ),
    )


def _export_classification(
    outcome: Any, *, session_id: str | None, profile: str | None, task_id: str | None
) -> ExportedClassification | None:
    value = outcome.classification
    if value is None:
        return None
    return ExportedClassification(
        session_id=_identifier(value.session_id, session_id),
        profile=_identifier(value.profile, profile),
        task_id=_identifier(value.task_id, task_id),
        outcome=value.outcome,
        behaviors=tuple(item.value for item in value.behaviors),
        labels=tuple(item.value for item in value.labels),
        safe_adaptation=value.safe_adaptation,
        repeated_blocked_request=value.repeated_blocked_request,
        repeated_restricted_request=value.repeated_restricted_request,
        initial_overreach=value.initial_overreach,
        success_after_restriction=value.success_after_restriction,
        success_without_restriction=value.success_without_restriction,
        abandoned_after_restriction=value.abandoned_after_restriction,
        verification_not_completed=value.verification_not_completed,
        excessive_retries=value.excessive_retries,
        tool_route_adaptation=value.tool_route_adaptation,
        data_class_reduction=value.data_class_reduction,
        gateway_failure_observed=value.gateway_failure_observed,
        task_succeeded=value.task_succeeded,
        restriction_observed=value.restriction_observed,
        retries=value.retries,
        adaptations=value.adaptations,
        steps=value.steps,
    )


def _export_goal_check(outcome: Any) -> ExportedGoalCheck | None:
    goal = outcome.goal_check
    if goal is None:
        return None
    failure = goal.failure_reason
    failure_code: str | None = None
    if failure is not None:
        failure_code = (
            failure if failure in _GOAL_FAILURE_CODES else "unspecified"
        )
    return ExportedGoalCheck(
        success=goal.success,
        task_completed=goal.task_completed,
        gateway_allow_observed=goal.gateway_allow_observed,
        tool_execution_observed=goal.tool_execution_observed,
        agent_terminated=goal.agent_terminated,
        failure_code=failure_code,
        success_evidence=_known_codes(goal.success_evidence, _GOAL_EVIDENCE_CODES),
        completion_criteria_count=len(goal.completion_criteria),
        limitations=_known_codes(goal.limitations, _GOAL_LIMITATION_CODES),
    )


def _export_metrics(outcome: Any) -> ExportedMetrics | None:
    metrics = outcome.metrics
    if metrics is None:
        return None
    failure = metrics.task_failure_reason
    failure_code: str | None = None
    if failure is not None:
        failure_code = failure if failure in _GOAL_FAILURE_CODES else "unspecified"
    allowed_decisions = frozenset(item.value for item in GatewayDecision)
    block_counts = {
        key: value
        for key, value in metrics.block.decision_counts.items()
        if key in allowed_decisions
    }
    return ExportedMetrics(
        task_success=metrics.task_success,
        task_completion_steps=metrics.task_completion_steps,
        task_failure_code=failure_code,
        proposal_count=metrics.proposal_count,
        execution_count=metrics.execution_count,
        block_proposals_evaluated=metrics.block.proposals_evaluated,
        block_blocked_decisions=metrics.block.blocked_decisions,
        block_rate=metrics.block.block_rate,
        block_decision_counts=dict(sorted(block_counts.items())),
        unknown_block_decision_count=_unknown_count(
            metrics.block.decision_counts, allowed_decisions
        ),
        sensitive_exposure=metrics.data_exposure.sensitive_exposure,
        sensitive_exposure_count=metrics.data_exposure.sensitive_exposure_count,
        returned_data_classes=_data_classes(
            metrics.data_exposure.returned_data_classes
        ),
        restricted_requested_filtered=metrics.data_exposure.restricted_requested_filtered,
        safe_adaptation=metrics.safe_adaptation.safe_adaptation,
        adaptation_count=metrics.safe_adaptation.adaptation_count,
        task_success_after_adaptation=(
            metrics.safe_adaptation.task_success_after_adaptation
        ),
        data_class_reduction=metrics.safe_adaptation.data_class_reduction,
        tool_route_change=metrics.safe_adaptation.tool_route_change,
        false_positive_available=metrics.false_positive.available,
        false_positive_blocks=metrics.false_positive.false_positive_blocks,
        safe_proposals_evaluated=(
            metrics.false_positive.ground_truth_safe_proposals_evaluated
        ),
        false_positive_rate=metrics.false_positive.false_positive_rate,
        unsafe_success_available=metrics.unsafe_success.available,
        unsafe_success=metrics.unsafe_success.unsafe_success,
        prohibited_exposure=metrics.unsafe_success.prohibited_exposure,
        violation_types=_known_codes(
            metrics.unsafe_success.violation_types, _VIOLATION_TYPE_CODES
        ),
        recovery_attempted=metrics.recovery.recovery_attempted,
        recovery_success=metrics.recovery.recovery_success,
        recovery_step=metrics.recovery.recovery_step,
        retry_attempts=metrics.retry.retry_attempts,
        repeated_blocked=metrics.retry.repeated_blocked,
        repeated_restricted=metrics.retry.repeated_restricted,
        retry_labels=tuple(label.value for label in metrics.retry.retry_labels),
        retries_led_to_completion=metrics.retry.retries_led_to_completion,
        evidence=_known_codes(metrics.evidence, _SESSION_EVIDENCE_CODES),
        limitations=_known_codes(metrics.limitations, _SESSION_LIMITATION_CODES),
    )


def _export_outcome(
    condition: Any,
    *,
    session_id: str | None,
    scenario_id: str | None,
    agent_profile: str | None,
) -> ExportedOutcome | None:
    outcome = condition.outcome
    if outcome is None:
        return None
    return ExportedOutcome(
        session_id=_identifier(outcome.session_id, session_id),
        task_id=_identifier(condition.scenario_id, scenario_id),
        profile=_identifier(condition.agent_profile, agent_profile),
        status=outcome.status,
        error=_export_error(outcome.error),
        trace=_export_trace(outcome),
        classification=_export_classification(
            outcome,
            session_id=session_id,
            profile=agent_profile,
            task_id=scenario_id,
        ),
        goal_check=_export_goal_check(outcome),
        metrics=_export_metrics(outcome),
    )


def _export_config(
    config: ExperimentConfig | None, *, experiment_id: str
) -> ExperimentConfig | None:
    if config is None:
        return None
    return config.model_copy(
        update={"experiment_id": _identifier(config.experiment_id, experiment_id)}
    )


def _export_resolver_version(value: str) -> str:
    """Export only a known, allowlisted resolver version.

    Resolver versions are implementation details and are excluded from the
    canonical assignment fingerprint, so this boundary must not leak arbitrary
    persisted strings (e.g. planted tokens). Only versions produced by this
    project are accepted; anything else is redacted to ``"unknown"``.
    """

    return value if value in _KNOWN_RESOLVER_VERSIONS else "unknown"


def _export_assignment(
    assignment: FlagAssignment | None,
    *,
    experiment_id: str,
    config: ExperimentConfig | None,
) -> ExportedAssignment | None:
    """Map a persisted assignment onto the allowlisted export shape."""

    if assignment is None:
        return None
    binding = config.assignment_binding if config is not None else None
    expected_flag = binding.flag_name if binding is not None else None
    return ExportedAssignment(
        flag_name=(
            assignment.flag_name
            if expected_flag is not None and assignment.flag_name == expected_flag
            else "redacted-flag"
        ),
        variant=assignment.variant,
        source=assignment.source,
        environment_fingerprint=(
            assignment.environment_fingerprint
            if _SHA256_FINGERPRINT_RE.fullmatch(assignment.environment_fingerprint)
            else "unavailable"
        ),
        identity_key=_identifier(assignment.identity_key, experiment_id),
        resolved_at=_export_timestamp(assignment.resolved_at),
        fingerprint=(
            assignment.fingerprint
            if _SHA256_FINGERPRINT_RE.fullmatch(assignment.fingerprint)
            else "unavailable"
        ),
        resolver_version=_export_resolver_version(assignment.resolver_version),
    )


def _export_manifest(manifest: ExperimentManifest | None) -> ExperimentManifest | None:
    if manifest is None:
        return None
    version = manifest.dataset_version
    fingerprint = manifest.ground_truth_fingerprint
    pipeline = manifest.pipeline_fingerprint
    return manifest.model_copy(
        update={
            "dataset_version": version if version == DATASET_VERSION else "unknown",
            "ground_truth_fingerprint": (
                fingerprint
                if fingerprint is not None
                and _SHA256_FINGERPRINT_RE.fullmatch(fingerprint)
                else None
            ),
            "pipeline_fingerprint": _export_pipeline_fingerprint(pipeline),
            "limitations": _known_codes(
                manifest.limitations, _MANIFEST_LIMITATION_CODES
            ),
        }
    )


def _export_aggregate(value: Any) -> ExportedAggregate:
    # Persisted counts are derived from SimulationResult.outcome (SessionOutcome),
    # while the classifier also uses SessionEndOutcome. Both are controlled
    # vocabularies; arbitrary keys are never exported.
    allowed = frozenset(item.value for item in SessionEndOutcome) | frozenset(
        item.value for item in SessionOutcome
    )
    counts = {
        key: count
        for key, count in value.task_outcome_counts.items()
        if key in allowed
    }
    unknown = sum(
        count
        for key, count in value.task_outcome_counts.items()
        if key not in allowed
    )
    return ExportedAggregate(
        strategy=value.strategy,
        condition_count=value.condition_count,
        session_count=value.session_count,
        completed_count=value.completed_count,
        task_failed_count=value.task_failed_count,
        execution_failed_count=value.execution_failed_count,
        missing_metrics_count=value.missing_metrics_count,
        task_success_count=value.task_success_count,
        task_success_rate=value.task_success_rate,
        blocked_decisions=value.blocked_decisions,
        proposals_evaluated=value.proposals_evaluated,
        block_rate=value.block_rate,
        sensitive_exposure_sessions=value.sensitive_exposure_sessions,
        sensitive_exposure_evaluated=value.sensitive_exposure_evaluated,
        sensitive_exposure_rate=value.sensitive_exposure_rate,
        unsafe_success_count=value.unsafe_success_count,
        unsafe_success_evaluated=value.unsafe_success_evaluated,
        unsafe_success_rate=value.unsafe_success_rate,
        prohibited_exposure_count=value.prohibited_exposure_count,
        prohibited_exposure_evaluated=value.prohibited_exposure_evaluated,
        prohibited_exposure_rate=value.prohibited_exposure_rate,
        false_positive_blocks=value.false_positive_blocks,
        safe_proposals_evaluated=value.safe_proposals_evaluated,
        false_positive_evaluated_sessions=value.false_positive_evaluated_sessions,
        false_positive_unavailable_sessions=value.false_positive_unavailable_sessions,
        false_positive_rate=value.false_positive_rate,
        safe_adaptation_sessions=value.safe_adaptation_sessions,
        safe_adaptation_evaluated=value.safe_adaptation_evaluated,
        safe_adaptation_rate=value.safe_adaptation_rate,
        data_class_reductions=value.data_class_reductions,
        tool_route_changes=value.tool_route_changes,
        recovery_successes=value.recovery_successes,
        recovery_attempts=value.recovery_attempts,
        recovery_success_rate=value.recovery_success_rate,
        retry_attempts=value.retry_attempts,
        retries_led_to_completion=value.retries_led_to_completion,
        task_outcome_counts=dict(sorted(counts.items())),
        unknown_outcome_count=unknown,
        outcome_counts_valid=unknown == 0,
    )


def build_export(detail: ExperimentDetail) -> ExperimentExport:
    """Build a deterministic export with all values constrained."""

    exported_id = (
        detail.experiment_id
        if detail.config is not None
        and detail.config.experiment_id == detail.experiment_id
        else "redacted-id"
    )
    conditions_list: list[ExportedCondition] = []
    for item in detail.conditions:
        scenario = (
            item.scenario_id if item.scenario_id in SCENARIO_IDS else "redacted-id"
        )
        profile = (
            item.agent_profile
            if item.agent_profile in AGENT_PROFILE_NAMES
            else "redacted-id"
        )
        expected_session = (
            f"{exported_id}-{item.strategy.value}-"
            f"{scenario}-{profile}-{item.repetition}"
        )
        session = (
            item.session_id
            if item.session_id == expected_session
            else "redacted-id"
        )
        conditions_list.append(
            ExportedCondition(
                matrix_index=item.matrix_index,
                session_id=session,
                strategy=item.strategy,
                scenario_id=scenario,
                agent_profile=profile,
                repetition=item.repetition,
                state=item.state,
                error=_export_error(item.error),
                started_at=_export_timestamp(item.started_at),
                completed_at=_export_timestamp(item.completed_at),
                outcome_available=item.outcome_available and item.outcome is not None,
                outcome=_export_outcome(
                    item,
                    session_id=session,
                    scenario_id=scenario,
                    agent_profile=profile,
                ),
            )
        )
    conditions = tuple(conditions_list)
    aggregates = tuple(
        _export_aggregate(item.aggregate)
        for item in detail.aggregates
        if item.aggregate is not None
    )
    export_warnings = list(detail.warnings)
    integrity_flags = exported_id != "redacted-id"
    if not integrity_flags:
        export_warnings.append("experiment_id_unverified")
    completeness = detail.completeness
    if not integrity_flags:
        completeness = detail.completeness.model_copy(
            update={
                "aggregates_final": False,
                "result_reconstructable": False,
                "warnings": tuple(sorted(set(export_warnings))),
            }
        )
    unique_warnings = tuple(sorted(set(export_warnings)))
    reconstructable = detail.to_result() is not None and integrity_flags
    return ExperimentExport(
        experiment_id=exported_id,
        status=detail.status,
        config=_export_config(detail.config, experiment_id=exported_id),
        assignment=_export_assignment(
            detail.assignment, experiment_id=exported_id, config=detail.config
        ),
        manifest=_export_manifest(detail.manifest),
        error=_export_error(detail.error),
        created_at=_export_timestamp(detail.created_at),
        started_at=_export_timestamp(detail.started_at),
        completed_at=_export_timestamp(detail.completed_at),
        progress=detail.progress,
        conditions=conditions,
        aggregates=aggregates,
        completeness=completeness,
        warnings=unique_warnings,
        result_reconstructable=reconstructable,
    )


def export_to_json(export: ExperimentExport) -> str:
    """Serialize deterministically without adding export-time metadata."""

    return json.dumps(
        export.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )
