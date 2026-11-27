# ToolShield Phase 3 — Flagsmith Validation (P3-01 … P3-08, P3-17 … P3-21)

**Status: external validation is BLOCKED by missing credentials.** No
`TOOLSHIELD_FLAGSMITH_*` variables are set in this environment, no browser
session is logged into Flagsmith, and no Flagsmith MCP server is connected.
Therefore no real flag was created, no real Flagsmith assignment was requested,
and no metric event was sent. Nothing in this document presents a local or fake
result as external validation.

P3-06 (source schema), P3-07 (assignment-backed session lifecycle) and P3-08
(event emitter/receipts) are implemented and tested with **mocked** Flagsmith
clients/transports. They are not externally verified: the code paths are ready
for a credentials-backed run. The audited API surface was checked against the
**live** Flagsmith OpenAPI document
(`https://api.flagsmith.com/api/v1/swagger.json`, retrieved 2026-11-27) and the
Flagsmith source on GitHub. Those are documentation/capability checks, **not**
account-level validations.

## 1. What already existed (inspected, not rebuilt)

| Component | File | Reused for this work |
| --- | --- | --- |
| Assignment contract, fingerprints | `backend/app/integrations/flagsmith/models.py` | unchanged |
| Local resolver | `backend/app/integrations/flagsmith/local.py` | unchanged |
| SDK adapter (one identity evaluation per call) | `backend/app/integrations/flagsmith/adapter.py` | unchanged |
| Provider config / resolver selection | `backend/app/integrations/flagsmith/config.py` | unchanged |
| Flag spec (three variants, equal three-way split) | `backend/app/integrations/flagsmith/spec.py` | allocation corrected to 33.34/33.33/33.33 |
| Management API client | `backend/app/integrations/flagsmith/admin.py` | extended (verified below) |
| Metric mapping / outbox | `backend/app/integrations/flagsmith/metrics.py`, `backend/app/platform/outbox.py` | extended (receipt parsing) |
| 300-identity validation | `backend/app/integrations/flagsmith/validation.py`, `backend/app/demos/flagsmith_validation.py` | extended (strict external mode) |
| Persisted rollout history | `backend/app/platform/rollouts.py` | unchanged |
| Session lifecycle + source schema | `platform/experiment_sessions.py`, `platform/models.py`, `platform/database.py` | added in P3-06/07 (schema v3) |
| Event/delivery receipts | `platform/outbox.py`, `integrations/flagsmith/metrics.py` | extended in P3-08 |

No second Flagsmith client, configuration system, event store, or feature flag
was introduced.

## 2. P3-01 — Multivariate flag

**Flag name:** `toolshield_enforcement_strategy`
**Flag ID:** **not available** — the real flag has not been created or read
because organisation-token/project credentials are absent. The numeric feature
id is now captured by `FlagStateSnapshot.feature_id` and written to validation
reports as `flag_id` as soon as a real run happens.

The original task sheet was found outside the repository at
`~/Downloads/ToolShield A B Testing for AI Agent Guardrails.md` (both copies
are identical). Round 03 states: **"Equal three-way split across all
participants. Each participant (human or scripted) gets a stable identity so
they always see the same variant."** Round 01 names the flag and its three
variants; Round 02 names `safe_task_completed` as the primary metric.

The previous implementation used 34/33/33 and its documentation incorrectly
called that an arbitrary configuration choice. It is now corrected to the
closest equal three-way split that still totals exactly 100% (Flagsmith stores
allocations as floats):

| Variant key | Strategy value | Configured allocation |
| --- | --- | --- |
| `ts_permission_only_v1` | `permission_only` | 33.34% |
| `ts_task_contract_v1` | `task_contract` | 33.33% |
| `ts_adaptive_guard_v1` | `adaptive_guard` | 33.33% |

The 0.01 pp rounding remainder is assigned deterministically to the first
(baseline) variant. No equal-sized groups are assumed for the local resolver;
the real distribution must be read back from Flagsmith.

`FlagsmithAdminClient.configure_flag()` only discovers/creates the named feature
and its three stable multivariate options; it never deletes or rewrites other
flags. `verify_flag_state()` reads the state back and checks enabled status,
exact keys, values and allocations.

**Blocked:** run the opt-in provisioning command from §7 once credentials are
set. Until then P3-01 is *implemented but not externally verified*.

## 3. P3-02 — 300-identity assignment test

Implemented in `validate_assignments()` and the demo CLI. Each of 300 unique
throwaway identities (`toolshield-validation-00000` … `-00299`) is evaluated
**twice** through the real SDK adapter; validity and repeatability are checked
per identity, counts and realised ratios are computed, and deviations are
measured against the distribution read from the Management API.

`externally_verified` is now set to `true` only when **all** of these hold:

* `--resolver flagsmith` was used (real SDK evaluation);
* the flag state was read/verified through the Management API;
* exactly 300 identities were evaluated twice (600 SDK evaluation calls);
* all 300 valid, all 300 stable, every record reports source `flagsmith`;
* no records were omitted with `--no-records`.

### Result actually executed here (local resolver only)

`artifacts/phase3/flagsmith-validation-local.json`:

| Field | Value |
| --- | --- |
| mode | `local` |
| identity_count | 300 |
| valid_count | 300 |
| stable_count | 300 |
| distribution | `permission_only` 104, `task_contract` 105, `adaptive_guard` 91 |
| realised ratios | 0.347 / 0.350 / 0.303 |
| configured ratios | 0.3334 / 0.3333 / 0.3333 (equal three-way) |
| deviations beyond 5 pp | none |
| `externally_verified` | `false` |
| `external_sdk_evaluated` | `false` |

This proves only local determinism. **No real Flagsmith assignment has been
checked.** The real-mode report path is
`artifacts/phase3/flagsmith-validation-flagsmith.json` (not created yet).

## 4. P3-03 — Primary metric `safe_task_completed`

### Supported configuration workflow (verified against live OpenAPI + source)

Flagsmith Experimentation is Beta. A metric is an environment-level object:

```json
{
  "name": "safe_task_completed",
  "description": "...",
  "aggregation": "occurrence",
  "direction": "up",
  "definition": {"version": 1, "event": "safe_task_completed"}
}
```

`definition.version=1` requires a non-empty `event` string; this was confirmed
in Flagsmith's `api/experimentation/metric_definitions.py`. The metric is then
attached to an experiment as `metrics: [{"metric": <id>, "expected_direction":
"increase"}]`. There is no `primary` field in the API: a single attached metric
is the experiment's primary metric. The experiment creation payload also
requires `experiment_rollout` (enabled, percentage, feature value, multivariate
values, optional one-segment audience). Creating/starting an experiment is an
operator decision and is deliberately **not** done by the validation CLI.

`FlagsmithAdminClient.ensure_experiment_metric()` finds the metric by exact
name, creates it if absent, and reads it back. If a same-named metric has a
different definition it raises a conflict instead of overwriting it.

### Test event (template; NOT sent)

`--test-event` submits one uniquely keyed probe with this shape (epoch
**milliseconds** — seconds are rejected by Flagsmith, fixed in `metrics.py`):

```json
{
  "event": "safe_task_completed",
  "feature_name": "toolshield_enforcement_strategy",
  "identifier": "toolshield-metric-probe-<uuid4>",
  "timestamp": <epoch milliseconds>,
  "value": 1.0,
  "traits": {
    "experiment_id": "flagsmith-metric-probe",
    "variant": "permission_only",
    "source": "validation",
    "probe_id": "<uuid4>"
  },
  "metadata": {"idempotency_key": "flagsmith-metric-probe:<uuid4>"}
}
```

**Event evidence actually recorded:** none. No identity, timestamp or provider
receipt can be recorded until a real run is possible.

When run, the report stores the exact payload, identity, ISO timestamp, and the
`POST /api/v1/events/` receipt (`accepted`, `rejected`). A 202 with `accepted=0`
or any rejected event is treated as a failure; an HTTP status alone is not
accepted as ingestion proof. Locally persisted `EventEmitter` rows are never
counted as proof of external ingestion.

**Dashboard verification remains manual.** The API exposes no endpoint that
returns individual ingested experimentation events. Documented external checks
are:

* `GET /api/v1/environments/{key}/warehouse-connections/` → event counters and
  `last_event_received_at`;
* `GET /api/v1/environments/{key}/warehouse-connections/{id}/events/` → distinct
  event names (not individual rows);
* `GET /api/v1/environments/{key}/experiments/{id}/exposures/` and `/results/`
  → `null` until computed; refresh is rate-limited (≥5 min);
* Flagsmith dashboard: warehouse card and the experiment's Exposures/Results
  panels.

The CLI records these read-only counters as `metric.warehouse` when available.
It always sets `dashboard_appearance_verified=false`; a human must confirm the
dashboard before that field can be changed.

## 5. P3-04 — API / CLI / MCP capability audit

Statuses below are explicit: **tested** means against a live ToolShield-owned
configuration in this run (none); **audited** means verified from the live
OpenAPI specification / Flagsmith source, not executed; **controlled-fake
tested** means exercised by the backend test suite with a fake transport.

| Capability | Flagsmith API (Management + Flags) | Flagsmith CLI v2 | Flagsmith MCP |
| --- | --- | --- | --- |
| Create/configure multivariate flag | Supported; audited (feature + mv-option + feature-state endpoints); controlled-fake tested in `admin.py` tests | Supported; audited (`feature create --variants`, `feature variant …`, `flag update --weight`). Not installed in this environment | Supported; audited (`create_feature`, mv-option tools, `update_environment_feature_state`). Not connected here |
| Read experiment configuration/results | Supported (Beta); audited (`GET .../experiments/`, `/{id}/`, `/results/`, `/exposures/`, metric CRUD); read helpers implemented | No native experiment command; only via raw `flagsmith api <path>` | Supported (Beta); audited (`list/get_experiment`, results/exposures/metric tools); deliberately MCP-exposed |
| Segment / control rollout | Supported; audited (segment CRUD, segment overrides, experiment audience, percentage and variant weights) | Supported for segments and flag states; experiment rollout only via raw API | Partially supported: segments and inline rollout at experiment **creation** only; `update_experiment` changes name/hypothesis only |
| Apply rollout changes | Supported; audited (`PATCH .../experiments/{id}/rollout/`, `POST .../start/`, `/pause/`, `/complete/`, feature-state/version publish) | Flag weights via `flag update`; experiment start/rollout only via raw API | **Unsupported** for experiment rollout: `start`, `pause`, `complete`, `rollout` are deliberately not MCP-tagged |
| Roll back a rollout | **No first-class rollback endpoint.** Restore the saved prior allocation via `PATCH` / publish an earlier feature version; `complete` with `rollout_decision=control\|disable` removes the experiment override | No rollback command; re-apply an earlier state | No rollback tool; only general feature-state/version writes |

Additional distinctions:

* **Supported and tested (live account):** none.
* **Supported but not tested:** all API operations above (audited against the
  live OpenAPI/Swagger and source), CLI and MCP capabilities (documented only;
  CLI binary absent, MCP server not configured here).
* **Requires manual dashboard interaction:** confirming the metric appears in
  Experimentation, inspecting Exposures/Results panels, creating/starting an
  experiment, and any rollback decision that a version-publish API cannot
  express unambiguously.
* **Requires permissions/credentials not available:** all organisation-token
  Management API calls, all SDK evaluation calls, all `POST /api/v1/events/`
  calls, CLI authentication, MCP authentication.
* Experimentation is Beta and needs a connected warehouse; managed Flagsmith
  warehouse is Cloud-only, BYO warehouses require paid plans on Cloud, and
  self-hosted requires `EXPERIMENTATION_ENABLED=true`. Granular API-token RBAC
  is a paid feature.

Sources: <https://docs.flagsmith.com/integrating-with-flagsmith/flagsmith-api-overview/management-api/>,
<https://api.flagsmith.com/api/v1/swagger.json>,
<https://docs.flagsmith.com/integrating-with-flagsmith/CLI>,
<https://docs.flagsmith.com/integrating-with-flagsmith/mcp-server>,
<https://github.com/Flagsmith/flagsmith/blob/main/mcp/src/flagsmith_mcp/server.py>,
<https://github.com/Flagsmith/flagsmith/blob/main/api/experimentation/views.py>,
<https://docs.flagsmith.com/experimentation/create-an-experiment>,
<https://docs.flagsmith.com/experimentation/connect-a-warehouse/>,
<https://docs.flagsmith.com/experimentation/analyse-an-experiment>.

## 6. Authentication, permissions and secret hygiene

| Variable | Purpose | Needed for |
| --- | --- | --- |
| `TOOLSHIELD_ASSIGNMENT_RESOLVER` | `local` (default) or `flagsmith` | real SDK assignment |
| `TOOLSHIELD_ALLOW_LOCAL_ASSIGNMENT` | opt-in `1`/`true`/`yes` | explicitly allows local assignments; never presented as real Flagsmith assignment |
| `TOOLSHIELD_FLAGSMITH_ENVIRONMENT_KEY` | client-side SDK key / event auth header | evaluation, `/api/v1/events/`, environment-scoped API paths |
| `TOOLSHIELD_FLAGSMITH_API_URL` | optional self-hosted API base URL | evaluation/events |
| `TOOLSHIELD_FLAGSMITH_REQUEST_TIMEOUT_SECONDS` | SDK/events timeout | evaluation/events |
| `TOOLSHIELD_FLAGSMITH_API_KEY` | organisation Master API key | Management API provisioning/reads |
| `TOOLSHIELD_FLAGSMITH_PROJECT_ID` | project containing the flag | Management API |
| `TOOLSHIELD_FLAGSMITH_BASE_URL` | management base URL (default `https://api.flagsmith.com/`) | self-hosted Management API |
| `TOOLSHIELD_FLAGSMITH_ADMIN_TIMEOUT_SECONDS` | management timeout | Management API |
| `TOOLSHIELD_FLAGSMITH_FLAG_NAME` | flag name override | all |
| `TOOLSHIELD_FLAGSMITH_ENVIRONMENT_REF` | opaque environment label in fingerprints | all |

Credentials are read from the environment at construction time, held as
`SecretStr`, redacted from errors/logs and never persisted or sent to the
frontend. **No secret value appears in this document or any committed file.**
Minimum Management API permission: read/create features, multivariate options
and feature states in the selected project, plus experiment-metric read/create
and experiment/warehouse read. Enterprise/Scale-Up or self-hosted Enterprise is
needed for granular RBAC; otherwise an organisation token is required.

## 7. Exact manual operations still required

1. In Flagsmith: **Organisation Settings → API Access**, create an organisation
   API token with the permissions above.
2. Find the project id and the environment client-side key in the dashboard.
3. Export the variables from §6 in the shell running ToolShield (never commit
   them).
4. Ensure the environment has an Experimentation warehouse connection; wait for
   it to report `connected`.
5. Run the opt-in validation commands below.
6. Open the Flagsmith dashboard, confirm the three variants and the metric, and
   inspect the Exposures/Results panels for the probe identity.

```bash
source .venv/bin/activate

# P3-01 + P3-02 + P3-03 in one credentials-backed run (all steps opt-in).
python -m backend.app.demos.flagsmith_validation \
  --resolver flagsmith --count 300 \
  --provision --ensure-metric --test-event \
  --output artifacts/phase3/flagsmith-validation-flagsmith.json

# Development-only local check (never externally verified).
python -m backend.app.demos.flagsmith_validation \
  --resolver local --count 300 \
  --output artifacts/phase3/flagsmith-validation-local.json
```

The report is reproducible: the same identity prefix/count and the recorded
`validated_at` identify the run. Exclude the report from version control if the
account is not a throwaway environment; it contains identities and flag
configuration (no secrets).

## 8. Limitations and unresolved issues

* **No real external validation has been performed.** Flag ID, metric ID, event
  identity/timestamp/receipt and realised Flagsmith distribution are unknown.
  No real experiment session assignment and no real metric delivery has run.
* The local resolver result (104/105/91) says nothing about Flagsmith's hashing
  or its actual live allocation.
* No MCP server or CLI binary is available in this environment; their
  capabilities are documented/audited only.
* No API endpoint lists individual ingested events or certifies dashboard
  visibility; manual dashboard inspection is unavoidable for P3-03.
* The probe event is written to the real environment; use a throwaway
  environment or filter by `probe_id` before analysing results.
* Flagsmith's `POST /api/v1/events/` rejects timestamps older than 10 days or
  more than 24 h in the future, bodies over 2 MiB, and custom `$`-prefixed
  event names.
* ToolShield's FastAPI app still has no operator authentication; rollout
  approval is an audited convention, not access control. The P3-17 workflow
  enforces separate, mandatory approval/apply operations and records actors,
  but the actor strings cannot be authenticated without adding auth.

## 9. P3-06 / P3-07 / P3-08 implementation status

* **P3-06 (schema/source):** complete. Every SQLModel platform table now has a
  shared `source` column (`experiment`/`demo`/`shadow`); the old assignment
  provenance value is preserved as `resolver_source`. Migration v2 → v3 is
  additive and was verified against `artifacts/phase2/pilot.sqlite3` and a
  purpose-built v2 database. Source isolation/persistence tests are in
  `backend/tests/platform/test_source_tracking.py`.
* **P3-07 (assignment):** complete with mocked SDK responses. Each new
  experiment session gets a unique Flagsmith identity (`toolshield-<uuid4>`),
  the identity carries the `source=experiment` trait, the strategy is evaluated
  once and cached, and provenance is persisted on the session. Fail-closed
  behaviour covers missing/disabled flags, invalid variants, provider errors,
  timeouts, config changes and an unopted local resolver. Tests:
  `backend/tests/integrations/flagsmith/test_assignment_lifecycle.py` and
  `backend/tests/api/test_experiment_sessions_api.py` (all mocks).
* **P3-08 (events):** complete with mocked transport/receipts. One event per
  metric per session, strict `source=experiment` external eligibility, payload
  validation, epoch-millisecond timestamps, explicit
  `accepted`/`rejected`/`uncertain` receipts, idempotent retries and a clear
  separation between local persistence and external delivery. Tests:
  `backend/tests/integrations/flagsmith/test_experiment_event_emitter.py`.
* No real account operation was executed for any of these tasks.

## 10. Exact next steps (do not claim success before a real run)

* **Verify P3-07 externally:** set `TOOLSHIELD_ASSIGNMENT_RESOLVER=flagsmith`
  plus the environment key, rerun the 300-identity command **without**
  `--provision/--test-event`, confirm `externally_verified=true`, then use
  `POST /api/experiment-sessions` against the live flag and verify the stored
  assignment fingerprint and `externally_assigned=true`. Never set
  `TOOLSHIELD_ALLOW_LOCAL_ASSIGNMENT` for a real experiment run.
* **Verify P3-08 externally:** after P3-03 has produced a valid receipt, emit
  `safe_task_completed` through the experiment session flow, call
  `POST /api/events/outbox/dispatch`, then check warehouse counters, experiment
  exposures/results and the dashboard panels. Record the event id, identity,
  timestamp and receipt; a local event row alone is never delivery evidence.
* **P3-17 — rollout/rollback against the real flag (code complete, mocked
  only):** create a proposal from `read_flag_state()`, inspect the exact diff,
  approve it as a separate request, then apply with `set_allocation()`; both
  snapshots and every transition are audited. Flagsmith has no first-class
  rollback endpoint: `restore_flag_state()` explicitly writes the saved
  allocation and enabled state back via the documented feature-state PATCH and
  verifies the read-back before `rolled_back`. A provider timeout leaves the
  rollout `uncertain`, never `applied`. Keep rollout approval manual and add
  authentication before production use. For a real run, set credentials, create
  a proposal, confirm the diff out of band, approve, apply, then roll back and
  inspect the flag in the Flagsmith dashboard manually.

## 11. Test commands

```bash
# All Flagsmith interactions below are mocked/offline; none contact a real account.
# Counts in comments are the totals at that stage; see docs/phase3-final-report.md §10 for current totals.
.venv/bin/python -m pytest backend/tests -q                         # 1267 passed at P3-17/P3-18 stage
python -m pytest backend/tests/integrations/flagsmith -q
python -m pytest backend/tests/platform/test_rollout_workflow.py -q  # 26 mocked rollout tests
python -m pytest backend/tests/api/test_rollout_proposals_api.py -q  # 11 mocked HTTP tests
python -m pytest backend/tests/platform/test_source_tracking.py -q
python -m pytest backend/tests/api/test_experiment_sessions_api.py -q
python -m backend.app.demos.flagsmith_validation --resolver local --count 300
cd frontend && npm test -- --run                                    # 42 passed at P3-17/P3-18 stage
```

The real-mode commands in §7 remain opt-in and have not been executed.

## 12. P3-19 / P3-20 — results reader and dashboard integration

**External status is still BLOCKED by the same missing credentials.** The work
below is implemented and covered only by **mocked** provider tests. No real
experiment, exposure, result, receipt or warehouse counter was read from a
ToolShield-owned Flagsmith account.

### Capability audit refreshed against the live specification (2026-11-27)

Re-checked against `https://api.flagsmith.com/api/v1/swagger.json` and the
Flagsmith GitHub source (`api/experimentation/views.py`, `serializers.py`,
`services.py`, `stats.py`, `dataclasses.py`). These are **documentation/capability
checks, not account-level validations**.

Verified GET operations used by the new reader (Beta, audited, not live-tested):

| Operation | Purpose |
| --- | --- |
| `GET /api/v1/projects/{id}/features/?search=...` | resolve the flag's numeric feature id |
| `GET /api/v1/environments/{key}/experiments/` | discover experiments for that flag |
| `GET /api/v1/environments/{key}/experiments/{id}/` | read experiment configuration, feature, metrics, status |
| `GET /api/v1/environments/{key}/experiment-metrics/` + `GET /api/v1/environments/{key}/experiments/{id}/metrics/` | find `safe_task_completed` and confirm it is attached |
| `GET /api/v1/environments/{key}/experiments/{id}/results/` | provider-computed statistics |
| `GET /api/v1/environments/{key}/experiments/{id}/exposures/` | provider-computed exposure counts |
| `GET /api/v1/environments/{key}/warehouse-connections/` + `.../{id}/events/` | read-only ingestion counters and event names |

The live OpenAPI schema documents `/results/` and `/exposures/` as returning an
`Experiment` object, but the Flagsmith view source returns an **envelope**:
`{"results": {"as_of", "last_error_at", "refresh_requested_at", "payload",
"is_final"} | null}` and `{"exposures": {…} | null}`. The reader accepts the
envelope (and a bare object for compatibility) and treats `null` as *not yet
computed*. Refresh endpoints (`/results/refresh/`, `/exposures/refresh/`) are
rate-limited (≥5 min) and are deliberately **not** called.

Provider result payloads contain per-metric variant totals (`n`, `sum`,
`sum_squares`) and inference (`lift`, `ci_low`, `ci_high`, `chance_to_win`), plus
`exposures_timeseries` and `srm_p_value`. ToolShield only **reads** these values:
it does not recompute a probability, a confidence interval or a conversion rate.
`chance_to_win` is exposed only when the metric id, experiment id and feature id
all match the configured flag and `safe_task_completed` metric; otherwise the
state is `incomplete`, `pending`, `malformed` or `unavailable` and the
probability is `null`. Zero values reported by the provider remain zero values;
`null`/missing data is never converted to zero.

### P3-19 implementation

* New `backend/app/integrations/flagsmith/results.py` with typed, frozen
  provider snapshots (`ProviderResults`, `ProviderWinProbability`,
  `ProviderVariantResult`), explicit statuses
  (`available`/`pending`/`incomplete`/`malformed`/`unavailable`), source
  (`flagsmith_management_api`), UTC retrieval timestamp and a
  `validation_mode` (`live` or `mocked`).
* `FlagsmithAdminClient` gained only read helpers: `get_experiment_exposures()`
  and `get_experiment_metric()`, plus a distinct `FlagsmithAPITimeoutError`.
  No flag, metric, experiment, rollout or warehouse configuration is written.
* A short-lived in-process cache (default 5 minutes) keeps the original
  retrieval timestamp; errors are not cached. All results are read-only.
* Manual dashboard inspection of the Exposures/Results panels remains required;
  every non-`available` snapshot carries that warning.

### P3-20 implementation

* New `backend/app/integrations/flagsmith/ingestion.py` correlates the **real
  provider receipt** recorded by `OutboxDispatcher` (status, accepted count,
  rejected count) with read-only warehouse counters and event names. A local
  event or outbox row alone is never treated as ingestion evidence.
* Event identity (`identifier` == session identity) and
  `assignment_fingerprint` (metric trait == persisted session value) are
  checked explicitly; mismatches produce a `mismatch` state. Demo/shadow rows
  are counted separately and force an `isolation_violation` state; they can
  never contribute to a verified experiment delivery.
* New read-only API contracts: `GET /api/results/flagsmith` and
  `GET /api/dashboard/flagsmith` (provider results + ingestion evidence).
  No credential is ever exposed; missing credentials produce HTTP 200 with an
  explicit `unavailable` state rather than a local or fabricated probability.
* The React dashboard now shows a small provider-results card with source,
  UTC retrieval timestamp, mocked-data badge where applicable, an explicit
  unavailable state and an ingestion status line. The existing locally
  calculated Bayesian comparison on the experiment detail page was relabelled
  "Local Bayesian comparison (not Flagsmith)"; its values are never presented
  as provider results. No frontend was rebuilt from scratch.

### What remains for real verification

1. Set the credentials from §6 and create/start a real experiment for the flag
   (manual operator action; no ToolShield code does this).
2. Run a session with `TOOLSHIELD_ASSIGNMENT_RESOLVER=flagsmith`, emit
   `safe_task_completed`, call `POST /api/events/outbox/dispatch`, and confirm a
   verified receipt.
3. Call `GET /api/dashboard/flagsmith`: `results.status` must be `available`
   from provider statistics and `ingestion.status` `verified` from provider
   counters; record experiment id, feature id, metric id, event identity,
   assignment fingerprint and retrieval timestamp.
4. Inspect the Flagsmith Exposures/Results panels manually; no API certifies
   dashboard appearance. Only then may the results be called externally
   verified. Until that run, P3-19 and P3-20 are **code-complete but not
   externally verified**.

## 13. P3-17 / P3-18 — approval-controlled rollout and React page

**External status: not validated against a real account.** Every rollout test
uses the in-memory `MockedRolloutAdmin` or a mocked Management API transport;
no real feature state was read or written.

### Audited surface actually used

The workflow calls only the Management API operations already audited in §5:

1. Feature/mv-option/feature-state discovery via `read_flag_state()`;
2. `PATCH /api/v1/features/featurestates/{id}/` via `update_feature_state()`
   (used by both `set_allocation()` and `restore_flag_state()`);
3. provider read-back via `read_flag_state()` and `verify_flag_state()`.

No experiment `start`/`pause`/`complete`/`rollout` endpoint and no undocumented
endpoint is used. No other feature flag is written.

### Rollback limitation

Flagsmith has **no first-class rollback endpoint** (§5). Restore is implemented
as an explicit write of the saved original configuration: the exact saved
allocation percentages and `enabled` value for the one feature, followed by a
read-back verification. ToolShield does **not** restore provider feature-version
history, descriptions or other metadata. If a future Flagsmith version-publish
API can unambiguously select the prior version, that would be a separate
enhancement; this implementation never claims to have used it.

### Safety properties covered by mocked tests

* proposal and approval perform provider **reads only**; the mocked write list
  stays empty until the explicit apply request;
* the diff is generated from the normalised live snapshot and the exact
  computed allocation (no rounding, no locally invented "after" state);
* live configuration drift blocks approval/apply before any write;
* unapproved apply, duplicate apply, rollback-before-apply and duplicate
  rollback are rejected with `409 rollout_invalid_transition`;
* conditional database updates make concurrent approval/application single-winner;
* provider rejection yields `failed`, timeout yields `uncertain`, and neither
  persists a verified after-snapshot;
* append-only audit events record every transition with actor, reason and
  provider-verification flag;
* the React page shows flag name, current/proposed configurations, exact diff,
  creator, approver, application and rollback status, and audit history;
  approval and application have separate typed confirmations.

### Real verification still required

With real credentials: create a proposal on a throwaway project, confirm the
exact diff manually, approve, apply, read the flag state in the Flagsmith
dashboard, roll back, and confirm the dashboard shows the saved allocation.
Only then may the rollout be described as externally verified. P3-17 and P3-18
are **complete in code but not externally verified**.

## 14. P3-21 — end-to-end rollout and rollback validation

**Overall status: EXTERNALLY BLOCKED at Step 2.** No live Flagsmith flag was
read, created, written or rolled back. No mocked result is presented as
external completion. The code implementation was inspected and reused; the
missing validation tooling was added and is covered by automated tests.

### 14.1 Exact status for every task step

| Step | Status | Evidence |
| --- | --- | --- |
| 1. Inspect existing implementation | **PASS** | §14.2 — exact live configuration contract, audited API surface and safety checks identified in code; nothing was rebuilt. |
| 2. Prepare a controlled test | **BLOCKED** | No credentials, no `.env`, no Flagsmith MCP server, no logged-in browser session and no Flagsmith CLI. Preflight exited 3 and reported the three missing variable *names* in `artifacts/phase3/rollout-validation-preflight-blocked.json`. Stopped before any external call or mutation. |
| 3. Execute the rollout | **BLOCKED** | No live proposal, approval, apply or read-back was executed. The full sequence was exercised only against the labelled in-memory fake (§14.4). |
| 4. Execute rollback | **BLOCKED** | No live restore or live read-back comparison was executed. Mocked restore evidence is in §14.4 and is explicitly not external proof. |
| 5. Failure handling | **BLOCKED** | No live operation failed because no live operation ran. Rejected and uncertain provider results are covered by automated mocked tests (§14.5) and never reported as success. |
| 6. Automated regression | **PASS** | §14.6 — 1,277 backend tests, 149 Flagsmith integration tests, 26 workflow tests, 11 rollout API tests, 43 frontend tests, typecheck and build. |
| 7. Documentation | **PASS** | This section and `docs/phase3-final-report.md` §9. |

### 14.2 Inspected implementation and exact live configuration contract

| Component | File | What the validation relies on |
| --- | --- | --- |
| `RolloutWorkflowService` | `backend/app/platform/rollout_workflow.py` | `propose` → `approve` → `apply` → `rollback`; only `apply` writes; `rollback` calls the same proposal's saved snapshot. |
| `FlagsmithAdminClient` | `backend/app/integrations/flagsmith/admin.py` | `read_flag_state()` (GET feature/mv-options/feature state), `set_allocation()`, `restore_flag_state()`. |
| `restore_flag_state()` | `admin.py:650–694` | `PATCH /api/v1/features/featurestates/{id}/` writing saved allocation **and** `enabled`, then a mandatory provider read-back via `read_flag_state()`/`verify_flag_state()`. Flagsmith has no first-class rollback endpoint. |
| Proposal / audit tables | `backend/app/platform/models.py`, `database.py` (schema v4) | `platform_rollouts` (`workflow='proposal'`, workflow state, actors, timestamps, before/after snapshots, diff, `provider_status`, `operation_lock`) and append-only `platform_rollout_events`. |
| Rollout API | `backend/app/api/routes/rollout_proposals.py` | Separate `POST .../approve`, `POST .../apply`, `POST .../rollback`; `confirm=true` plus a non-blank actor; apply requires `APPROVED`; no endpoint combines approval and application. |
| React panel | `frontend/src/features/rollouts/ApprovalWorkflowPanel.tsx` | Separate typed `APPROVE` / `APPLY` / `ROLLBACK` confirmations; exact diff shown before each decision; explicit "approval alone does not mutate the flag" text. |
| Validation docs | `docs/flagsmith-validation.md` §5/§13 | Audited API surface and prior rollout limitations. |

The single permitted flag is `toolshield_enforcement_strategy` (`spec.py:31`).
Its stable identifiers are `ts_permission_only_v1` → `permission_only`,
`ts_task_contract_v1` → `task_contract` and `ts_adaptive_guard_v1` →
`adaptive_guard`. The declared equal three-way configuration is
33.34 / 33.33 / 33.33. No other flag, assignment, experiment metric or policy
semantic is touched. `TOOLSHIELD_FLAGSMITH_FLAG_NAME` may not select another
flag for P3-21 (`rollout_validation.main` returns 2).

Existing safety checks verified in code: live-config validation before every
write, exact no-rounding diff from the normalised live snapshot, drift checks
before approval/apply/rollback, atomic conditional DB claims, mandatory
provider read-back before `verified`, explicit `rejected`/`uncertain` outcomes,
and append-only audit events with actors, reasons and verification flags.

### 14.3 Controlled test configuration (documented, not live)

Original configuration — **specification only, not a live read**. The real
enabled state, feature id and allocations remain unknown until credentials are
available. The mocked harness uses:

| Variant | Value | Original allocation | Proposed allocation |
| --- | --- | --- | --- |
| `ts_permission_only_v1` | `permission_only` | 33.34% | 20.002999850007498% |
| `ts_task_contract_v1` | `task_contract` | 33.33% | 19.9970001499925% |
| `ts_adaptive_guard_v1` | `adaptive_guard` | 33.33% | 60.0% |

`enabled=true` before and after; only the three allocations change. The exact
diff contains exactly three `variants.*.percentage` paths. The proposer,
approver, applier and roller are distinct actor strings. No approval or
application was performed against a real flag.

### 14.4 Mocked end-to-end evidence (never external proof)

Command: `python -m backend.app.demos.rollout_validation mocked --output
artifacts/phase3/rollout-validation-mocked.json` (exit 0). Report fields:

| Field | Value |
| --- | --- |
| `validation_mode` | `mocked` |
| `externally_verified` | `false` |
| `all_steps_passed` | `true` (all 12 harness steps) |
| Original snapshot | 33.34 / 33.33 / 33.33, `enabled=true`, feature id `4242` (fake) |
| Proposed snapshot | 60 / 20.002999850007498 / 19.9970001499925, `enabled=true` |
| Approval timestamp | `2026-11-27T12:25:11.004951+00:00` (fake run) |
| Application timestamp | `2026-11-27T12:25:11.006568+00:00` (fake run) |
| Rollback timestamp | `2026-11-27T12:25:11.007957+00:00` (fake run) |
| Apply read-back | matched the approved proposal exactly; `provider_status=verified` |
| Rollback read-back | matched the original snapshot exactly, including `enabled=true` and all three allocations |
| Provider evidence kind | `management_api_readback` — Flagsmith has no rollout receipt id; none was invented |
| Provider write log | exactly `set_allocation` then `restore_flag_state` |
| Audit history | `proposed, approved, apply_started, applied, rollback_started, rolled_back` with actors `p3-21-proposer, p3-21-approver, p3-21-applier, p3-21-applier, p3-21-roller, p3-21-roller` |
| Final workflow state | `rolled_back` |

The timestamps above are **timestamps of the mocked harness run**; there are
no real approval/application/rollback timestamps to report.

### 14.5 Failure handling verified by automated tests

`backend/tests/integrations/flagsmith/test_rollout_validation_readiness.py`
proves that a rejected apply is recorded as `provider_result=rejected` (no
success, no rollback of a never-applied rollout) and a timeout as
`provider_result=uncertain` with `requires_reconciliation=true`. In both cases
the tool re-reads the live flag before deciding anything, reports
`all_steps_passed=false`, does not retry blindly and does not overwrite
unrelated configuration. The existing workflow tests additionally cover
provider rejection, timeout, verification mismatch, drift and duplicate
operations.

### 14.6 Regression results

| Scope | Command | Result |
| --- | --- | --- |
| Full backend suite | `.venv/bin/python -m pytest backend/tests -q` | **1,277 passed**, 1 existing deprecation warning |
| Flagsmith integration | `.venv/bin/python -m pytest backend/tests/integrations/flagsmith -q` | **149 passed** |
| Rollout workflow | `.venv/bin/python -m pytest backend/tests/platform/test_rollout_workflow.py -q` | **26 passed** |
| Rollout API | `.venv/bin/python -m pytest backend/tests/api/test_rollout_proposals_api.py -q` | **11 passed** |
| Frontend | `npm test -- --run` | **43 passed** in 12 files (one new rollback-action test) |
| Frontend typecheck | `npm run typecheck` | successful |
| Frontend build | `npm run build` | successful |

### 14.7 What remains for a real P3-21 run

The validation tool deliberately exposes **no one-shot live write command**:
approval and application must remain separate human operations. With real
credentials, use the existing application workflow:

1. `python -m backend.app.demos.rollout_validation readback --output <path>`
   (read only) and record the true enabled state, variant values, allocations
   and feature id. Confirm the flag is `toolshield_enforcement_strategy`.
2. In the React Rollout & Approval panel, create a proposal on a throwaway
   project, inspect the exact diff out of band, record the approval timestamp,
   then approve using a distinct human actor. Confirm no Flagsmith write
   occurred (the panel and API leave `provider_status=not_attempted`).
3. Apply as a separate confirmed operation; record the application timestamp
   and call `readback` again; require an exact match with the approved
   proposal. Make no claim if the result is rejected or uncertain.
4. Roll back with another confirmed operation; record the rollback timestamp
   and call `readback` a final time. Only a live read-back matching the
   original snapshot (enabled state **and** allocations) permits the rollback
   to be called successful.
5. Inspect the flag manually in the Flagsmith dashboard; no API certifies
   dashboard appearance. Record the Management API read-backs as the
   receipt-equivalent evidence; do not invent a provider receipt id.

### 14.8 Limitations

* No real Flagsmith credentials or permissions were available: no environment
  variables, no `.env` file, no MCP server, no browser session and no CLI.
* No live feature state was read or written; no real feature id is known.
* The original/proposed configuration and all timestamps in §14.3–14.4 come
  from a specification and a labelled fake. They are not external evidence.
* Approval is an audited string, not authenticated access control; the API
  still needs operator authentication before production use.
* Flagsmith has no first-class rollback endpoint; provider feature-version
  history and metadata are not restored.
* The FastAPI app has no endpoint that certifies dashboard appearance; manual
  dashboard verification remains mandatory.
