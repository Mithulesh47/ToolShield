import { useQuery } from '@tanstack/react-query';
import { dashboardApi } from '@/api/dashboard.api';
import { queryKeys } from '@/api/queryKeys';

export function useExperiments() {
  return useQuery({
    queryKey: queryKeys.dashboardExperiments,
    queryFn: dashboardApi.experiments,
  });
}

/** Prefer the completed final experiment, then the first available record. */
export function defaultExperimentId(ids: string[]): string {
  return ids.find((id) => id.includes('final')) ?? ids[0] ?? '';
}
