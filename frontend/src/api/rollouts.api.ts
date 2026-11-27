import type {
  RolloutActionRequest,
  RolloutCreateRequest,
  RolloutEventRead,
  RolloutRead,
} from '@/types/api';
import { apiGet, apiPatch, apiPost } from './client';
import { queryParams } from './params';

export const rolloutsApi = {
  list: (experimentId?: string) =>
    apiGet<RolloutRead[]>(`/api/rollouts${queryParams({ experiment_id: experimentId })}`),
  get: (rolloutId: string) =>
    apiGet<RolloutRead>(`/api/rollouts/${encodeURIComponent(rolloutId)}`),
  create: (payload: RolloutCreateRequest) => apiPost<RolloutRead>('/api/rollouts', payload),
  update: (rolloutId: string, payload: Partial<RolloutCreateRequest>) =>
    apiPatch<RolloutRead>(`/api/rollouts/${encodeURIComponent(rolloutId)}`, payload),
  requestApproval: (rolloutId: string, payload: RolloutActionRequest) =>
    apiPost<RolloutRead>(`/api/rollouts/${encodeURIComponent(rolloutId)}/request-approval`, payload),
  approve: (rolloutId: string, payload: RolloutActionRequest) =>
    apiPost<RolloutRead>(`/api/rollouts/${encodeURIComponent(rolloutId)}/approve`, {
      ...payload,
      approved: true,
    }),
  start: (rolloutId: string, payload: RolloutActionRequest) =>
    apiPost<RolloutRead>(`/api/rollouts/${encodeURIComponent(rolloutId)}/start`, {
      ...payload,
      approved: true,
    }),
  pause: (rolloutId: string, payload: RolloutActionRequest) =>
    apiPost<RolloutRead>(`/api/rollouts/${encodeURIComponent(rolloutId)}/pause`, payload),
  rollback: (rolloutId: string, payload: RolloutActionRequest) =>
    apiPost<RolloutRead>(`/api/rollouts/${encodeURIComponent(rolloutId)}/rollback`, payload),
  history: (rolloutId: string) =>
    apiGet<RolloutEventRead[]>(`/api/rollouts/${encodeURIComponent(rolloutId)}/history`),
};
