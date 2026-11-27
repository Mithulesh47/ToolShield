/** HTTP client for the P3-17 approval-controlled rollout workflow. */
import { apiGet, apiPost } from './client';
import type {
  RolloutEventRead,
  RolloutProposalActionRequest,
  RolloutProposalCreateRequest,
  RolloutProposalRead,
} from '@/types/api';

const BASE = '/api/rollout-proposals';

export const rolloutProposalsApi = {
  list: (experimentId?: string) =>
    apiGet<RolloutProposalRead[]>(
      BASE + (experimentId ? `?experiment_id=${encodeURIComponent(experimentId)}` : ''),
    ),
  get: (id: string) => apiGet<RolloutProposalRead>(`${BASE}/${encodeURIComponent(id)}`),
  create: (payload: RolloutProposalCreateRequest) =>
    apiPost<RolloutProposalRead>(BASE, payload),
  approve: (id: string, payload: RolloutProposalActionRequest) =>
    apiPost<RolloutProposalRead>(`${BASE}/${encodeURIComponent(id)}/approve`, payload),
  apply: (id: string, payload: RolloutProposalActionRequest) =>
    apiPost<RolloutProposalRead>(`${BASE}/${encodeURIComponent(id)}/apply`, payload),
  rollback: (id: string, payload: RolloutProposalActionRequest) =>
    apiPost<RolloutProposalRead>(`${BASE}/${encodeURIComponent(id)}/rollback`, payload),
  history: (id: string) =>
    apiGet<RolloutEventRead[]>(`${BASE}/${encodeURIComponent(id)}/history`),
};
