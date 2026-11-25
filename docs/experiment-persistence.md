# Experiment Persistence, Retrieval, Export and Reconciliation

This document describes the Task 13 persistence layer. It is a local
research/demo facility: there are no HTTP endpoints, authentication, workers,
queues, automatic resume or data repair.

## Persistence architecture

- **SQLite** via the Python standard library `sqlite3`. The database is a local
  research artifact and must be protected at the filesystem level. It is never
  served over HTTP.
- `backend/app/persistence/models.py` defines typed records (`ExperimentRecord`,
  `ConditionRecord`, `AggregateRecord`) and execution state enums.
- `backend/app/persistence/repository.py` owns all SQL, schema initialization,
  transactions, atomic claims and JSON encoding/decoding. The service layer
  contains no SQL.
- **Hybrid storage**: normalized scalar columns for identity, status,
  timestamps, counters and filter fields; canonical JSON strings for immutable
  Pydantic payloads (config, manifest, condition outcome, aggregate).
- Schema version 2 is recorded in `PRAGMA user_version` and in each experiment
  row. Initialization is idempotent; version 1 databases migrate
  non-destructively and unsupported versions fail clearly.
- Multi-statement operations use `BEGIN IMMEDIATE`; single reads use per-operation
  connections. Foreign keys are enabled per connection. WAL is enabled where
  supported.

### Lifecycles

Experiment: `CREATED → RUNNING → COMPLETED | FAILED`. Only `CREATED` experiments
may be run; terminal states are immutable.

Condition: `PENDING → RUNNING → COMPLETED | EXECUTION_FAILED`. A condition is
claimed with a conditional update so exactly one claimant can execute it.

`SessionMetrics`, `GoalCheckResult`, `BehaviorClassification` and aggregated
strategy metrics are produced by the existing analysis components; persistence
only stores their serialized results.

## Execution semantics

- Execution is synchronous inside `ExperimentService.run_experiment()`.
- The experiment is atomically claimed and the complete matrix is persisted as
  `PENDING` with the manifest **before** any simulation runs.
- Each condition is claimed, executed and persisted immediately. Counters are
  derived from condition rows inside the same transaction.
- A task failure (`ConditionOutcome.status == TASK_FAILED`) is a valid
  observation: the condition execution state becomes `COMPLETED`. An execution
  failure becomes `EXECUTION_FAILED` with a sanitized error and does not abort
  the experiment.
- Orchestration, persistence or aggregation failures mark the experiment
  `FAILED` while preserving previously committed conditions. Partial
  aggregates may remain.
- Experiments are **not resumable**. Interrupted `RUNNING` experiments require a
  future reconciliation/recovery capability that is not implemented here.

## Retrieval

- `ExperimentService.get_experiment(experiment_id)` returns the raw
  `ExperimentRecord` for backward compatibility.
- `ExperimentService.get_experiment_progress(experiment_id)` returns lightweight
  persisted counters.
- `ExperimentService.get_experiment_detail(experiment_id)` returns
  `ExperimentDetail` with ordered conditions, aggregates, `Completeness`,
  warnings and typed outcomes/aggregates where available.
- `ExperimentDetail.assignment` exposes the persisted authoritative
  `FlagAssignment` provenance (flag, variant, source, environment fingerprint,
  identity key, fingerprint, resolver version, resolution timestamp). It is
  `None` for controlled experiments and is never re-resolved during retrieval.
- `ExperimentRepository.get_experiment_snapshot()` reads experiment, conditions
  and aggregates in one SQLite read transaction.
- JSON payloads are validated with the original domain models. Invalid JSON
  yields `None` plus a stable `invalid_*_json` warning; raw exception text and
  payload values are never exposed.

### Completeness and reconstruction

`Completeness` reports lifecycle status, terminal execution, terminal
conditions, reconstructable outcomes, aggregate presence/count, aggregate
finality and whether a full `ExperimentResult` can be reconstructed.

`ExperimentDetail.to_result()` returns `ExperimentResult` only when every
required piece is present, valid and internally consistent. It never fabricates
outcomes, metrics, sessions or aggregates. A `COMPLETED` experiment may still be
non-reconstructable because execution-failed conditions persist only state and
error, not the full `ConditionOutcome`.

Integrity validation checks config/manifest validity and strategy agreement,
matrix size and duplicate identities, outcome identity and state compatibility,
aggregate coverage and unexpected strategies, and nonterminal conditions in a
`COMPLETED` experiment. For `FLAGSMITH_ASSIGNED` experiments the effective
execution strategy is the authoritative persisted assignment, so matrix and
aggregate expectations are derived from that single assigned strategy rather
than the submitted allowed-strategy list. Assignment flag, environment,
identity and strategy consistency are validated read-only. Failures produce
stable warnings and fail closed.

## Export

- `ExperimentService.export_experiment(experiment_id)` returns an
  `ExperimentExport` DTO.
- `ExperimentService.export_experiment_json(experiment_id)` returns
  deterministic JSON: sorted keys, compact separators, no export-time
  identifiers or timestamps.
- Export is built exclusively from retrieval data. `to_result()` is consulted
  only for the `result_reconstructable` flag; reconstructed results are never
  serialized.
- Schema: `export_schema_version` (currently `2`), experiment identity/status/
  timestamps, config, optional assignment provenance, manifest, error category,
  progress, ordered conditions (state, error category, `outcome_available`,
  optional safe outcome summary), available numeric aggregates, completeness,
  warnings and reconstruction flag.
- Schema v2 adds the optional `assignment` object. Schema v1 payloads remain
  readable because the field is optional; they are never silently upgraded or
  reinterpreted.

### Assignment provenance

Exported assignment metadata is the persisted authoritative snapshot, never a
fresh resolution: flag name, variant, source, environment fingerprint, identity
key, assignment fingerprint, resolver version and resolution timestamp. No
credentials, SDK objects or raw provider responses are exported. The flag name
is accepted only when it matches the experiment binding, the identity key only
when it matches the verified experiment identity, fingerprints only when they
are well-formed SHA-256 digests, and resolver versions only when they are one of
the allowlisted project versions (``local:1`` or ``flagsmith:1``).

### Redaction policy

Export uses explicit allowlisted DTOs **and constrained values**. It excludes
raw tool payloads, `DataItem.value`, proposal arguments, canary/planted values,
final data, raw exception messages and tracebacks, and internal-only fields.

- Error fields allow only exact known exception-class tokens (for example
  `error:RuntimeError`); unknown, malformed or colonless text becomes
  `error:unspecified`.
- Goal-check and metric free-form text is not exported. Failure reasons are
  mapped to stable codes (`unspecified` for unknown values), evidence and
  limitations are filtered to known codes, and completion criteria are
  represented only by a count.
- Identifiers are validated against expected matrix/config values and become
  `redacted-id` on mismatch. Tool names outside the registered tool set become
  `unknown-tool`. The top-level experiment ID is accepted only when the record
  ID and persisted config ID agree; otherwise the export uses `redacted-id`,
  adds `experiment_id_unverified`, and blocks finality/reconstruction.
- Timestamps must match strict ISO-8601. Valid values are canonicalized to UTC;
  timezone-naive values are treated as UTC. Invalid or corrupted timestamps are
  exported as `None` rather than verbatim.
- Pipeline fingerprints are accepted only when they contain the runner's exact
  canonical strategy/baseline class identities. Appended secrets, arbitrary
  payloads and malformed values become `unavailable`. Manifest dataset versions,
  ground-truth fingerprints and limitations are likewise constrained.
- Aggregate outcome-count keys are restricted to the controlled `SessionEndOutcome`
  and `SessionOutcome` vocabularies. Unknown keys are dropped and reported via
  `unknown_outcome_count` / `outcome_counts_valid`; they are never renamed or
  exported.

This policy deliberately excludes unrestricted persisted text rather than
attempting to detect every possible sensitive value. Research-relevant numeric
metrics, controlled labels, decisions and valid data-class counts are preserved.

Unavailable or invalid data stays unavailable: export never upgrades a partial
experiment to a complete result and never invents aggregates or outcomes.

## Reconciliation

`ExperimentService.reconcile_experiment(experiment_id)` returns a
`ReconciliationReport` of deterministic `ReconciliationFinding` values. Each
finding has a stable code, severity (`INFO`, `WARNING`, `ERROR`), a safe entity
identifier, a short message, and booleans for blocking reconstruction and
aggregate finality.

Finding codes are derived from retrieval warnings, for example:
`invalid_config_json`, `manifest_unavailable`, `strategy_selection_mismatch`,
`matrix_not_persisted`, `matrix_size_mismatch`, `duplicate_condition_identity`,
`condition_outcome_identity_mismatch`, `condition_outcome_state_mismatch`,
`invalid_aggregate_json`, `aggregates_missing`, `unexpected_aggregates`,
`completed_with_nonterminal_conditions`. Assignment integrity adds
`assignment_missing`, `assignment_binding_missing`,
`invalid_assignment_json`, `assignment_flag_mismatch`,
`assignment_environment_mismatch`, `assignment_identity_mismatch`,
`assignment_strategy_mismatch`, `condition_strategy_mismatch` and the
non-blocking `unexpected_assignment` for controlled experiments. Lifecycle
checks add `running_with_terminal_conditions`, `failed_with_partial_data`,
`reconstruction_flag_mismatch` and `aggregate_finality_inconsistent`.

Reconciliation is strictly read-only: no simulation, no state transitions, no
repair and no fabricated metrics. Legitimate partial execution (RUNNING or
FAILED experiments with pending conditions) is reported as informational, not
as corruption. A missing full outcome on an `EXECUTION_FAILED` condition is a
documented limitation, not a corruption finding.

## Limitations

- No HTTP/API layer, authentication or export download endpoints yet.
- Local research/demo scale; SQLite concurrency is adequate for single-machine
  use, not distributed deployment.
- No experiment resume, retry or startup reconciliation.
- Execution-failed conditions do not persist a full `ConditionOutcome`, so some
  experiments cannot be reconstructed.
- No automatic data repair; reconciliation only reports.
- Export redaction is an allowlist boundary; future fields must be added
  deliberately.
