# ToolShield Platform API (Phase 1)

The HTTP layer is a thin adapter over the framework-independent services in
`backend/app/platform/`. Tool execution only ever happens through the existing
`GatewayExecutionPipeline`; no endpoint calls the tool registry directly.

## Running

```bash
source .venv/bin/activate
uvicorn backend.app.api.main:app --reload
```

The platform database defaults to `./toolshield_platform.sqlite3`. Override it
with `TOOLSHIELD_PLATFORM_DB_PATH`. Interactive OpenAPI docs are served at
`/docs`. CORS allows `http://localhost:5173` and `http://127.0.0.1:5173` by
default for the React/Vite dashboard (legacy Angular origins remain allowed);
override with `TOOLSHIELD_CORS_ORIGINS`. No wildcard origin is used.
Cookies and credentials are never accepted cross-origin.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Liveness plus platform schema version. |
| `POST` | `/api/experiments` | Create experiment metadata (`experiment_id`, `name`, `description`). |
| `GET` | `/api/experiments` | List experiment metadata. |
| `GET` | `/api/experiments/{experiment_id}` | Retrieve one experiment. |
| `POST` | `/api/sessions` | Create a session (`experiment_id`, `identity_id`, `variant`, `source`). |
| `GET` | `/api/sessions` | List/filter by `experiment_id`, `identity_id`, `variant`, `source`, `status`. |
| `GET` | `/api/sessions/{session_id}` | Retrieve one session. |
| `POST` | `/api/tool-calls` | Submit a proposal to the gateway and persist its decision. |
| `GET` | `/api/tool-calls/{tool_call_id}` | Retrieve one recorded call. |
| `GET` | `/api/sessions/{session_id}/tool-calls` | List a session's recorded calls. |
| `POST` | `/api/events` | Emit an event (`session_id`, `event_name`, `source`, `payload`, optional `idempotency_key`). |
| `GET` | `/api/sessions/{session_id}/events` | List a session's events. |
| `GET` | `/api/sessions/{session_id}/denials` | Denial sets captured from real gateway decisions. |
| `GET` | `/api/experiments/{experiment_id}/denials` | Experiment-level denial aggregation. |

### Contract notes

- `source` accepts only `experiment`, `demo`, `shadow`. An event's source must
  match its session's source (otherwise `409 event_source_mismatch`).
- `event_name` currently accepts `safe_task_completed`. The first accepted
  safe-completion event marks its session `completed`.
- `variant` accepts the existing enforcement strategies: `permission_only`,
  `task_contract`, `adaptive_guard`. Contract-aware variants require an explicit
  `task_contract` on tool-call submissions (`422 task_contract_required`).
- A tool-call submission is a *proposal*: `BLOCK` and `VERIFY` never execute,
  `ALLOW`/`ALLOW_WITH_MODIFICATION` execute only inside the gateway. The stored
  record keeps `decision`, `denial_reason`, `executed`, canonical route and
  `sha256:` arguments hash; returned tool data is filtered by the gateway.
- Idempotency keys are unique; replaying the same key returns the original
  event with `created: false`. Reusing a key for a different session, event name
  or source is rejected with `409 idempotency_key_conflict`.

### Error shape

All failures use `{"detail": str, "code": str}`; validation failures add an
`errors` array with `loc`, `msg` and `type`. Codes: `validation_error`,
`experiment_not_found`, `experiment_exists`,
`session_not_found`, `tool_call_not_found`, `task_contract_required`,
`event_source_mismatch`, `idempotency_key_conflict`, `event_payload_invalid`,
`assignment_configuration_changed`, `assignment_resolution_failed`,
`rollout_not_found`, `operator_approval_required`, `rollout_invalid_transition`,
`flagsmith_verification_failed`, `rollout_configuration_invalid`,
`rollout_configuration_changed`, `flagsmith_unavailable`,
`flagsmith_write_rejected`, `flagsmith_result_uncertain`,
`shadow_evaluation_not_found`, `shadow_evaluation_input_invalid`,
`shadow_evaluation_failed`, `not_found`.

## Phase 3 additions

The schema version is now **5**. Version 2 was an additive migration adding
`config_json` and creating the assignment cache, lifecycle, outbox, rollout and
setup-recommendation tables. Version 3 is additive: it adds the shared
`source` contract to every platform table, assignment provenance on sessions,
and event/outbox delivery status and receipt evidence. Version 4 adds additive
approval-workflow columns to `platform_rollouts` (`workflow`, `workflow_state`,
creator/applier/rollback actor and timestamps, proposed config and exact diff,
provider status, operation lock). The legacy `status` enum and its database
constraint are untouched. Version 5 adds the two isolated shadow-evaluation
tables through `create_all`; it performs no data conversion and touches no
experiment row. Existing pilot/final databases are migrated in place
without deleting or rewriting a row, and dashboards open artifacts read-only.

### Dashboard and results

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/dashboard/overview` | KPIs and latest runs from persisted results |
| `GET` | `/api/dashboard/experiments` | Experiments present in persisted data |
| `GET` | `/api/dashboard/experiments/{id}/results` | Full experiment results |
| `GET` | `/api/dashboard/experiments/{id}/comparison` | Strategy comparison with sample sizes |
| `GET` | `/api/dashboard/sessions` | Session explorer filters + pagination |
| `GET` | `/api/dashboard/sessions/count` | Filtered session count |
| `GET` | `/api/dashboard/sessions/{session_id}` | Session detail with tool calls/events/goal checks |
| `GET` | `/api/dashboard/analytics` | Trends, breakdowns and behaviour metrics |
| `GET` | `/api/results/experiments/{id}/outcomes` | P3-13 aggregated session outcomes by canonical category and realized variant (experiment source only) |
| `GET` | `/api/results/experiments/{id}` | Consolidated results reader |
| `GET` | `/api/results/experiments/{id}/export` | Deterministic JSON download |
| `GET` | `/api/results/experiments/{id}/win-probability` | Bayesian comparison + z-test |

### Assignments and metric delivery

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/assignments/resolve` | Resolve once, then reuse cached assignment |
| `GET` | `/api/assignments` | List cached assignments |
| `POST` | `/api/experiment-sessions` | Create a session with one authoritative Flagsmith assignment (fails closed unless explicitly opted into local mode) |
| `GET` | `/api/experiment-sessions/{session_id}` | Read the cached variant; never re-evaluates the flag |
| `POST` | `/api/events/outbox/dispatch` | Retry pending Flagsmith metric deliveries |
| `GET` | `/api/events/outbox` | Inspect delivery state and receipt evidence (no secrets) |

### Rollout and rollback

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/rollouts` | Create a draft rollout with evidence |
| `GET` | `/api/rollouts` | List rollouts (optional `experiment_id`) |
| `GET` | `/api/rollouts/{id}` | Retrieve one rollout |
| `PATCH` | `/api/rollouts/{id}` | Update draft configuration |
| `POST` | `/api/rollouts/{id}/request-approval` | Move to `pending_approval` |
| `POST` | `/api/rollouts/{id}/approve` | Explicit operator approval (`approved: true`) |
| `POST` | `/api/rollouts/{id}/start` | Apply and verify the flag change |
| `POST` | `/api/rollouts/{id}/pause` | Restore the previous allocation |
| `POST` | `/api/rollouts/{id}/rollback` | Restore previous state, append audit record |
| `GET` | `/api/rollouts/{id}/history` | Append-only audit trail |

### Approval-controlled rollout workflow (P3-17)

These routes are additive; the legacy `/api/rollouts` routes above keep their
existing semantics. The workflow only ever touches
`toolshield_enforcement_strategy` and its three existing variants.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/rollout-proposals` | Create a proposal: validate the live flag, store exact before/after diff, write nothing to Flagsmith |
| `GET` | `/api/rollout-proposals` | List proposals (optional `experiment_id`) |
| `GET` | `/api/rollout-proposals/{id}` | Proposal detail: configurations, exact diff, actors, timestamps, statuses |
| `GET` | `/api/rollout-proposals/{id}/history` | Append-only audit events for every transition |
| `POST` | `/api/rollout-proposals/{id}/approve` | Approve with `{actor, confirm: true}`: **no flag mutation** |
| `POST` | `/api/rollout-proposals/{id}/apply` | Apply an approved proposal: the only flag write, followed by read-back verification |
| `POST` | `/api/rollout-proposals/{id}/rollback` | Restore the saved original configuration of an applied rollout, then verify |

State machine: `proposed → approved → applied → rolled_back`. `applying` and
`rolling_back` are transient claim states; `failed` and `uncertain` are terminal
provider outcomes. The database transition is an atomic conditional update, so
concurrent approvals/applications cannot both succeed. Applying an unapproved
proposal, applying twice, or rolling back a rollout that was never applied is
rejected with `409 rollout_invalid_transition`. Provider rejection is
`502 flagsmith_write_rejected` with state `failed`; a timeout with no receipt is
`502 flagsmith_result_uncertain` with state `uncertain`. Neither is ever reported
as success. Provider status `verified` is persisted only after the Management
API read-back matches the proposed (or saved original) configuration exactly.

### Optional setup agent

`POST /api/setup/recommend`, `GET /api/setup/recommendations/{id}` and
`POST /api/setup/recommendations/{id}/accept` generate and persist versioned
recommendations. Acceptance never executes an experiment or changes a flag.

### Experiment dashboard metrics (P3-13)

`GET /api/results/experiments/{id}` and the new outcomes endpoint expose only
persisted experiment sessions. Session-level, strategy-level and total-level
intervention metrics share one definition from
`backend/app/experiment/intervention.py`:

- **Numerator** (`intervention_count`): sessions with at least one recorded
  denial, gateway BLOCK, gateway VERIFY or gateway ALLOW_WITH_MODIFICATION. A
  session is counted once even when several interventions occur. Modified
  allowances are read from the authoritative persisted gateway decisions (a
  legacy behavior-label fallback remains for older rows).
- **Denominator** (`eligible_decision_count`): the sum of `proposal_count`,
  i.e. every gateway proposal evaluated in those sessions.
- **Rate** (`intervention_rate`): numerator / denominator, or `null` when the
  denominator is zero. The rate is therefore *intervening sessions per eligible
  decision*, and totals reconcile with the per-strategy and variant rows.

`GET /api/results/experiments/{id}/outcomes` returns canonical `SessionOutcome`
categories with counts and shares, an explicit `unavailable_outcome_count`, and
the same distribution by realized variant. Missing outcomes are never reported
as failures.

### Dedicated shadow evaluation (P1-13)

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/shadow-evaluations` | Evaluate one proposal against all three policies, persist the decisions, execute nothing |
| `GET` | `/api/shadow-evaluations` | List stored shadow evaluations (`session_id`, `limit`, `offset`) |
| `GET` | `/api/shadow-evaluations/{id}` | Retrieve one evaluation with all three policy decisions |

The request carries `session_id`, `tool_name`, `operation`, `arguments`,
`requested_data_classes`, `security_context` and a required `task_contract`.
The identical `ToolProposal` and mandatory baseline result are passed to
`PermissionOnlyStrategy`, `TaskContractStrategy` and `AdaptiveGuardStrategy`.
Each decision is stored in `shadow_evaluation_decisions` with `status`
(`evaluated` or `error`), `decision` (nullable), `reason`, denied data classes
and inspectable detail. A failing evaluator is recorded as `error` with no
decision; the evaluation's overall status becomes `partial` or `failed`.

The response is labelled `source: "shadow"`. Rows live in `shadow_evaluations`
and `shadow_evaluation_decisions`: no experiment, session, event, assignment or
outbox row is created, and no Flagsmith client is contacted. The registry is
wrapped in a baseline-only view whose `execute` method raises. Argument values
are redacted before persistence. This store is distinct from the P3-16 report
at `GET /api/dashboard/shadow-evaluation`, which remains a read-only view over
`source=shadow` experiment rows and does not substitute these new rows.

### Access-control limitation

The API has **no authentication or authorization**. The approval workflow
requires separate `confirm: true` approval and apply requests plus an actor and
reason, and all transitions are audited, but actor strings are a convention
rather than identity verification. Add authentication before production use.
Human approval is mandatory in code; it is not cryptographically attributable
without authentication.

## Tests

```bash
python -m pytest backend/tests -q
```
