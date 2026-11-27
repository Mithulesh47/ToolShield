import type {
  BatchRunRead,
  BatchRunReport,
  ExperimentMeta,
  ExperimentRunRequest,
} from '@/types/api';
import { apiGet, apiPost } from './client';

export const experimentsApi = {
  /** Phase 1 metadata (creation date, lifecycle status). */
  listMetadata: () => apiGet<ExperimentMeta[]>('/api/experiments'),
  getMetadata: (experimentId: string) =>
    apiGet<ExperimentMeta>(`/api/experiments/${encodeURIComponent(experimentId)}`),
  createMetadata: (payload: {
    experiment_id: string;
    name: string;
    description?: string;
    config?: Record<string, unknown>;
  }) => apiPost<ExperimentMeta>('/api/experiments', payload),

  /** Phase 2 asynchronous executions, distinct from metadata. */
  listRuns: () => apiGet<BatchRunRead[]>('/api/experiment'),
  getRun: (runId: string) =>
    apiGet<BatchRunRead>(`/api/experiment/runs/${encodeURIComponent(runId)}`),
  getRunReport: (runId: string) =>
    apiGet<BatchRunReport>(`/api/experiment/runs/${encodeURIComponent(runId)}/results`),
  startPilot: (payload: ExperimentRunRequest) => apiPost<BatchRunRead>('/api/experiment/pilot', payload),
  startFinal: (payload: ExperimentRunRequest) => apiPost<BatchRunRead>('/api/experiment/run', payload),
  resumeRun: (runId: string) =>
    apiPost<BatchRunRead>(`/api/experiment/runs/${encodeURIComponent(runId)}/resume`),
};
