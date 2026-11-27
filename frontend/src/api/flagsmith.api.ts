import type { AssignmentResolveRead, OutboxEvent } from '@/types/integrations';
import { apiGet } from './client';

/**
 * The backend does not expose a Flagsmith configuration/status endpoint and
 * never returns credentials. These two read-only endpoints are the only
 * integration state safe to show: cached variant assignments and metric
 * delivery attempts. Settings labels everything else as not exposed.
 */
export const flagsmithApi = {
  assignments: () => apiGet<AssignmentResolveRead[]>('/api/assignments'),
  outbox: () => apiGet<OutboxEvent[]>('/api/events/outbox'),
};
