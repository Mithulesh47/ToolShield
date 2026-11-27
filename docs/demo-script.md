# ToolShield Phase 3 — Demo Script and Recording Plan

This is a complete recording script and shot list. No screen-recording or video
generation tool was available in the implementation environment, so **no video
was generated**. Every number below comes from the persisted Phase 2 artifacts
and the live APIs; do not substitute simulated values.

## Prerequisites

```bash
# Terminal 1 — backend
cd /Users/shivaani/ToolShield
source .venv/bin/activate
uvicorn backend.app.api.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — frontend (once npm install has been run)
cd frontend
npm start
# open http://localhost:4200

# Browser
http://localhost:8000/docs   # live OpenAPI reference used in shots 6 and 9
```

Baseline data (already persisted in `artifacts/phase2/`):

| Item | Real value |
| --- | --- |
| Final run | `run_69f2c982b2f04ff0b9a487178725e0b9` |
| Final sessions | 315 (105 per strategy) |
| Completion | `task_contract` 80%, `permission_only` 60%, `adaptive_guard` 40% |
| Denials | 105 (all `D_baseline`) |
| Excess data access | 147 |
| Retries | 84 |
| Interventions | 105 |
| Goal-check failures | 126 |
| Pilot sessions | 30 (18 successful) |

## Shot list

### Shot 1 — ToolShield dashboard (00:00–00:20)

Open the frontend overview page. Point to, in order: total experiments (2),
total sessions (345), task completion rate (60%), total denials (115),
intervention count (115), and the latest runs table with both run ids.

Narration: "ToolShield evaluates enforcement strategies against real agent
sessions. Everything on this page is read from persisted experiment data; no
metric is generated in the browser."

### Shot 2 — Existing experiment results (00:20–00:55)

Navigate to Results. Select `phase2-final-20261124`. Show status `COMPLETED`,
seed `20261124`, execution mode `deterministic`, configuration block, totals
and variant distribution. Scroll to the strategy table.

Narration: "315 sessions, 105 per strategy, zero execution failures. The
reader is read-only against the SQLite artifact, so viewing results cannot
modify historical data."

### Shot 3 — Strategy comparison (00:55–01:30)

Open Comparison. Show the bar chart and the table side by side: completion
80/60/40, denial rate, excess access, workaround, retry, intervention and
goal-check failure rates. Emphasise that each row shows `session_count = 105`.

Narration: "Sample sizes are displayed next to every percentage. When sample
sizes differ the page warns explicitly; it never compares raw rates as if the
groups were equal."

### Shot 4 — Session exploration (01:30–02:05)

Open Session Explorer. Filter `experiment_id=phase2-final-20261124`,
`variant=task_contract`, `status=failed`. Open one session. Show configuration,
agent profile, task type, assigned strategy, the tool-call sequence with
gateway decisions, denials, events, goal-check results and final outcome.

Narration: "Session detail explains why a task succeeded or failed. Every tool
decision came from the existing gateway; the dashboard only reads the record."

### Shot 5 — Tool-call security decisions (02:05–02:35)

In the session detail, focus on a `BLOCK` or `VERIFY` row: tool name,
operation, normalized route, arguments hash, decision and `executed=false`.
Optionally open `/docs` and show `POST /api/tool-calls` response with a blocked
cross-customer proposal.

Narration: "A blocked or verification-required call never executes. The
mandatory baseline cannot be disabled from any API, including the dashboard."

### Shot 6 — Flagsmith assignment (02:35–03:10)

Show the OpenAPI `POST /api/assignments/resolve` call with an experiment id and
identity. Execute twice with the same `config_fingerprint`, showing the same
assignment id; then change the fingerprint and show the `409
assignment_configuration_changed` response.

If real credentials are configured, also run:

```bash
python -m backend.app.demos.flagsmith_validation --resolver flagsmith --count 300
```

Narration: "The variant is resolved once per experiment identity and cached.
Changing configuration does not silently reassign an identity. The 300-identity
report records validity, stability and the measured distribution."

### Shot 7 — Experiment configuration (03:10–03:40)

Show `POST /api/experiments` with a small config object, then
`GET /api/dashboard/experiments` and the persisted lifecycle event table
(`platform_experiment_events`). Mention that configuration is stored with the
experiment and that the dashboard cannot execute a tool directly.

Narration: "Experiment configuration is persisted with the record. Lifecycle
events use the same idempotency rules as session events."

### Shot 8 — Rollout process (03:40–04:20)

Open Rollout Management. Create a rollout from `permission_only` to
`task_contract`, citing the 80% vs 60% result as evidence. Use the confirmation
dialog: check "I approve this action", enter actor name and reason, request
approval, approve, then start. Show the updated status and the verified flag
state in history.

Narration: "Nothing is promoted automatically. Every state change requires an
explicit confirmation, an actor and a reason, and the feature flag is read back
before success is reported."

### Shot 9 — Rollback process (04:20–04:45)

Click Rollback, fill in the confirmation dialog with reason "regression detected
in canary", and submit. Show status `rolled_back`, restored allocation and the
append-only history entry with actor, timestamp and `external_verified=true`.

Narration: "Rollback restores the exact snapshot taken before rollout. History
is append-only, so the action remains auditable and no experiment data is
deleted."

### Shot 10 — Final analytics (04:45–05:10)

Open Analytics with the final experiment filter. Show completion trends,
task-type breakdown, agent-profile breakdown, behavior-classifier counts and
intervention metrics. Finish with the win-probability panel showing P(candidate
better) with credible intervals and the warning that probability alone never
authorises rollout.

Narration: "Analytics read the same persisted session results. Win probability
is a Bayesian summary with uncertainty, not an automatic decision rule."

## Recording checklist

- Use a 1280×720 or 1440×900 viewport; avoid browser zoom below 100%.
- Wait for loading states to settle before each capture.
- Record the network tab briefly during shots 1, 6 and 8 to evidence real API
  traffic.
- Never display environment keys, API tokens or `.env` contents on screen.
- Keep the mouse movement slow and purposeful; no rapid cuts.
- If a shot cannot be executed (no Flagsmith credentials), narrate the
  limitation explicitly and show the local validation report instead.
