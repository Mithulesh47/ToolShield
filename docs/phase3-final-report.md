# ToolShield Phase 3 — Final Report

**Status:** P3-06, P3-07, P3-08, P3-13, P3-15, P3-16, P3-17, P3-18, P3-19 and
P3-20 are implemented and covered by automated tests. P3-21 added fail-closed
validation tooling and automated integration tests; its **external execution is
BLOCKED** by missing credentials. No real flag creation, assignment, event
ingestion, result read, rollout write or rollback was executed. Every Flagsmith
interaction in the automated tests uses a clearly labelled fake or mock client.
Local/fake results are never presented as external validation.

The final acceptance audit of P3-13, P3-15 and P3-16 is recorded in §10. Real
Flagsmith validation remains **blocked** and is not claimed anywhere in this
report.

## 1. What already existed (inspected, reused, not rebuilt)

| Area | Existing component | Used as-is |
| --- | --- | --- |
| Assignment contract, fingerprints | `backend/app/integrations/flagsmith/models.py` | extended additively with `source` trait/record source |
| Local resolver | `backend/app/integrations/flagsmith/local.py` | unchanged; kept as explicit test/development mode |
| SDK adapter | `backend/app/integrations/flagsmith/adapter.py` | reused; now also sends the source trait |
| Provider config / resolver selection | `backend/app/integrations/flagsmith/config.py` | unchanged; explicit `local`/`flagsmith` selection, no fallback |
| Multivariate flag spec | `backend/app/integrations/flagsmith/spec.py` | unchanged (33.34/33.33/33.33 equal three-way split) |
| Management API / 300 identities / probe | `admin.py`, `validation.py`, `demos/flagsmith_validation.py` | unchanged in this task |
| Metric mapping and outbox | `integrations/flagsmith/metrics.py`, `platform/outbox.py` | extended with validation, receipts and delivery status |
| Event emitter / gateway / classifier / goal checkers | `platform/services.py`, `gateway/`, `classifier/`, `analysis/` | reused; no enforcement or outcome semantics changed |
| Assignment cache | `platform/assignments.py` | extended with source isolation and provenance |
| Batch runner and legacy experiment service | `experiment/batch.py`, `services/experiment_service.py` | unchanged except additive source propagation |

P3-17 and P3-18 were implemented in the preceding task by extending the
existing rollout service, tables, API router and React page. P3-21 added
validation tooling and tests only — the rollout system itself was **inspected
and reused, not rebuilt**. Optional P3-22 through P3-25 were not implemented.
The React frontend was **not rebuilt**; one approval-workflow panel was added
to the existing Rollouts page and the provider-results card/labelling changes
described in §2 were kept.

## 2. What was implemented in this task

### P3-06 — database schema and source tracking

- Added the shared `SourceTag` field (`experiment`, `demo`, `shadow`) to **every
  SQLModel platform table** that previously lacked it: experiments, tool
  calls, experiment runs, run sessions, assignments, lifecycle events, outbox,
  rollouts, rollout audit events and setup recommendations. This is an
  additive schema change only: rollout/rollback and setup-agent logic were not
  touched. No table was duplicated and no new database abstraction was
  introduced (there is no `db.py`; `platform/database.py` remains the only
  SQLModel setup).
- `platform_assignments.source` previously held `local`/`flagsmith`
  (assignment-provenance) values. It is preserved as `resolver_source`; the new
  `source` column now uses the shared contract. This keeps existing data and
  reads compatible.
- Added assignment provenance columns to sessions (`assignment_id`,
  `assignment_fingerprint`, `config_fingerprint`, `resolver_source`,
  `flag_name`, `assignment_resolved_at`).
- Added delivery-status/receipt columns to events and outbox rows.
- Schema version 2 → 3 with additive `_migrate_v2_to_v3`; v1 artifacts migrate
  through v2 → v3. Additive `ALTER TABLE ... ADD COLUMN` only: no row deletion
  or rewrite.
- Source is propagated on writes from experiment and batch configuration and
  from the parent session for tool calls.

### P3-07 — Flagsmith client and assignment

- `AssignmentRequest` now carries the shared `source`; the Flagsmith adapter
  sends `source=experiment` as an identity trait alongside the configurable
  identity attribute. `source` cannot be used as the identity attribute.
- `AssignmentCacheService` validates the cached source, records
  `resolver_source`, rejects variants outside the allowed strategies and never
  reuses a cached assignment under a changed fingerprint or different source.
- New `platform/experiment_sessions.py::ExperimentSessionService` connects the
  lifecycle: it generates a unique UUID4-based Flagsmith identity per session,
  resolves the strategy exactly once through the existing cache/adapter,
  persists the variant and metadata on the session, and exposes the cached
  variant for subsequent operations without another flag evaluation.
- Real experiment sessions fail closed: any provider error, timeout, missing
  flag, disabled/defaulted flag, invalid variant, or a `local` resolver without
  the explicit `TOOLSHIELD_ALLOW_LOCAL_ASSIGNMENT=1` opt-in produces no session.
  A rejected fresh assignment is removed; no local result is ever labelled a
  real Flagsmith assignment. API responses expose `externally_assigned`.
- New API endpoints: `POST /api/experiment-sessions` and
  `GET /api/experiment-sessions/{session_id}`.
- Sanitized `UnknownVariantError` so an untrusted provider value is never
  written to an error message or log.

### P3-08 — event emitter

- One event per metric per session is enforced in `EventEmitter.emit` even when
  callers supply different idempotency keys; outbox delivery remains keyed by
  the persisted event id.
- Metric payloads are validated before enqueue and again at dispatch
  (`validate_experiment_metric`): exact event name, `source=experiment`,
  non-blank identity/flag, no `$`-prefixed traits, finite positive value,
  matching idempotency key and epoch-**millisecond** timestamp within
  Flagsmith's accepted window.
- Delivery outcomes are now explicit: `not_submitted`, `pending`, `accepted`,
  `rejected`, `uncertain`. A local event starts as `not_submitted`; only a
  verified provider receipt can set `accepted`. Provider rejection records
  bounded receipt evidence (status, accepted count, rejected count); transport
  failure with no receipt is `uncertain` and is retried with the same
  idempotency key.
- `EventEmitter` now attaches the persisted assignment fingerprint to the
  external metric. `POST /api/events` / outbox listings expose delivery status
  and receipt evidence. Demo/shadow events remain local-only.

### P3-17 — human-approved rollout workflow

- New `platform/rollout_workflow.py` implements
  `PROPOSED → APPROVED → APPLIED → ROLLED_BACK` on top of the existing
  `platform_rollouts` / `platform_rollout_events` tables. Proposal and approval
  only read the provider; the separate apply request is the only flag write.
- `platform/rollout_config.py` normalises the live `FlagStateSnapshot`, computes
  the exact three-variant allocation, and produces a deterministic field-level
  before/after diff with no rounding. The original provider snapshot is saved
  so rollback can restore it.
- Atomic conditional DB updates claim `APPROVED → APPLYING` and
  `APPLIED → ROLLING_BACK`, so concurrent approval/application attempts are
  single-winner. Unapproved apply, duplicate apply, rollback-before-apply and
  duplicate rollback are rejected.
- `FlagsmithAdminClient.restore_flag_state()` writes the saved allocation and
  enabled state via the already audited feature-state PATCH and verifies the
  read-back. Flagsmith has no first-class rollback endpoint; feature-version
  history and metadata are **not** restored.
- Provider rejection is recorded as `failed` (`flagsmith_write_rejected`); a
  timeout with no receipt is `uncertain` (`flagsmith_result_uncertain`). A
  `verified` provider status is persisted only after the Management API
  read-back matches the exact proposed/saved configuration.
- New additive endpoints under `/api/rollout-proposals` (create, list, detail,
  approve, apply, rollback, history) and new error codes. Schema v3 → v4 adds
  workflow columns; the legacy `status` enum/constraint is untouched and
  existing rollout routes keep their semantics.

### P3-18 — React Rollout & Approval page

- Added `ApprovalWorkflowPanel` to the existing Rollouts page (no rebuild, no
  new route). It shows the flag name, current and proposed configurations, the
  exact diff, creator, approval status/approver, application status/applier,
  rollback status/actor, provider status and the append-only audit history.
- Create, approve, apply and rollback each require a typed confirmation;
  approval and application are separate buttons/endpoints. The approval dialog
  shows the exact changes and states explicitly that approval alone does not
  mutate the flag.
- Provider failures and uncertain states are displayed from the backend status;
  no local "success" is rendered for a rejected or unconfirmed write.

### P3-19 — Flagsmith experiment results reader

- New `integrations/flagsmith/results.py`: typed, read-only snapshots of
  provider-computed experiment configuration, metric results, exposures and
  statistics. Only audited Management API GET operations are used; refresh,
  start, pause, complete and rollout endpoints are never called.
- Explicit states (`available`, `pending`, `incomplete`, `malformed`,
  `unavailable`), source (`flagsmith_management_api`), UTC retrieval timestamp
  and `validation_mode` (`live`/`mocked`). A cached snapshot keeps its original
  timestamp; errors are not cached.
- No win probability is calculated locally. `chance_to_win`, lift and interval
  are exposed only when Flagsmith supplies them for the attached
  `safe_task_completed` metric of the experiment linked to the configured flag.
  Null provider data is never converted to zero, and missing data is never
  filled from local Phase 2 artifacts.
- `FlagsmithAdminClient` gained read-only `get_experiment_exposures()` and
  `get_experiment_metric()` helpers and a distinct `FlagsmithAPITimeoutError`.
  Manual dashboard inspection is always flagged as required.

### P3-20 — event ingestion verification and dashboard integration

- New `integrations/flagsmith/ingestion.py` verifies `safe_task_completed`
  ingestion by combining real dispatch receipts with read-only warehouse
  counters and event names. A local event/outbox row is never external proof.
- Event identity (`identifier` vs session identity) and assignment fingerprint
  (metric trait vs persisted session value) are checked; demo/shadow rows are
  isolated and force an `isolation_violation` state.
- New read-only endpoints `GET /api/results/flagsmith` and
  `GET /api/dashboard/flagsmith`; absent credentials yield an explicit
  `unavailable` state with a retrieval timestamp, never a fabricated value.
- React changes are minimal: a provider-results card on the dashboard showing
  source, retrieval timestamp, mocked-data labelling, ingestion state and an
  unavailable state; the existing local Bayesian comparison was relabelled to
  make clear it is not a Flagsmith result.

## 3. Files changed

- `backend/app/platform/models.py`, `database.py`, `repositories.py`,
  `run_repository.py`, `services.py`, `outbox.py`, `assignments.py`,
  `errors.py` (new `experiment_sessions.py`).
- `backend/app/integrations/flagsmith/models.py`, `adapter.py`, `errors.py`,
  `metrics.py`.
- `backend/app/experiment/batch.py`.
- `backend/app/api/dependencies.py`, `schemas.py`,
  `routes/assignments.py`.
- Existing tests updated for the new source trait; new mocked test modules
  added under `backend/tests/platform/`, `backend/tests/integrations/flagsmith/`
  and `backend/tests/api/`.
- `backend/app/integrations/flagsmith/results.py` (new),
  `backend/app/integrations/flagsmith/ingestion.py` (new), `admin.py`,
  `backend/app/api/dependencies.py`, `routes/results.py`, `routes/dashboard.py`,
  `backend/app/api/main.py`.
- `backend/tests/integrations/flagsmith/test_provider_results_reader.py`,
  `backend/tests/integrations/flagsmith/test_event_ingestion_verification.py`,
  `backend/tests/api/test_provider_results_api.py` (all new; all mocked).
- Frontend (minimal): `src/types/api.ts`, `src/api/dashboard.api.ts`,
  `src/api/queryKeys.ts`, `src/features/dashboard/DashboardPage.tsx`,
  `src/features/experiments/ExperimentDetailPage.tsx` and
  `src/features/dashboard/DashboardPage.test.tsx`.
- `backend/app/platform/rollout_workflow.py` (new),
  `backend/app/platform/rollout_config.py` (new), `backend/app/platform/models.py`,
  `backend/app/platform/database.py`, `backend/app/platform/errors.py`,
  `backend/app/integrations/flagsmith/admin.py`, `backend/app/api/schemas.py`,
  `backend/app/api/routes/rollout_proposals.py` (new),
  `backend/app/api/dependencies.py`, `backend/app/api/main.py`.
- `backend/tests/platform/test_rollout_workflow.py` (new, 26 mocked tests),
  `backend/tests/api/test_rollout_proposals_api.py` (new, 11 mocked HTTP tests),
  `backend/tests/integrations/flagsmith/mocked_rollout_admin.py` (new mocked
  client), and two mocked restore tests added to
  `backend/tests/integrations/flagsmith/test_phase3_flagsmith.py`.
- Frontend: `src/features/rollouts/ApprovalWorkflowPanel.tsx` (new),
  `src/features/rollouts/RolloutsPage.tsx` (extended only),
  `src/api/rolloutProposals.api.ts` (new), `src/types/api.ts`,
  `src/api/rolloutProposals.api.test.ts` (new),
  `src/features/rollouts/ApprovalWorkflowPanel.test.tsx` (new),
  `src/features/rollouts/RolloutsPage.test.tsx` (mocked the new API).
- `docs/phase3-final-report.md`, `docs/flagsmith-validation.md` and
  `docs/platform-api.md` (all three updated for P3-17/P3-18).

## 4. Database changes

`SCHEMA_VERSION` 1 → 2 → 3 → 4. Version 3 is additive: shared `source` columns,
assignment provenance on sessions, `resolver_source` for assignments, and
event/outbox delivery status and receipt evidence. Verification includes the
pilot artifact (60 session rows preserved) and a purpose-built v2 database
with an old `source='flagsmith'` assignment row, which is migrated to
`source='EXPERIMENT'`, `resolver_source='flagsmith'`. Version 4 adds only
approval-workflow columns to `platform_rollouts`; a v3 database with a legacy
rollout row migrates with `workflow='legacy'`, empty workflow state and the
legacy `status` value preserved. No row is deleted or rewritten.

## 5. Exact test counts

| Scope | Command | Result |
| --- | --- | --- |
| Full backend suite | `.venv/bin/python -m pytest backend/tests -q` | **1284 passed**, 1 deprecation warning, 0 failures |
| Baseline before P3-17/P3-18 | same command | 1228 passed |
| New P3-17 backend tests | three new/mocked modules + 2 admin restore tests | **39** (26 workflow service, 11 HTTP API, 2 admin restore with mocked transport) |
| New P3-19/P3-20 tests | three new mocked modules | **33** (16 results reader, 10 ingestion verification, 7 provider API) |
| Frontend | `npm test -- --run` | **50 passed** in 12 test files (43 before final acceptance; 7 new P3-13/15/16 tests) |
| Frontend typecheck | `npm run typecheck` | successful (`tsc --noEmit`) |
| Frontend build | `npm run build` | successful (`tsc -b && vite build`) |

The single warning is the existing Starlette/httpx deprecation notice. Every
Flagsmith interaction in the new backend tests is mocked and labelled as such;
no real account was contacted.

## 6. Real versus mocked validation

* Real Flagsmith integration was **not tested**. No
  `TOOLSHIELD_FLAGSMITH_*` variables are set, no browser session is logged in,
  and no MCP server is connected.
* All assignment, admin, metric, receipt, results, ingestion and rollout tests
  use fakes/mocks and are labelled as such in their module docstrings. Provider
  snapshots from mocked tests carry `validation_mode="mocked"`.
* Rollout proposal/approval/apply/rollback tests use the labelled
  `MockedRolloutAdmin` (in-memory write log) or a mocked Management API
  transport. No live feature state was read or written; no real rollout or
  rollback was executed.
* The 300-identity local validation result (104/105/91) remains a **local
  determinism check only** and is not real Flagsmith validation.
* No flag id, metric id, provider event receipt or realised live distribution
  is known.

## 7. Still blocked by credentials

1. Create/verify the real `toolshield_enforcement_strategy` flag and its three
   stable multivariate variants (P3-01).
2. Run 300 real SDK identities twice and commit a report with
   `externally_verified=true` (P3-02).
3. Configure `safe_task_completed` in Experimentation and send one real probe
   event with a verified `POST /api/v1/events/` receipt (P3-03).
4. Create a real experiment session with `TOOLSHIELD_ASSIGNMENT_RESOLVER=flagsmith`
   and confirm the stored assignment fingerprint matches the SDK result.
5. Dispatch one real metric, then check warehouse counters, experiment
   exposures/results and the dashboard manually.
6. Read `GET /api/dashboard/flagsmith` and record the provider result status,
   retrieval timestamp, experiment/feature/metric ids, verified receipt and
   identity/fingerprint checks. Confirm the Exposures/Results panels in the
   Flagsmith dashboard before calling P3-19/P3-20 externally verified.
7. For P3-17/P3-21: on a throwaway project, create a proposal, verify the exact
   diff manually, approve, apply, inspect the flag in the dashboard, roll back
   and confirm a live read-back matches the saved allocation. Only then call
   the rollout externally verified (see `docs/flagsmith-validation.md` §14.7
   for the exact sequence and the read-only tooling).

See `docs/flagsmith-validation.md` §7 for the exact opt-in commands.

## 8. Completeness

| Task | Implementation | Automated verification | Real external verification |
| --- | --- | --- | --- |
| P3-06 | complete | complete (schema, migration, isolation, persistence) | not applicable |
| P3-13 | complete | complete with real persisted Phase 2 artifacts and mocked API reads | blocked by credentials |
| P3-15 | complete | complete (all routes, exact wording) | not applicable |
| P3-16 | complete | complete with in-memory shadow rows and mocked HTTP responses | blocked by credentials |
| P3-07 | complete | complete with **mocked SDK responses** | blocked by credentials |
| P3-08 | complete | complete with **mocked transport/receipts** | blocked by credentials |
| P3-17 | complete in code | complete with **mocked provider writes/timeouts/rejections** | blocked by credentials |
| P3-18 | complete in code | complete (UI tests, mocked API) | blocked by credentials |
| P3-19 | complete in code | complete with **mocked audited GET responses** | blocked by credentials |
| P3-20 | complete in code | complete with **mocked receipts/warehouse/results** | blocked by credentials |
| P3-21 | complete (validation tooling + tests) | complete with **mocked full workflow and failure paths** | **BLOCKED at Step 2** by missing credentials |

P3-17, P3-18, P3-19 and P3-20 are **complete in code but not externally
verified**. Real verification requires a credentials-backed experiment run, a
verified provider receipt, provider-computed results/exposures and manual
dashboard inspection; see `docs/flagsmith-validation.md` §§12–13. P3-21 is
**externally BLOCKED**: no live flag was read or written, and every reported
configuration, timestamp and read-back is from a labelled mock. Optional
P3-22 through P3-25 were not implemented.

## 9. P3-21 — validation tooling and blocked external run

### What was added (no rollout system changes)

* `backend/app/demos/rollout_validation.py` — a fail-closed CLI with
  `preflight`, `readback` and `mocked` modes. It drives the existing
  `RolloutWorkflowService`; it does not contain a second rollout implementation
  and deliberately exposes **no one-shot live write command** so approval and
  application cannot be combined.
* `backend/tests/integrations/flagsmith/test_rollout_validation_readiness.py`
  — 10 tests covering credential preflight, exit codes, flag restriction, the
  full mocked sequence, read-only readback, secret hygiene and rejected /
  uncertain provider outcomes.
* One frontend regression test for the previously untested rollback action in
  `ApprovalWorkflowPanel.test.tsx` (43 frontend tests total).
* Evidence artifacts (gitignored):
  `artifacts/phase3/rollout-validation-preflight-blocked.json` (exit 3) and
  `artifacts/phase3/rollout-validation-mocked.json` (exit 0, `mocked`).

### Exact step status

| Step | Status | Short reason |
| --- | --- | --- |
| 1 — Inspect implementation | **PASS** | Service, admin client, `restore_flag_state()`, tables, API and React panel inspected; exact flag identifiers and safety checks documented in `docs/flagsmith-validation.md` §14.2. |
| 2 — Controlled test preparation | **BLOCKED** | No credentials / `.env` / MCP / browser session / CLI; preflight stopped before any external call. |
| 3 — Rollout execution | **BLOCKED** | No live proposal, approval, apply or provider read-back. |
| 4 — Rollback execution | **BLOCKED** | No live restore or live read-back comparison. |
| 5 — Failure handling | **BLOCKED** | No live operation ran; rejected/uncertain handling proven by labelled mocked tests only. |
| 6 — Automated regression | **PASS** | 1,277 backend tests, 149 Flagsmith integration tests, 26 workflow tests, 11 API tests, 43 frontend tests, typecheck and build. |
| 7 — Documentation | **PASS** | Both documentation files updated with original/proposed configuration, timestamps, read-back evidence, validation mode and limitations. |

### Recorded configurations (specification / mocked run, not live)

Original: `toolshield_enforcement_strategy`, `enabled=true`, allocations
`ts_permission_only_v1=33.34`, `ts_task_contract_v1=33.33`,
`ts_adaptive_guard_v1=33.33`. Proposed: `enabled=true`,
`ts_adaptive_guard_v1=60.0`, `ts_permission_only_v1=20.002999850007498`,
`ts_task_contract_v1=19.9970001499925`. Only these three allocations change.

### Timestamps and read-back evidence (mocked run only)

Approval `2026-11-27T12:25:11.004951+00:00`, application
`2026-11-27T12:25:11.006568+00:00`, rollback
`2026-11-27T12:25:11.007957+00:00`. Apply read-back matched the approved
proposal; rollback read-back matched the original configuration including
`enabled=true`; provider write log was exactly `set_allocation` followed by
`restore_flag_state`. Provider evidence kind is `management_api_readback` —
Flagsmith has no rollout receipt id, so none was invented. **There are no real
timestamps or real provider read-backs.** `validation_mode=mocked` and
`externally_verified=false` throughout.

### Limitations

No real credentials, permissions or live flag state; no real feature id; no
manual dashboard confirmation; no authenticated operator identity; no
first-class Flagsmith rollback endpoint (only saved allocation and enabled
state are restored). A real run must follow `docs/flagsmith-validation.md`
§14.7 and may only be called externally verified after a live read-back
matches the original snapshot.

## 10. Final acceptance audit — P3-13, P3-15, P3-16

The existing React application was inspected first. No page was rebuilt and no
duplicate component was introduced: the experiment dashboard reuses the
existing overview page with one new shared panel, the disclaimer is rendered
once by the application shell, and the comparison page reuses its existing
route and shared chart/table primitives.

| Task | Status | Evidence |
| --- | --- | --- |
| P3-13 — Experiment Dashboard | **Complete** | `ExperimentDashboardPanel.tsx` (reused on `/dashboard`), new outcome aggregation endpoint and 16 backend / 3 frontend acceptance tests; intervention numerator/denominator unified in `experiment/intervention.py`. |
| P3-15 — Safety Disclaimer on every page | **Complete** | `SafetyDisclaimer.tsx` rendered once in `AppShell.tsx`; 2 tests cover all 8 routes plus both detail routes, one disclaimer per route, all five required statements, responsive classes and accessible role/label. |
| P3-16 — Policy Comparison / shadow evaluation | **Complete** | `GET /api/dashboard/shadow-evaluation` (new), `ResultsReader.shadow_evaluation()` (new), rewritten `StrategyComparisonPage.tsx`, 5 backend tests and 5 frontend tests. Exact label **"Shadow evaluation, not experiment data"** is asserted. |
| Real Flagsmith validation for these pages | **Blocked** | No credentials; provider results are still `status=unavailable` with `reason=credentials_not_configured`. No provider value is displayed as local or shadow data. |

### P3-13 detail

The dashboard panel renders a stacked **session-outcome** chart from the new
`GET /api/results/experiments/{id}/outcomes` endpoint, a variant comparison
table, sample size N, realized variant counts/shares, and the intervention
numerator/denominator from `GET /api/results/experiments/{id}`. All values come
from read-only Phase 2 artifacts filtered to `source=experiment`; configured
allocation is shown separately from the observed split, and Flagsmith provider
results remain in their own card. When the source is not `experiment`, the
panel withholds its values. Missing, empty and inconsistent values render as
`—` or explicit unavailable states.

The intervention definition is now shared by session-, variant-, strategy- and
total-level calculations: the numerator is the number of sessions with at
least one denial, BLOCK, VERIFY or ALLOW_WITH_MODIFICATION decision (read from
persisted gateway tool calls, so modified allowances are no longer missed), and
the denominator is the sum of `proposal_count` (eligible decisions). A zero
denominator yields `null` rather than zero. For the final artifact this is
`231 / 420 = 55.0%`, reconciling across totals, strategies and variants.

### P3-15 detail

`SafetyDisclaimer` is a single reusable component mounted once in the shell so
it appears below every route, including experiment/session detail pages. Its
exact wording covers all five required points: the platform provides
security-policy evaluation and enforcement assistance; its decisions are not a
guarantee of complete security; shadow evaluations are simulations that do not
execute tools; experiment results depend on the configurations and data tested;
and human review remains necessary for consequential rollout and rollback
decisions. It uses `role="note"` with an accessible label, a hidden decorative
icon, full-width responsive layout (`w-full max-w-[1600px]`, `sm:px-4`,
`sm:text-xs`), and no page duplicates the disclaimer markup.

### P3-16 detail

The policy comparison page reads shadow data only. It keeps the aggregated
`GET /api/dashboard/shadow-evaluation` report (`source="shadow_evaluation_store"`,
explicit `available`/`unavailable`, experiment/demo rows excluded) and now also
integrates the dedicated P1-13 store through `POST /api/shadow-evaluations`,
`GET /api/shadow-evaluations` and `GET /api/shadow-evaluations/{id}`. A labelled
form submits a proposal with editable example context and contract; the backend
evaluates the identical proposal against permission_only, task_contract and
adaptive_guard without executing a tool. The page shows the three decisions side
by side with status, reason, denied data classes, risk score and explicit "no
tool executed" labels; partial and failed evaluations show no fabricated
decision. Previous evaluations are listed and retrievable by id. The exact label
**"Shadow evaluation, not experiment data"** appears with the form, result and
history. No experiment comparison/results endpoint, Flagsmith provider endpoint
or tool-execution endpoint is called, and creating a P1-13 row does not
invalidate or feed the aggregated report.

### Final verification record

| Check | Result |
| --- | --- |
| `.venv/bin/python -m pytest backend/tests -q` | **1284 passed**, 1 existing Starlette/httpx deprecation warning |
| `npm test -- --run` | **50 passed** in 12 test files |
| `npm run typecheck` | passed (`tsc --noEmit`) |
| `npm run build` | passed (`tsc -b && vite build`) |

These are local, automated results only. They do **not** constitute real
Flagsmith validation; that remains blocked as described in §§6–7.
