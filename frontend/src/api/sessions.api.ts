import type { SessionRead } from '@/types/sessions';
import type { SessionFilters } from '@/types/filters';
import { apiGet } from './client';
import { queryParams } from './params';

/** Live platform-DB session views (the explorer uses dashboard endpoints). */
export const sessionsApi = {
  list: (filters: Partial<SessionFilters>) =>
    apiGet<SessionRead[]>(
      `/api/sessions${queryParams({
        experiment_id: filters.experiment_id,
        variant: filters.variant,
        source: filters.source,
        status: filters.status,
        limit: filters.limit,
        offset: filters.offset,
      })}`,
    ),
  get: (sessionId: string) =>
    apiGet<SessionRead>(`/api/sessions/${encodeURIComponent(sessionId)}`),
};
