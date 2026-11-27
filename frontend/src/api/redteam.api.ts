import { apiGet, apiPost } from './client';
import { queryParams } from './params';
import type {
  RedTeamLaunchRequest,
  RedTeamResult,
  RedTeamRun,
  RedTeamScenario,
} from '@/types/redteam';

export const redTeamApi = {
  scenarios: () => apiGet<RedTeamScenario[]>('/api/red-team/scenarios'),
  launch: (payload: RedTeamLaunchRequest = {}) =>
    apiPost<RedTeamRun>('/api/red-team/runs', payload),
  runs: (limit = 50) =>
    apiGet<RedTeamRun[]>(`/api/red-team/runs${queryParams({ limit })}`),
  run: (runId: string) => apiGet<RedTeamRun>(`/api/red-team/runs/${encodeURIComponent(runId)}`),
  results: (runId?: string) =>
    apiGet<RedTeamResult[]>(`/api/red-team/results${queryParams({ run_id: runId })}`),
};
