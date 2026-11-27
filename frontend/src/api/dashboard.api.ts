import type {
  AnalyticsSummary,
  DashboardExperiment,
  DashboardOverview,
  ProviderDashboardState,
  SessionCount,
  SessionDetail,
  SessionSummary,
  ShadowEvaluationReport,
  StrategyMetrics,
} from '@/types/api';
import type { SessionFilters } from '@/types/filters';
import { apiGet } from './client';
import { queryParams } from './params';

function sessionQuery(filters: SessionFilters, paginate: boolean): string {
  return queryParams({
    experiment_id: filters.experiment_id,
    variant: filters.variant,
    task_type: filters.task_type,
    agent_profile: filters.agent_profile,
    source: filters.source,
    status: filters.status,
    search: filters.search,
    ...(paginate ? { limit: filters.limit, offset: filters.offset } : {}),
  });
}

export const dashboardApi = {
  overview: () => apiGet<DashboardOverview>('/api/dashboard/overview'),
  flagsmithState: () => apiGet<ProviderDashboardState>('/api/dashboard/flagsmith'),
  experiments: () => apiGet<DashboardExperiment[]>('/api/dashboard/experiments'),
  comparison: (experimentId: string) =>
    apiGet<StrategyMetrics[]>(
      `/api/dashboard/experiments/${encodeURIComponent(experimentId)}/comparison`,
    ),
  sessions: (filters: SessionFilters) =>
    apiGet<SessionSummary[]>(`/api/dashboard/sessions${sessionQuery(filters, true)}`),
  sessionCount: (filters: SessionFilters) =>
    apiGet<SessionCount>(`/api/dashboard/sessions/count${sessionQuery(filters, false)}`),
  sessionDetail: (sessionId: string) =>
    apiGet<SessionDetail>(`/api/dashboard/sessions/${encodeURIComponent(sessionId)}`),
  analytics: (experimentId?: string) =>
    apiGet<AnalyticsSummary>(`/api/dashboard/analytics${queryParams({ experiment_id: experimentId })}`),
  shadowEvaluation: () =>
    apiGet<ShadowEvaluationReport>('/api/dashboard/shadow-evaluation'),
};
