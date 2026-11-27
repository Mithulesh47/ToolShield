# ToolShield Phase 3 — Implementation Plan

This plan was produced after inspecting the full repository, `docs/phase2.md`,
`docs/platform-api.md`, the Flagsmith integration, the assignment resolver, the
experiment-run APIs, the SQLModel platform tables, the event emitter, the
session/tool-call/denial APIs and the Phase 2 batch artifacts. The baseline test
suite was executed before any changes: **1,079 passed**.

No original task sheet is present in the repository; a copy was later found at
`~/Downloads/ToolShield A B Testing for AI Agent Guardrails.md`. The user's Phase 3
prompt remains the authoritative requirement source for task IDs. The task sheet
specifies an **equal three-way split** (Round 03), which supersedes the earlier
34/33/33 assumption; see `docs/flagsmith-validation.md`.

## Existing components to reuse (do not rebuild)

| Area | Component |
| --- | --- |
| Enforcement | `backend/app/gateway/` (the only execution authority) |
| Agent | `backend/app/agent/simulator.py`, `llm_agent.py`, `backend/app/llm/` |
| Measurement | `backend/app/classifier/`, `backend/app/analysis/`, goal checkers |
| Experiments | `backend/app/experiment/` runner, balancer, async batch runner, `segment_aggregation.py` |
| Persistence | `backend/app/persistence/` (experiment schema v2) and `backend/app/platform/` (SQLModel schema v1) |
| Assignment | `backend/app/integrations/flagsmith/` contract, local resolver, SDK adapter, config selection |
| API | `backend/app/api/` FastAPI app, DI, seven existing routers |
| Events | `backend/app/platform/services.py::EventEmitter` with idempotency and source validation |
| Results | `backend/app/services/experiment_service.py` (detail/export/reconciliation), `AsyncBatchRunner.report()`, `artifacts/phase2/*.sqlite3`, `artifacts/phase2/*_report.json` |

## New components required

1. **Flagsmith specification + admin client** (`integrations/flagsmith/spec.py`, `admin.py`):
   stable multivariate variant keys, weights, feature/environment discovery,
   feature creation, mv-option creation/update, feature-state allocation update,
   read-back verification and analytics event submission. All credentials come
   from environment variables and are never logged or sent to the frontend.
2. **300-identity validation** (`integrations/flagsmith/validation.py`,
   `demos/flagsmith_validation.py`): local, mocked-Flagsmith and real-Flagsmith
   modes; distribution measurement; repeat-evaluation stability; recorded results.
3. **Metric event mapping + outbox** (`platform/outbox.py`,
   `integrations/flagsmith/metrics.py`): extend the existing `EventEmitter` so a
   persisted event is never lost when Flagsmith is unavailable; idempotent and
   retryable external delivery.
4. **Assignment cache** (`platform/assignments.py`): resolve once per
   `(experiment, identity)`, persist the authoritative assignment and the
   configuration fingerprint used, and refuse silent reassignment.
5. **Platform schema migration v1 → v2**: additive columns and new tables only;
   preserves pilot/final data and existing reports.
6. **Dashboard backend** (`analytics/results_reader.py`, new API routers):
   overview, results, comparison, session explorer, analytics, results reader,
   win probability — all backed by persisted data.
7. **Rollout/rollback** (`platform/rollouts.py`, API router): explicit operator
   approval, state machine, auditable append-only history, external verification.
8. **Angular + TypeScript + PrimeNG frontend** (`frontend/`): dashboard,
   results, comparison, session explorer, analytics, rollout pages.
9. **Docs**: `docs/flagsmith-validation.md`, `docs/demo-script.md`, this plan.

## API changes

Add (never rewrite existing routes):

- `GET /api/dashboard/overview`
- `GET /api/dashboard/experiments/{experiment_id}/results`
- `GET /api/dashboard/experiments/{experiment_id}/comparison`
- `GET /api/dashboard/sessions`, `GET /api/dashboard/sessions/{session_id}`
- `GET /api/dashboard/analytics`
- `GET /api/results/experiments/{experiment_id}`
- `GET /api/results/experiments/{experiment_id}/export?format=json`
- `GET /api/results/experiments/{experiment_id}/win-probability`
- `POST /api/assignments/resolve`
- `POST /api/events/outbox/dispatch`
- `POST /api/rollouts`, `GET /api/rollouts`, `GET /api/rollouts/{id}`,
  `PATCH /api/rollouts/{id}`, `POST /api/rollouts/{id}/approve`,
  `POST /api/rollouts/{id}/start`, `POST /api/rollouts/{id}/pause`,
  `POST /api/rollouts/{id}/rollback`, `GET /api/rollouts/{id}/history`

Existing session/tool-call/event APIs are extended additively (pagination
parameters with safe defaults, richer event names). Error shape is unchanged.

## Database changes

`SCHEMA_VERSION` 1 → 2 with an explicit additive migration:

- `platform_experiments.config_json` (configuration persisted with experiment)
- `platform_assignments` — cached, write-once assignment + config fingerprint
- `platform_experiment_events` — lifecycle events with idempotency
- `platform_outbox_events` — retryable/idempotent external metric delivery
- `platform_rollouts`, `platform_rollout_events` — rollout state + append-only audit

Existing tables, pilot/final artifacts and reports are not deleted or rewritten.

## Frontend architecture

A single Angular standalone-component application under `frontend/`:

- ` core/` typed API services generated from the FastAPI schemas
- `shared/` reusable table, chart, filter, loading/error/empty components
- `pages/` overview, results, comparison, sessions, analytics, rollout
- PrimeNG for tables/charts/dialogs; responsive layout; no secrets in frontend;
  API base URL from `TOOLSHIELD_API_BASE_URL` build/runtime configuration.

## Flagsmith configuration requirements

- SDK evaluation: `TOOLSHIELD_ASSIGNMENT_RESOLVER=flagsmith`,
  `TOOLSHIELD_FLAGSMITH_ENVIRONMENT_KEY`, optional `TOOLSHIELD_FLAGSMITH_API_URL`,
  `TOOLSHIELD_FLAGSMITH_REQUEST_TIMEOUT_SECONDS`.
- Management API: `TOOLSHIELD_FLAGSMITH_API_KEY` (organisation token),
  `TOOLSHIELD_FLAGSMITH_PROJECT_ID`, `TOOLSHIELD_FLAGSMITH_BASE_URL`.
- Flag identity: `TOOLSHIELD_FLAGSMITH_FLAG_NAME` (default
  `toolshield_enforcement_strategy`), `TOOLSHIELD_FLAGSMITH_ENVIRONMENT_REF`.

No credentials are present in this environment. Real external verification is
therefore **not claimed**; the integration is implemented, exercised with
controlled fakes, and the exact verification commands are documented.

## Testing strategy

- Preserve all existing tests; run the full suite after every stage.
- Unit tests: mocked Flagsmith SDK/admin transport, assignment cache,
  outbox retry/idempotency, rollout state machine, win probability statistics.
- Integration tests: API lifecycle with the real backend services and real
  gateway; migration test against copies of the Phase 2 artifacts.
- Frontend: component/service tests with a mocked HTTP layer plus a build check.
- Separate opt-in real Flagsmith validation requiring explicit credentials.

## Completion record

| Stage | Status |
| --- | --- |
| 1 — Flagsmith foundation (P3-01..05, P3-07) | implemented + locally/fake tested; real external verification pending credentials |
| 2 — Persistence & events (P3-06, P3-08, P3-11) | implemented + tested (schema v2 migration verified against pilot artifact) |
| 3 — Dashboard backend (P3-12..16, P3-20, P3-21) | implemented + tested against real persisted artifacts |
| 4 — Dashboard frontend | implemented; production build and 40 unit tests verified (`frontend/README.md`) |
| 5 — Rollout & rollback (P3-17..19) | implemented + tested with a controlled admin client; real flag update pending credentials |
| 6 — Optional agent, polish, demo (P3-22..27) | setup agent implemented + tested; demo script complete; frontend polish delegated with Stage 4 |
