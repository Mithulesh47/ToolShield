# ToolShield Frontend (React + TypeScript)

Production-oriented React dashboard for the existing FastAPI backend. All metrics are read from
persisted backend data; no chart values or dashboard KPIs are generated in the browser.

## Start

```bash
# from repository root — backend (port 8000)
source .venv/bin/activate
uvicorn backend.app.api.main:app --reload

# from repository root — frontend (port 5173)
cd frontend
npm install
npm run dev
```

Copy `.env.example` to `.env` to override the API address:

```
VITE_API_BASE_URL=http://127.0.0.1:8000
```

The backend allows only explicit local origins (`http://localhost:5173`,
`http://127.0.0.1:5173`, plus legacy Angular origins) via `TOOLSHIELD_CORS_ORIGINS`.
No wildcard origin or credentials are used.

## Commands

| Command | Purpose |
| --- | --- |
| `npm run dev` | Vite development server on port 5173 |
| `npm run build` | TypeScript compile + production bundle in `dist/` |
| `npm run preview` | Serve the production bundle |
| `npm run typecheck` | TypeScript only |
| `npm test` | Vitest + React Testing Library suite |

## Architecture

```
src/
  api/            Axios client, per-domain API modules, query keys
  components/
    layout/       App shell, sidebar, header, connection status
    ui/           shadcn/ui-style Radix primitives (button, card, dialog, select, tooltip…)
    charts/       Recharts wrappers, reusable metric cards
    tables/       Pagination
    common/       Page header, state views, badges, confirmation dialog, definitions
  features/       One folder per page, each integrated with its API calls
  hooks/          Debounce, experiment list, connection status
  types/          Wire types mirroring FastAPI/Pydantic models
  utils/          Formatting and class helpers
  routes/         Route table with lazy-loaded pages
```

State model: TanStack Query owns all server state. Mutations invalidate the affected query keys
and show success/failure based only on the backend response. Axios errors are normalized into
`ApiError` with `detail`, `code`, HTTP status and validation errors.

## Pages

| Route | Data source |
| --- | --- |
| `/dashboard` | `/api/dashboard/overview`, `/api/dashboard/experiments`, `/api/dashboard/analytics`, `/api/dashboard/sessions`, `/api/results/experiments/{id}`, `/api/rollouts` |
| `/experiments`, `/experiments/:id` | `/api/dashboard/experiments`, `/api/experiments`, `/api/results/experiments/{id}`, `/api/experiment*`, win-probability & export endpoints |
| `/strategy-comparison` | `/api/dashboard/experiments/{id}/comparison`, `/api/results/experiments/{id}`, persisted breakdowns |
| `/sessions`, `/sessions/:id` | `/api/dashboard/sessions`, `/api/dashboard/sessions/count`, `/api/dashboard/sessions/{id}` |
| `/analytics` | `/api/dashboard/analytics`, `/api/results/experiments/{id}` for cross-segment filters |
| `/rollouts` | full `/api/rollouts` lifecycle and history endpoints |
| `/rollbacks` | derived from `/api/rollouts` + `/api/rollouts/{id}/history` |
| `/settings` | `/health`, assignments/outbox read-only views, persisted experiment configuration |

The full endpoint/field/state map, including missing backend contracts, lives in
`docs/frontend-api-integration.md`.

## Security notes

* No API keys, LLM credentials or database credentials are displayed.
* The backend has no authentication. Rollout mutations require typed operator confirmation,
  an audited actor and reason, and show the exact target percentage before start.
* No rollout is started because a strategy has a higher completion rate; promotion is always manual.
* Tool-call arguments are shown only as normalized route + hash, because the backend does not
  expose raw arguments through session detail.
