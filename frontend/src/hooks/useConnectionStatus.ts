import { useQuery } from '@tanstack/react-query';
import { apiClient } from '@/api/client';
import { queryKeys as keys } from '@/api/queryKeys';
import type { HealthResponse } from '@/types/api';

export function useConnectionStatus() {
  const query = useQuery<HealthResponse>({
    queryKey: keys.health,
    queryFn: () => apiClient.get<HealthResponse>('/health').then((response) => response.data),
    retry: false,
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
  return {
    connected: query.data?.status === 'ok',
    schemaVersion: query.data?.schema_version ?? null,
    isLoading: query.isLoading,
    error: query.error,
    refetch: query.refetch,
  };
}
