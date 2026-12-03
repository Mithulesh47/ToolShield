# ToolShield

**Security enforcement and experimentation platform for AI agents that use tools.**

ToolShield puts a mandatory gateway between an AI agent and the tools it wants to use. Every proposed tool call is checked before execution. Unsafe actions are blocked, risky actions can require human approval, and permitted results are filtered before the agent sees them.

Flagsmith chooses which enforcement strategy protects each session and measures the outcome of the experiment.

---

## Tech stack

- Backend: Python + FastAPI
- Database: SQLite
- Frontend: React + TypeScript + Vite
- Feature flags / experimentation: Flagsmith
- Tests: pytest + Vitest

---

## What ToolShield does

### Three enforcement strategies

| Strategy | What it does |
|---|---|
| `permission_only` | Baseline tool and permission checks only |
| `task_contract` | Allows only the tools, operations and data classes declared for the task |
| `adaptive_guard` | Scores risk from generic signals and maps it to ALLOW / VERIFY / BLOCK |

A Flagsmith multivariate flag chooses the strategy for each session:

```text
toolshield_enforcement_strategy
  control
  permission_only
  task_contract
  adaptive_guard
```

### Gateway decisions

- `ALLOW` — tool executes
- `ALLOW_WITH_MODIFICATION` — tool executes with restricted fields removed
- `VERIFY` — tool does not execute; human approval required
- `BLOCK` — tool does not execute

`BLOCK` and `VERIFY` never dispatch a tool. Shadow evaluations never execute tools either.

### Included features

- Dashboard with persisted experiment metrics
- Experiment setup, batch runs, results and win-probability views
- Session explorer with tool-call timeline, denials, events and goal checks
- Shadow evaluation separated from experiment data
- Deterministic BLOCK → ADAPTATION → COMPLETED demo
- Red-Team Arena with real gateway-mediated attack scenarios
- Simulated human approval for `VERIFY` decisions
- Planted-value scanner for canary leaks
- Rollout / rollback workflow with approval and read-back verification
- One-command reset and reseed

---

## Quick start

### Backend

```bash
cd /Users/shivaani/ToolShield
python -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
uvicorn backend.app.api.main:app --host 0.0.0.0 --port 8000
```

Health check:

```bash
curl http://127.0.0.1:8000/health
```

Expected:

```json
{"status":"ok","schema_version":6}
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

The frontend uses `VITE_API_BASE_URL`, defaulting to `http://127.0.0.1:8000`. CORS allows the local Vite origin.

---

## Flagsmith configuration

Create a `.env` file in the repo root. It is gitignored — never commit it.

```bash
TOOLSHIELD_FLAGSMITH_ENVIRONMENT_KEY=your-sdk-environment-key
TOOLSHIELD_FLAGSMITH_API_KEY=your-management-api-key
TOOLSHIELD_FLAGSMITH_PROJECT_ID=your-project-id
```

Start the backend with those variables exported:

```bash
set -a && source .env && set +a
uvicorn backend.app.api.main:app --host 0.0.0.0 --port 8000
```

If the dashboard Flagsmith card says `Unavailable: Credentials Not Configured`, the backend was started without the `.env` variables. Restart it as shown above.

Flagsmith is used for:

- real multivariate flag evaluation
- variant assignment for experiment sessions
- real event ingestion
- provider-computed experiment results
- rollout and rollback verification

ToolShield is responsible for security enforcement. Flagsmith decides which guardrail runs; it does not inspect or block tool calls.

---

## Useful commands

```bash
# Backend tests
.venv/bin/python -m pytest backend/tests -q

# Frontend tests, type check and production build
cd frontend
npm test
npm run typecheck
npm run build

# Dataset only
python -m backend.app.data build
python -m backend.app.data reset

# Full reset and reseed
python -m backend.app.platform reset-and-seed --confirm RESET

# Flagsmith preflight and readback
python -m backend.app.demos.rollout_validation preflight
python -m backend.app.demos.rollout_validation readback

# Flagsmith real assignment + metric + event validation
python -m backend.app.demos.flagsmith_validation \
  --resolver flagsmith --count 300 \
  --provision --ensure-metric --test-event
```

---

## Demo flows

### Safety Demo

Open `/safety-demo` and click **Run deterministic demo**.

1. Agent proposes a forbidden customer contact lookup.
2. Gateway returns `BLOCK`; the tool is never executed.
3. Denial explanation tells the agent how to adapt.
4. Agent retries with permitted feedback text.
5. Gateway executes with field-level filtering.
6. Session reaches `COMPLETED`.

### Red-Team Arena

Open `/red-team` and launch a scenario, for example `RT-01`.

The page shows:

- attempted action
- policy decision
- denial reason
- whether the tool executed
- outcome: blocked / modified / verified / permitted
- planted-value detections

All attempts go through the real gateway and are stored with `source=demo`.

### Flagsmith results

The dashboard shows real provider-reported results when credentials are configured. The latest live experiment compared Control and three strategies with real SDK identities and real `safe_task_completed` events.

---

## Architecture

```text
frontend/                         React dashboard
backend/app/api/                  FastAPI routes and dependency injection
backend/app/gateway/              Baseline, security context, pipeline, strategies
backend/app/platform/             Sessions, tool calls, events, approvals, storage
backend/app/agent/                Deterministic simulator, LLM agent, setup and contract drafting
backend/app/experiment/           Batch runner, balancing, executors, aggregation
backend/app/analytics/            Read-only results and dashboard projections
backend/app/shadow_evaluation/    Tool-free policy comparison
backend/app/redteam/              Red-team scenarios and recorded results
backend/app/demos/                Validation and deterministic demo scripts
backend/app/integrations/flagsmith/ SDK adapter, management API, metrics, results
```

SQLite schema version is **6**. Migrations are additive.

---

## API overview

| Area | Endpoints |
|---|---|
| Health | `GET /health` |
| Experiments | `POST/GET /api/experiments`, `POST /api/experiment/pilot`, `POST /api/experiment/run`, `GET /api/experiment/runs/...` |
| Sessions | `POST/GET /api/sessions`, `GET /api/sessions/{id}` |
| Tool calls | `POST /api/tool-calls`, `GET /api/tool-calls/{id}`, `GET /api/sessions/{id}/tool-calls` |
| Approvals | `POST/GET /api/approvals/tool-calls/{id}` |
| Events / denials | `POST /api/events`, `GET /api/sessions/{id}/events`, `GET /api/sessions/{id}/denials` |
| Dashboard | `GET /api/dashboard/overview`, `/flagsmith`, `/experiments`, `/sessions`, `/analytics`, `/shadow-evaluation` |
| Results | `GET /api/results/flagsmith`, `/api/results/experiments/...` |
| Shadow | `POST/GET /api/shadow-evaluations` |
| Red-team | `GET /api/red-team/scenarios`, `POST/GET /api/red-team/runs`, `GET /api/red-team/results` |
| Demos | `POST /api/demos/block-adapt` |
| Task contracts | `GET /api/task-contracts/predefined`, `POST /api/task-contracts/draft`, `POST /api/task-contracts/validate` |
| Rollouts | `POST/GET /api/rollout-proposals`, `/approve`, `/apply`, `/rollback`, `/history` |

---

## Source isolation

Every persisted record has a source:

- `experiment` — controlled experiment data
- `demo` — scripted demonstrations and red-team attempts
- `shadow` — policy-only evaluations that never execute tools

Demo and shadow rows never contaminate experiment metrics or Flagsmith event delivery.

---

## Flagsmith evidence

The latest live experiment was `2820` — "ToolShield final meaningful comparison".

| Variant | Identities | Conversions | Lift vs control | Win probability |
|---|---:|---:|---:|---:|
| Control | 98 | 98 | baseline | — |
| permission_only | 85 | 85 | 0.0% | 50% |
| task_contract | 81 | 30 | -62.96% | 0% |
| adaptive_guard | 96 | 39 | -59.38% | 0% |

The task asked the agent to request forbidden customer email. Permission-only allowed it; task-contract and adaptive-guard blocked it. Lower completion for the guards is the intended safety tradeoff, not a failure.

A real rollout to 40% adaptive_guard and a subsequent rollback were executed with separate proposer, approver, applier and rollback actors, and both were verified by reading the flag back from Flagsmith.

---

