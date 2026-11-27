import type { AnalyticsSummary } from '@/types/api';
import { apiGet } from './client';
import { queryParams } from './params';

export const analyticsApi = {
  summary: (experimentId?: string) =>
    apiGet<AnalyticsSummary>(`/api/dashboard/analytics${queryParams({ experiment_id: experimentId })}`),
};
