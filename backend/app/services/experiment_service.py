"""Experiment lifecycle orchestration over the runner and persistence layer.

Persistence limitations (intentional for this milestone):

* Aggregates are stored one strategy at a time. A persistence failure partway
  through aggregate storage can leave partial aggregate rows. Such rows must
  not be presented as final results unless the experiment status is
  ``COMPLETED``; Task 13.3 retrieval must check status and expose completeness.
* A full ``ConditionOutcome`` for an execution-failed condition is returned to
  the caller, but ``ExperimentRepository.fail_condition()`` persists only the
  condition state and sanitized error, not the full outcome JSON. A complete
  ``ExperimentResult`` therefore cannot always be reconstructed from persisted
  records when execution failures occurred. This is not a task-failure versus
  execution-failure semantic defect.
* Failure marking is best-effort: if the persistence backend is unavailable,
  ``mark_experiment_failed()`` can itself fail and the experiment may remain
  ``RUNNING``. Startup reconciliation is deferred to a later task.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from pydantic import BaseModel, ValidationError

from ..experiment.models import (
    ConditionOutcome,
    ConditionStatus,
    ExperimentConfig,
    ExperimentManifest,
    ExperimentResult,
    PreparedExperiment,
    StrategyAggregate,
)
from ..experiment.runner import ExperimentRunner
from ..exports import ExperimentExport, build_export, export_to_json
from ..integrations.flagsmith import (
    AssignmentRequest,
    AssignmentResolutionError,
    AssignmentResolver,
    InvalidAssignmentError,
)
from ..integrations.flagsmith.models import (
    FlagAssignment,
    compute_environment_fingerprint,
)
from ..schemas import EnforcementStrategy, ExperimentMode
from ..persistence.models import (
    ConditionState,
    ExperimentProgress,
    ExperimentRecord,
    ExperimentStatus,
)
from ..reconciliation import (
    FindingSeverity,
    ReconciliationFinding,
    ReconciliationReport,
)
from ..persistence.retrieval import (
    AggregateRetrieval,
    Completeness,
    ConditionRetrieval,
    ExperimentDetail,
)
from ..persistence.repository import (
    ClaimConflictError,
    DuplicateAssignmentError,
    ExperimentRepository,
    InvalidTransitionError,
)

__all__ = [
    "ExperimentExecutionError",
    "ExperimentService",
    "ExperimentServiceError",
    "InvalidExperimentStateError",
]


class ExperimentServiceError(Exception):
    """Base class for service-level failures."""


class InvalidExperimentStateError(ExperimentServiceError):
    """The stored experiment is not eligible for the requested operation."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)


class ExperimentExecutionError(ExperimentServiceError):
    """Execution, persistence or aggregation failed during a run.

    The original exception is retained as ``__cause__``; the message is a
    bounded, normalized description that never includes raw result payloads.
    """

    def __init__(self, detail: str) -> None:
        super().__init__(detail)


T = TypeVar("T")
ModelT = TypeVar("ModelT", bound=BaseModel)

# Stable warning codes from retrieval mapped to reconciliation semantics.
# Values: (severity, blocks_reconstruction, blocks_aggregate_finality, message)
_WARNING_RULES: dict[str, tuple[FindingSeverity, bool, bool, str]] = {
    "config_unavailable": (
        FindingSeverity.ERROR, True, True, "persisted configuration is unavailable"
    ),
    "invalid_config_json": (
        FindingSeverity.ERROR, True, True, "persisted configuration JSON is invalid"
    ),
    "manifest_unavailable": (
        FindingSeverity.ERROR, True, True, "persisted manifest is unavailable"
    ),
    "invalid_manifest_json": (
        FindingSeverity.ERROR, True, True, "persisted manifest JSON is invalid"
    ),
    "strategy_selection_mismatch": (
        FindingSeverity.ERROR, True, True, "manifest and config strategies disagree"
    ),
    "matrix_not_persisted": (
        FindingSeverity.INFO, True, True, "planned matrix has not been persisted"
    ),
    "matrix_size_mismatch": (
        FindingSeverity.ERROR, True, True, "persisted condition count is inconsistent"
    ),
    "duplicate_condition_identity": (
        FindingSeverity.ERROR, True, True, "duplicate condition identity detected"
    ),
    "experiment_not_started": (
        FindingSeverity.INFO, False, False, "experiment has not started"
    ),
    "execution_incomplete": (
        FindingSeverity.INFO, True, False, "experiment execution is incomplete"
    ),
    "experiment_failed": (
        FindingSeverity.INFO, True, False, "experiment lifecycle ended in failure"
    ),
    "execution_failed_outcome_unavailable": (
        FindingSeverity.INFO, True, False,
        "execution-failed condition has no full outcome (intentional limitation)",
    ),
    "condition_outcome_unavailable": (
        FindingSeverity.INFO, True, False, "one or more condition outcomes are unavailable"
    ),
    "invalid_condition_outcome_json": (
        FindingSeverity.ERROR, True, True, "condition outcome JSON is invalid"
    ),
    "condition_outcome_identity_mismatch": (
        FindingSeverity.ERROR, True, True, "condition outcome identity contradicts its row"
    ),
    "condition_outcome_state_mismatch": (
        FindingSeverity.ERROR, True, True, "condition outcome status contradicts its state"
    ),
    "aggregates_missing": (
        FindingSeverity.WARNING, True, True, "one or more strategy aggregates are missing"
    ),
    "unexpected_aggregates": (
        FindingSeverity.ERROR, True, True, "unexpected strategy aggregate detected"
    ),
    "duplicate_aggregate_strategy": (
        FindingSeverity.ERROR, True, True, "duplicate strategy aggregate detected"
    ),
    "invalid_aggregate_json": (
        FindingSeverity.ERROR, True, True, "aggregate JSON is invalid"
    ),
    "aggregates_not_final": (
        FindingSeverity.WARNING, True, True, "aggregates are not final for this lifecycle state"
    ),
    "completed_with_nonterminal_conditions": (
        FindingSeverity.ERROR, True, True,
        "COMPLETED experiment has nonterminal conditions",
    ),
    "assignment_binding_missing": (
        FindingSeverity.ERROR, True, True,
        "flagsmith-assigned experiment has no persisted assignment binding",
    ),
    "assignment_missing": (
        FindingSeverity.ERROR, True, True,
        "flagsmith-assigned experiment has no persisted assignment",
    ),
    "invalid_assignment_json": (
        FindingSeverity.ERROR, True, True, "persisted assignment JSON is invalid"
    ),
    "assignment_flag_mismatch": (
        FindingSeverity.ERROR, True, True,
        "assignment flag does not match the experiment binding",
    ),
    "assignment_environment_mismatch": (
        FindingSeverity.ERROR, True, True,
        "assignment environment does not match the experiment binding",
    ),
    "assignment_identity_mismatch": (
        FindingSeverity.ERROR, True, True,
        "assignment identity does not match the experiment",
    ),
    "assignment_strategy_mismatch": (
        FindingSeverity.ERROR, True, True,
        "assigned strategy is not permitted by the experiment configuration",
    ),
    "condition_strategy_mismatch": (
        FindingSeverity.ERROR, True, True,
        "a persisted condition used a strategy outside the effective configuration",
    ),
    "unexpected_assignment": (
        FindingSeverity.WARNING, False, False,
        "controlled experiment carries an unexpected assignment",
    ),
}

# Assignment findings only block reconstruction for assignment-driven
# experiments; a stray assignment on a controlled experiment is reported but
# never used for execution or reconstruction.
_ASSIGNMENT_INTEGRITY_CODES = frozenset(
    {
        "assignment_binding_missing",
        "assignment_missing",
        "invalid_assignment_json",
        "assignment_flag_mismatch",
        "assignment_environment_mismatch",
        "assignment_identity_mismatch",
        "assignment_strategy_mismatch",
    }
)


def _describe_error(error: BaseException) -> str:
    """Build a bounded, single-line description without payload values."""

    message = " ".join(str(error).split())[:1000] or "unknown error"
    return f"{type(error).__name__}: {message}"


class ExperimentService:
    """Create and execute persisted experiments using explicit dependencies."""

    def __init__(
        self,
        runner: ExperimentRunner,
        repository: ExperimentRepository,
        resolver: AssignmentResolver | None = None,
    ) -> None:
        self._runner = runner
        self._repository = repository
        self._resolver = resolver

    @property
    def runner(self) -> ExperimentRunner:
        return self._runner

    @property
    def repository(self) -> ExperimentRepository:
        return self._repository

    @property
    def resolver(self) -> AssignmentResolver | None:
        return self._resolver

    def create_experiment(
        self, config: ExperimentConfig | Mapping[str, Any]
    ) -> ExperimentRecord:
        """Validate and persist a new experiment without executing it."""

        validated = (
            config
            if isinstance(config, ExperimentConfig)
            else ExperimentConfig.model_validate(config)
        )
        return self._repository.create_experiment(validated)

    def get_experiment(self, experiment_id: str) -> ExperimentRecord:
        """Return the raw persisted experiment record (existing API)."""

        return self._repository.get_experiment(experiment_id)

    def get_experiment_progress(self, experiment_id: str) -> ExperimentProgress:
        """Return persisted progress counters without loading result payloads."""

        return self._repository.get_progress(experiment_id)

    def get_experiment_detail(self, experiment_id: str) -> ExperimentDetail:
        """Return a complete read-only view of persisted database truth."""

        record, condition_records, aggregate_records = (
            self._repository.get_experiment_snapshot(experiment_id)
        )
        warnings: list[str] = []

        config = self._load_for_retrieval(
            record.config_json, ExperimentConfig, warnings, "config"
        )
        config_valid = config is not None
        if not config_valid:
            warnings.append("config_unavailable")

        manifest: ExperimentManifest | None = None
        if record.manifest_json is None:
            warnings.append("manifest_unavailable")
        else:
            manifest = self._load_for_retrieval(
                record.manifest_json, ExperimentManifest, warnings, "manifest"
            )
        manifest_valid = manifest is not None

        # Assignment provenance is read from the persisted authoritative
        # snapshot only. Retrieval never resolves or re-evaluates flags.
        assignment: FlagAssignment | None = None
        assignment_json = record.assignment_json
        assignment_present = assignment_json is not None
        if assignment_json is not None:
            assignment = self._load_for_retrieval(
                assignment_json, FlagAssignment, warnings, "assignment"
            )
        assignment_consistent = True
        execution_strategies: list[EnforcementStrategy] = (
            list(config.strategies) if config_valid else []
        )
        if config_valid and config.mode is ExperimentMode.FLAGSMITH_ASSIGNED:
            execution_strategies = []
            binding = config.assignment_binding
            assignment_required = (
                record.status
                in (ExperimentStatus.RUNNING, ExperimentStatus.COMPLETED)
                or record.started_at is not None
            )
            if binding is None:
                assignment_consistent = False
                warnings.append("assignment_binding_missing")
            elif not assignment_present:
                if assignment_required:
                    assignment_consistent = False
                    warnings.append("assignment_missing")
            elif assignment is None:
                # ``_load_for_retrieval`` already reported invalid_assignment_json.
                assignment_consistent = False
            else:
                if assignment.flag_name != binding.flag_name:
                    assignment_consistent = False
                    warnings.append("assignment_flag_mismatch")
                if assignment.environment_fingerprint != (
                    compute_environment_fingerprint(binding.environment_ref)
                ):
                    assignment_consistent = False
                    warnings.append("assignment_environment_mismatch")
                if assignment.identity_key != record.experiment_id:
                    assignment_consistent = False
                    warnings.append("assignment_identity_mismatch")
                if assignment.variant not in config.strategies:
                    assignment_consistent = False
                    warnings.append("assignment_strategy_mismatch")
                if assignment_consistent:
                    execution_strategies = [assignment.variant]
        elif config_valid and assignment_present:
            # Controlled experiments ignore assignments; a persisted one is
            # reported as an integrity anomaly and never affects execution.
            warnings.append("unexpected_assignment")

        conditions: list[ConditionRetrieval] = []
        outcome_identity_valid = True
        outcome_state_valid = True
        seen_indices: set[int] = set()
        seen_sessions: set[str] = set()
        duplicate_condition_identity = False
        for item in condition_records:
            if item.matrix_index in seen_indices or item.session_id in seen_sessions:
                duplicate_condition_identity = True
            seen_indices.add(item.matrix_index)
            seen_sessions.add(item.session_id)

            outcome: ConditionOutcome | None = None
            if item.outcome_json is None:
                if item.state is ConditionState.EXECUTION_FAILED:
                    warnings.append("execution_failed_outcome_unavailable")
            else:
                candidate = self._load_for_retrieval(
                    item.outcome_json, ConditionOutcome, warnings, "condition_outcome"
                )
                if candidate is not None:
                    if not self._outcome_matches_condition(candidate, item):
                        outcome_identity_valid = False
                        warnings.append("condition_outcome_identity_mismatch")
                    elif not self._outcome_state_compatible(candidate, item.state):
                        outcome_state_valid = False
                        warnings.append("condition_outcome_state_mismatch")
                    else:
                        outcome = candidate
            conditions.append(
                ConditionRetrieval(
                    matrix_index=item.matrix_index,
                    session_id=item.session_id,
                    strategy=item.strategy,
                    scenario_id=item.scenario_id,
                    agent_profile=item.agent_profile,
                    repetition=item.repetition,
                    state=item.state,
                    error=item.error,
                    started_at=item.started_at,
                    completed_at=item.completed_at,
                    outcome=outcome,
                    outcome_available=outcome is not None,
                )
            )
        if duplicate_condition_identity:
            warnings.append("duplicate_condition_identity")
        condition_strategy_consistent = True
        if (
            config_valid
            and execution_strategies
            and any(
                item.strategy not in execution_strategies for item in conditions
            )
        ):
            warnings.append("condition_strategy_mismatch")
            condition_strategy_consistent = False

        persisted_aggregates: list[AggregateRetrieval] = []
        seen_aggregate_strategies: set[EnforcementStrategy] = set()
        duplicate_aggregate_strategy = False
        for item in aggregate_records:
            aggregate = self._load_for_retrieval(
                item.aggregate_json, StrategyAggregate, warnings, "aggregate"
            )
            if item.strategy in seen_aggregate_strategies:
                duplicate_aggregate_strategy = True
            seen_aggregate_strategies.add(item.strategy)
            persisted_aggregates.append(
                AggregateRetrieval(
                    strategy=item.strategy,
                    computed_at=item.computed_at,
                    aggregate=aggregate,
                    aggregate_available=aggregate is not None,
                )
            )

        expected_strategies = list(execution_strategies)
        by_strategy = {item.strategy: item for item in persisted_aggregates}
        aggregates_missing = [s for s in expected_strategies if s not in by_strategy]
        unexpected = [item for s, item in by_strategy.items() if s not in expected_strategies]
        # Canonical reconstruction order comes from the effective configuration.
        aggregates = [by_strategy[s] for s in expected_strategies if s in by_strategy]
        aggregates.extend(sorted(unexpected, key=lambda item: item.strategy.value))
        if aggregates_missing:
            warnings.append("aggregates_missing")
        if unexpected:
            warnings.append("unexpected_aggregates")
        if duplicate_aggregate_strategy:
            warnings.append("duplicate_aggregate_strategy")

        expected_conditions = (
            len(execution_strategies)
            * len(config.scenario_ids)
            * len(config.agent_profile_names)
            * config.repetitions
            if config_valid
            else 0
        )
        matrix_complete = (
            config_valid
            and not duplicate_condition_identity
            and len(conditions) == expected_conditions
        )
        if config_valid:
            if not conditions and record.status is ExperimentStatus.CREATED:
                warnings.append("matrix_not_persisted")
            elif len(conditions) != expected_conditions:
                warnings.append("matrix_size_mismatch")

        strategy_consistent = (
            config_valid
            and manifest_valid
            and tuple(manifest.strategies if manifest else ())
            == tuple(strategy.value for strategy in execution_strategies)
        )
        if config_valid and manifest_valid and not strategy_consistent:
            warnings.append("strategy_selection_mismatch")

        if record.status is ExperimentStatus.CREATED:
            warnings.append("experiment_not_started")
        elif record.status is ExperimentStatus.RUNNING:
            warnings.append("execution_incomplete")
        elif record.status is ExperimentStatus.FAILED:
            warnings.append("experiment_failed")

        execution_terminal = record.status in (
            ExperimentStatus.COMPLETED,
            ExperimentStatus.FAILED,
        )
        all_conditions_terminal = bool(conditions) and all(
            item.state in (ConditionState.COMPLETED, ConditionState.EXECUTION_FAILED)
            for item in conditions
        )
        if record.status is ExperimentStatus.COMPLETED and not all_conditions_terminal:
            warnings.append("completed_with_nonterminal_conditions")
        all_outcomes_available = bool(conditions) and all(
            item.outcome_available for item in conditions
        )
        if conditions and not all_outcomes_available:
            warnings.append("condition_outcome_unavailable")
        aggregates_present = bool(persisted_aggregates)
        if aggregates_present and record.status is not ExperimentStatus.COMPLETED:
            warnings.append("aggregates_not_final")

        integrity_valid = (
            config_valid
            and manifest_valid
            and strategy_consistent
            and matrix_complete
            and outcome_identity_valid
            and outcome_state_valid
            and not duplicate_aggregate_strategy
            and bool(expected_strategies)
            and assignment_consistent
            and condition_strategy_consistent
        )
        aggregates_final = (
            integrity_valid
            and record.status is ExperimentStatus.COMPLETED
            and all_conditions_terminal
            and not aggregates_missing
            and not unexpected
            and all(item.aggregate_available for item in persisted_aggregates)
        )
        result_reconstructable = (
            aggregates_final and all_outcomes_available
        )

        unique_warnings = tuple(sorted(set(warnings)))
        completeness = Completeness(
            status=record.status,
            execution_terminal=execution_terminal,
            all_conditions_terminal=all_conditions_terminal,
            all_condition_outcomes_reconstructable=all_outcomes_available,
            aggregates_present=aggregates_present,
            aggregate_count=len(persisted_aggregates),
            expected_aggregate_count=len(expected_strategies),
            aggregates_final=aggregates_final,
            result_reconstructable=result_reconstructable,
            warnings=unique_warnings,
        )
        return ExperimentDetail(
            experiment_id=record.experiment_id,
            status=record.status,
            config=config,
            assignment=assignment,
            manifest=manifest,
            error=record.error,
            created_at=record.created_at,
            started_at=record.started_at,
            completed_at=record.completed_at,
            progress=record.progress,
            conditions=tuple(conditions),
            aggregates=tuple(aggregates),
            completeness=completeness,
            warnings=unique_warnings,
        )

    def export_experiment(self, experiment_id: str) -> ExperimentExport:
        """Return a deterministic, redacted export of persisted truth."""

        return build_export(self.get_experiment_detail(experiment_id))

    def export_experiment_json(self, experiment_id: str) -> str:
        """Serialize the export deterministically (no export-time metadata)."""

        return export_to_json(self.export_experiment(experiment_id))

    def reconcile_experiment(self, experiment_id: str) -> ReconciliationReport:
        """Return deterministic, read-only reconciliation findings.

        Rules are derived from the already validated retrieval detail; this
        method performs no writes, no simulation and no lifecycle transitions.
        """

        detail = self.get_experiment_detail(experiment_id)
        flagsmith_mode = (
            detail.config is not None
            and detail.config.mode is ExperimentMode.FLAGSMITH_ASSIGNED
        )
        findings: list[ReconciliationFinding] = []
        for code in detail.warnings:
            rule = _WARNING_RULES.get(code)
            if rule is None:
                continue
            severity, blocks_result, blocks_aggregates, message = rule
            if code in _ASSIGNMENT_INTEGRITY_CODES and not flagsmith_mode:
                # A stray assignment never affects controlled execution or
                # reconstruction; report it without blocking either.
                severity = FindingSeverity.WARNING
                blocks_result = False
                blocks_aggregates = False
            if detail.status is not ExperimentStatus.COMPLETED and code in (
                "aggregates_missing",
                "aggregates_not_final",
            ):
                severity = FindingSeverity.INFO
            if (
                detail.status is ExperimentStatus.CREATED
                and code == "manifest_unavailable"
            ):
                severity = FindingSeverity.INFO
            findings.append(
                ReconciliationFinding(
                    code=code,
                    severity=severity,
                    entity=detail.experiment_id,
                    message=message,
                    blocks_reconstruction=blocks_result,
                    blocks_aggregate_finality=blocks_aggregates,
                )
            )

        conditions = detail.conditions
        if (
            detail.status is ExperimentStatus.RUNNING
            and conditions
            and detail.completeness.all_conditions_terminal
        ):
            findings.append(
                ReconciliationFinding(
                    code="running_with_terminal_conditions",
                    severity=FindingSeverity.WARNING,
                    entity=detail.experiment_id,
                    message="RUNNING experiment has only terminal conditions",
                    blocks_reconstruction=True,
                    blocks_aggregate_finality=False,
                )
            )
        if detail.status is ExperimentStatus.FAILED and (
            not detail.completeness.all_conditions_terminal
            or not detail.completeness.all_condition_outcomes_reconstructable
        ):
            findings.append(
                ReconciliationFinding(
                    code="failed_with_partial_data",
                    severity=FindingSeverity.INFO,
                    entity=detail.experiment_id,
                    message="FAILED experiment retains legitimate partial data",
                    blocks_reconstruction=True,
                    blocks_aggregate_finality=False,
                )
            )
        reconstructed = detail.to_result()
        if (reconstructed is not None) != detail.completeness.result_reconstructable:
            findings.append(
                ReconciliationFinding(
                    code="reconstruction_flag_mismatch",
                    severity=FindingSeverity.ERROR,
                    entity=detail.experiment_id,
                    message="reconstruction flag disagrees with reconstruction result",
                    blocks_reconstruction=True,
                    blocks_aggregate_finality=True,
                )
            )
        if (
            detail.status is ExperimentStatus.COMPLETED
            and not detail.completeness.aggregates_final
            and not any(
                finding.blocks_aggregate_finality
                and finding.code
                not in ("aggregates_not_final", "reconstruction_flag_mismatch")
                for finding in findings
            )
        ):
            findings.append(
                ReconciliationFinding(
                    code="aggregate_finality_inconsistent",
                    severity=FindingSeverity.ERROR,
                    entity=detail.experiment_id,
                    message="COMPLETED experiment has no explained aggregate finality failure",
                    blocks_reconstruction=True,
                    blocks_aggregate_finality=True,
                )
            )

        return ReconciliationReport(
            experiment_id=detail.experiment_id,
            status=detail.status,
            findings=tuple(
                sorted(findings, key=lambda item: (item.code, item.entity or ""))
            ),
        )

    def run_experiment(self, experiment_id: str) -> ExperimentResult:
        """Execute a CREATED experiment once, persisting progress incrementally."""

        record = self._repository.get_experiment(experiment_id)
        if record.status is not ExperimentStatus.CREATED:
            raise InvalidExperimentStateError(
                f"experiment {experiment_id} is {record.status.value}; "
                "only a CREATED experiment can be run"
            )

        if record.config.mode is ExperimentMode.FLAGSMITH_ASSIGNED:
            prepared = self._guarded(
                experiment_id,
                "assignment resolution failed",
                lambda: self._resolve_prepared(record.config),
            )
        else:
            prepared = self._runner.prepare(record.config)
        try:
            self._repository.start_experiment(
                experiment_id, prepared.matrix, prepared.manifest
            )
        except (ClaimConflictError, InvalidTransitionError):
            # Another execution owns this experiment, or it reached a terminal
            # state; do not fail or mutate that record.
            raise
        except Exception as exc:
            # Cleanup is conditional on the experiment still being CREATED and
            # runs in one atomic transaction. A concurrent claim that happens
            # after this failure cannot be turned into a FAILED experiment.
            self._cleanup_failed_start(experiment_id, exc)
            raise ExperimentExecutionError(
                f"failed to start experiment: {_describe_error(exc)}"
            ) from exc

        outcomes: list[ConditionOutcome] = []
        for planned in prepared.matrix:
            session_id = planned.session_id
            self._guarded(
                experiment_id,
                "condition claim failed",
                lambda session_id=session_id: self._repository.claim_condition(
                    session_id
                ),
            )
            outcome = self._guarded(
                experiment_id,
                "condition execution failed",
                lambda planned=planned: self._runner.run_condition(prepared, planned),
            )
            if outcome.status is ConditionStatus.EXECUTION_FAILED:
                self._guarded(
                    experiment_id,
                    "condition failure persistence failed",
                    lambda session_id=session_id, outcome=outcome: self
                    ._repository.fail_condition(
                        session_id, outcome.error or "execution_failed"
                    ),
                )
            else:
                self._guarded(
                    experiment_id,
                    "condition outcome persistence failed",
                    lambda session_id=session_id, outcome=outcome: self
                    ._repository.complete_condition(session_id, outcome),
                )
            outcomes.append(outcome)

        result = self._guarded(
            experiment_id,
            "result assembly failed",
            lambda: self._runner.assemble_result(prepared, outcomes),
        )
        self._guarded(
            experiment_id,
            "aggregate persistence failed",
            lambda: [
                self._repository.store_aggregate(experiment_id, aggregate)
                for aggregate in result.strategy_results
            ],
        )
        self._guarded(
            experiment_id,
            "experiment completion failed",
            lambda: self._repository.mark_experiment_completed(experiment_id),
        )
        return result

    def _resolve_prepared(self, config: ExperimentConfig) -> PreparedExperiment:
        """Resolve, persist, validate and prepare a Flagsmith-assigned experiment.

        The assignment is resolved from the configured binding, persisted with
        the write-once repository primitive, and re-read so the effective
        execution configuration derives from the authoritative persisted
        assignment. A losing concurrent start rereads the persisted snapshot
        after a persistence conflict and never uses the newly resolved
        conflicting assignment. The original submitted configuration is not
        mutated; the effective configuration carries exactly one strategy.
        """

        if self._resolver is None:
            raise AssignmentResolutionError(
                "flagsmith_assigned experiments require an injected assignment resolver"
            )
        binding = config.assignment_binding
        if binding is None:
            raise InvalidExperimentStateError(
                "flagsmith_assigned experiments require an assignment binding"
            )
        request = AssignmentRequest(
            experiment_id=config.experiment_id,
            flag_name=binding.flag_name,
            environment_ref=binding.environment_ref,
            identity_attribute=binding.identity_attribute,
            supported_variants=tuple(config.strategies),
        )
        assignment = self._resolver.resolve(request)
        try:
            self._repository.store_assignment(config.experiment_id, assignment)
        except DuplicateAssignmentError:
            # Lost a concurrent start race: reread the authoritative snapshot.
            # The newly resolved conflicting assignment is never used.
            pass
        authoritative = self._repository.get_assignment(config.experiment_id)
        if authoritative is None:
            raise AssignmentResolutionError(
                "assignment was not persisted for the experiment"
            )
        if authoritative.flag_name != binding.flag_name:
            raise InvalidExperimentStateError(
                "authoritative assignment flag does not match the submitted binding"
            )
        if authoritative.environment_fingerprint != compute_environment_fingerprint(
            binding.environment_ref
        ):
            raise InvalidExperimentStateError(
                "authoritative assignment environment does not match the submitted binding"
            )
        if authoritative.identity_key != request.experiment_id:
            raise InvalidExperimentStateError(
                "authoritative assignment identity does not match the submitted configuration"
            )
        if authoritative.variant not in config.strategies:
            raise InvalidExperimentStateError(
                "assigned strategy violates the experiment strategy constraints"
            )
        effective_config = ExperimentConfig(
            experiment_id=config.experiment_id,
            scenario_ids=config.scenario_ids,
            agent_profile_names=config.agent_profile_names,
            strategies=[authoritative.variant],
            repetitions=config.repetitions,
        )
        return self._runner.prepare(effective_config)

    @staticmethod
    def _outcome_matches_condition(outcome: ConditionOutcome, condition: Any) -> bool:
        """Reject outcomes whose identity contradicts the persisted condition row."""

        return (
            outcome.session_id == condition.session_id
            and outcome.strategy == condition.strategy
            and outcome.scenario_id == condition.scenario_id
            and outcome.agent_profile == condition.agent_profile
            and outcome.repetition == condition.repetition
        )

    @staticmethod
    def _outcome_state_compatible(
        outcome: ConditionOutcome, state: ConditionState
    ) -> bool:
        """Define allowed condition-state / outcome-status combinations."""

        if state is ConditionState.COMPLETED:
            return outcome.status in (ConditionStatus.COMPLETED, ConditionStatus.TASK_FAILED)
        # Execution failures persist state and error only; pending/running
        # conditions must not carry a terminal outcome at all.
        return False

    @staticmethod
    def _load_for_retrieval(
        payload: str,
        model: type[ModelT],
        warnings: list[str],
        label: str,
    ) -> ModelT | None:
        """Validate stored JSON, recording a safe warning instead of leaking values."""

        try:
            return model.model_validate_json(payload)
        except (ValidationError, InvalidAssignmentError, TypeError, ValueError):
            warnings.append(f"invalid_{label}_json")
            return None

    def _cleanup_failed_start(self, experiment_id: str, error: BaseException) -> None:
        """Best-effort, ownership-safe cleanup after a failed start attempt.

        The repository primitive rejects the transition unless the persisted
        status is still CREATED at update time; no separate status read can be
        raced by another claimant. Errors here never mask the original error.
        """

        try:
            self._repository.fail_experiment_if_created(
                experiment_id, error=_describe_error(error)
            )
        except Exception:
            pass

    def _guarded(
        self, experiment_id: str, description: str, operation: Callable[[], T]
    ) -> T:
        """Run one orchestration step, failing the experiment on error."""

        try:
            return operation()
        except Exception as exc:
            self._fail_experiment(experiment_id, exc)
            raise ExperimentExecutionError(
                f"{description}: {_describe_error(exc)}"
            ) from exc

    def _fail_experiment(self, experiment_id: str, error: BaseException) -> None:
        """Best-effort failure marking that never masks the original error."""

        try:
            self._repository.mark_experiment_failed(
                experiment_id, error=_describe_error(error)
            )
        except Exception:
            pass
