# ToolShield Frontend — API Integration Map

Scope: the React application in `frontend/`. Every field listed below was confirmed against the
running FastAPI app (`backend/app/api/main.py`, `backend/app/api/schemas.py`,
`backend/app/analytics/models.py`) and, where possible, against a live response. There are no
hardcoded metric values in the frontend.

## Shared conventions

* Base URL: `VITE_API_BASE_URL`, default `http://127.0.0.1:8000`.
* Errors: `{"detail": str, "code": str, "errors"?: [...]}`; normalized to `ApiError`.
* Loading: `LoadingState` (skeletons/spinner); empty: `EmptyState`; failure: `ErrorState` with retry.
* TanStack Query keys live in `src/api/queryKeys.ts`; mutations invalidate the affected keys.
* CORS is explicit; the backend now includes Vite's 5173 origins by default.

## Per-page map

### 1. Overview — `/dashboard`

| Concern | Detail |
| --- | --- |
| Endpoints | `GET /api/dashboard/overview`; `GET /api/dashboard/experiments`; `GET /api/dashboard/analytics`; `GET /api/dashboard/sessions?status=completed&limit=5`; `GET /api/dashboard/experiments/{id}/../results` via `/api/results/experiments/{id}`; `GET /api/rollouts` |
| Parameters | Chart scope experiment selector (client state); no request body |
| Response fields | Overview: `total_experiments`, `running_experiments`, `completed_experiments`, `total_sessions`, `task_completion_rate`, `total_denials`, `intervention_count`, `latest_runs[]`, `sources`. Results: `strategies[]`, `task_type_breakdown[]`, `totals`. Analytics: `completion_trends[]` with `denial_count`. |
| Loading | KPI grid shows loading; each activity card has its own loading state |
| Empty | "No chart data", "No runs persisted", "No completed sessions", "No denial records", "No rollouts recorded" |
| Error | Per-card `ErrorState` with retry; no KPI placeholder numbers |
| P3-13 panel | `ExperimentDashboardPanel` reads `GET /api/results/experiments/{id}` for the sample size, realized variant split, variant table and intervention numerator/denominator, plus `GET /api/results/experiments/{id}/outcomes` for the stacked outcome chart. It shows `intervention_count / eligible_decision_count` (intervening sessions per gateway proposal evaluated), labels configured allocation separately from the observed split, and withholds values for non-`experiment` sources. Flagsmith provider results remain in their own labelled card. |

### 2. Experiments — `/experiments`, `/experiments/:experimentId`

| Concern | Detail |
| --- | --- |
| Endpoints | `GET /api/dashboard/experiments`; `GET /api/experiments`; `POST /api/experiments`; `GET /api/results/experiments/{id}`; `GET /api/experiment`; `GET /api/experiment/runs/{id}/results`; `POST /api/experiment/pilot`; `POST /api/experiment/run`; `GET /api/results/experiments/{id}/win-probability` |
| Parameters | List: client-side search, status, sort, pagination (`pageSize=10`) because the backend list has no pagination contract. Execution: `experiment_id`, `task_count`, `seed`, `execution_mode=deterministic`, variants. Creation: `experiment_id`, `name`, `description`, optional `config`. |
| Response fields | Dashboard experiment: `experiment_id`, `name`, `status`, `total_sessions`, `run_id`, `source_db`. Metadata: `id`, `created_at`. Results: `config`, `totals`, `strategies`, breakdowns, fingerprints, `data_source`. Runs: `run_id`, `status`, counts, timestamps. |
| Loading | Table/loading card, detail sections independent |
| Empty | "No experiments", "No matching experiments", "No API-triggered runs", "Experiment not found" |
| Error | Backend error text; creation/execution errors displayed after the response |
| Notes | Persisted pilot/final experiments are not rows in `/api/experiments`; detail looks them up in the metadata list to avoid a spurious 404. Actions are real API calls with typed confirmation. |

### 3. Policy Comparison — `/strategy-comparison`

| Concern | Detail |
| --- | --- |
| Endpoints | `GET /api/dashboard/shadow-evaluation` (aggregated report) plus the dedicated P1-13 store: `POST /api/shadow-evaluations`, `GET /api/shadow-evaluations`, `GET /api/shadow-evaluations/{id}`. Experiment comparison/results and Flagsmith provider endpoints are deliberately not used. |
| Parameters | Report: none. Store: proposal fields plus editable example `security_context` and `task_contract`; list/detail accept `session_id` and evaluation id. |
| Response fields | `ShadowEvaluationReport` as before; `ShadowEvaluation`: `source="shadow"`, `status` (`evaluated`/`partial`/`failed`), `decisions[]` (`strategy`, `status`, `decision`, `reason`, `denied_data_classes`, `risk_score` in `detail`, `executed=false`). |
| Loading/empty/error | Shadow loading; "No shadow evaluation data" when the store is empty/unavailable; "Shadow evaluation unavailable" with retry on API error |
| Interpretation | Exact label **"Shadow evaluation, not experiment data"** shown with the form, result and history. Users submit a proposal that the backend evaluates against all three real policies without executing a tool; decisions, reasons, denied classes, risk score and explicit error/partial states are displayed side by side. Previous evaluations are listed and retrievable by id. Higher completion is never presented as better security or as a Flagsmith result, and P1-13 rows never feed the aggregated experiment-style report. |

### 4. Session Explorer / detail — `/sessions`, `/sessions/:sessionId`

| Concern | Detail |
| --- | --- |
| Endpoints | `GET /api/dashboard/sessions`; `GET /api/dashboard/sessions/count`; `GET /api/dashboard/sessions/{id}` |
| Parameters | `experiment_id`, `variant`, `task_type`, `agent_profile`, `source`, `status`, `search`, `limit`, `offset` |
| Response fields | Summary: `id`, `experiment_id`, `identity_id`, `variant`, `source`, `status`, `started_at`, `task_id`, `task_type`, `agent_profile`, `task_success`, `goal_checks_passed`. Detail adds `tool_calls[]` (tool, operation, normalized route/hash, decision, executed, denial reason, timestamp), `events[]` (name, source, payload, timestamp), `check_results`, `behavior_labels`, `final_outcome`, aggregate `result`. |
| Loading/empty/error | Independent states; "No sessions found", "Session not found", tool-call/event/check empty states |
| Decision colors | ALLOW / ALLOW_WITH_MODIFICATION green, BLOCK red, VERIFY amber |

### 5. Analytics — `/analytics`

| Concern | Detail |
| --- | --- |
| Endpoints | `GET /api/dashboard/analytics?experiment_id=`; `GET /api/results/experiments/{id}` for cross-segment aggregates |
| Parameters | Experiment (backend filter), variant and task type (client-side over persisted cross segments) |
| Response fields | `total_sessions`, `successful_sessions`, `task_completion_rate`, `completion_trends[]`, `strategy_comparison[]`, `task_type_breakdown[]`, `agent_profile_breakdown[]`, `behavior_classifier_counts`, `intervention_count`, `goal_check_failure_count`, `experiment_summaries[]` |
| Loading/empty/error | Loading, chart empty states, verbatim API error |
| Limitations | The backend exposes no date-range parameter or run timestamps in analytics, so no date control is shown. Strategy/behavior aggregates cannot be re-filtered by the backend; the UI labels cross-segment charts as derived from the persisted report. |

### 6. Rollouts — `/rollouts`

| Concern | Detail |
| --- | --- |
| Endpoints | `GET /api/rollouts`; `POST /api/rollouts`; `PATCH /api/rollouts/{id}` (API retained); `POST .../request-approval`, `.../approve`, `.../start`, `.../pause`, `.../rollback`; `GET .../history` |
| Parameters | Create: `experiment_id` (must exist in platform metadata), flag, strategies, percentages, rationale, operator, evidence. Actions: `approved: true` (added by the API layer for approve/start), `actor`, `reason`, `expected_target_percentage` for start. |
| Response fields | `status`, `approval_status`, strategies, percentages, flag, fingerprints/version, timestamps, and audit events (`action`, `actor`, `reason`, `from_state`, `to_state`, `external_verified`). |
| Loading/empty/error | Register loading, "No rollouts", dialog errors from backend |
| Confirmation | Typed target percentage for start; typed `ROLLBACK` for rollback; actor and reason on every action; exact configuration change displayed before confirmation. |

### 7. Rollback History — `/rollbacks`

| Concern | Detail |
| --- | --- |
| Endpoints | `GET /api/rollouts` then `GET /api/rollouts/{id}/history` for each |
| Parameters | None |
| Response fields | Audit events with `action` (`rolled_back` / `paused`), `actor`, `reason`, `created_at`, `external_verified`; rollout's `current_strategy` (restored) and `proposed_strategy` (previous). |
| Loading/empty/error | Loading histories, "No rollbacks recorded", per-history error |
| Notes | No dedicated list-rollbacks endpoint exists; rows are derived from the append-only history. Historical rows are never modified. |

### 8. Settings — `/settings`

| Concern | Detail |
| --- | --- |
| Endpoints | `GET /health`; `GET /api/assignments`; `GET /api/events/outbox`; `GET /api/results/experiments/{id}` |
| Parameters | Experiment selector for configuration display |
| Response fields | `status`, `schema_version`; assignments (fingerprints, resolver version, timestamps); outbox (target, status, attempts); persisted `config` (strategies, profiles, execution mode, source, prompt/fingerprints) |
| Loading/empty/error | Query states shown inline |
| Never shown | API keys, LLM credentials, database credentials, internal secrets. Flagsmith configuration status is explicitly labelled as not exposed by the backend. |

## Missing backend contracts and smallest proposed additions

None of these were silently faked; the UI either omits the control or derives the view from an
existing endpoint with an explicit label.

1. **Session detail tool-call arguments.** `SessionDetail.tool_calls` contains `normalized_route`
   and `normalized_args_hash` but no argument values. Proposed additive field:
   `arguments_summary: dict[str, Any] | None`, redacted by the existing gateway.
2. **Per-checker expected/actual/reason.** `check_results` is `dict[str, bool]` and the aggregate
   result has only `goal_failure_reason`. Proposed additive field: `check_details: list[{checker_name,
   passed, failure_reason, expected_value, actual_value}]` serialized from the existing
   `GoalCheckResult` model.
3. **Recent denials list / timestamps.** No endpoint returns a chronological denial feed or run
   timestamps. Overview uses `completion_trends[].denial_count` by run and labels it "denial
   activity". Proposed: `GET /api/denials/recent?limit=&offset=` returning decision, reason,
   session id and timestamp from persisted tool calls.
4. **Date-range analytics filter.** Analytics and results endpoints expose no date parameters.
   Proposed optional `from`/`to` query parameters on `/api/dashboard/analytics` applied to run
   start times.
5. **Rollback list.** No `GET /api/rollbacks`; derived from rollout history today. A dedicated
   endpoint returning `{id, rollout_id, actor, reason, restored_strategy, created_at,
   external_verified}` would remove N+1 history reads.
6. **Flagsmith configuration status.** No endpoint reports connection/feature-flag status.
   Proposed read-only `GET /api/integrations/flagsmith/status` returning `{configured,
   resolver, flag_name, environment_key_present: bool}` with no secret values.

### Backend changes actually made for this frontend

* `backend/app/api/main.py`: include Vite dev origins in the default CORS allow-list (no wildcard).
* `backend/app/api/routes/dashboard.py` and `backend/app/analytics/results_reader.py`: add
  optional `task_type` and `agent_profile` filters to dashboard session list/count. These are
  additive query parameters used by the Session Explorer; no business logic changed.
* `docs/platform-api.md`: CORS documentation updated.

Full backend suite after these changes: **1148 passed**.
