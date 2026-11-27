import type {
  ExperimentOutcomeReport,
  ExperimentResults,
  WinProbability,
} from '@/types/api';
import type { EnforcementStrategy } from '@/types/api';
import { apiGet } from './client';
import { queryParams } from './params';

export const resultsApi = {
  listExperiments: () => apiGet<Array<Record<string, unknown>>>('/api/results/experiments'),
  get: (experimentId: string) =>
    apiGet<ExperimentResults>(`/api/results/experiments/${encodeURIComponent(experimentId)}`),
  outcomes: (experimentId: string) =>
    apiGet<ExperimentOutcomeReport>(
      `/api/results/experiments/${encodeURIComponent(experimentId)}/outcomes`,
    ),
  exportUrl: (experimentId: string) =>
    `/api/results/experiments/${encodeURIComponent(experimentId)}/export`,
  winProbability: (
    experimentId: string,
    baseline: EnforcementStrategy,
    candidate: EnforcementStrategy,
  ) =>
    apiGet<WinProbability>(
      `/api/results/experiments/${encodeURIComponent(experimentId)}/win-probability${queryParams({
        baseline,
        candidate,
      })}`,
    ),
};
