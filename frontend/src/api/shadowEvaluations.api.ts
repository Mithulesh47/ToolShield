import type { ShadowEvaluation, ShadowEvaluationCreate } from '@/types/api';
import { apiGet, apiPost } from './client';
import { queryParams } from './params';

/**
 * P1-13 dedicated shadow-evaluation store. These endpoints only simulate
 * policy decisions; they never dispatch a tool or write experiment/provider
 * results.
 */
export const shadowEvaluationsApi = {
  list: (sessionId?: string) =>
    apiGet<ShadowEvaluation[]>(
      `/api/shadow-evaluations${queryParams({ session_id: sessionId })}`,
    ),
  get: (id: string) =>
    apiGet<ShadowEvaluation>(`/api/shadow-evaluations/${encodeURIComponent(id)}`),
  create: (payload: ShadowEvaluationCreate) =>
    apiPost<ShadowEvaluation>('/api/shadow-evaluations', payload),
};
