import type { EventRecord } from '@/types/api';
import type { DenialSets } from '@/types/tool-calls';
import { apiGet } from './client';

export const eventsApi = {
  listForSession: (sessionId: string) =>
    apiGet<EventRecord[]>(`/api/sessions/${encodeURIComponent(sessionId)}/events`),
  sessionDenials: (sessionId: string) =>
    apiGet<DenialSets>(`/api/sessions/${encodeURIComponent(sessionId)}/denials`),
  experimentDenials: (experimentId: string) =>
    apiGet<DenialSets>(`/api/experiments/${encodeURIComponent(experimentId)}/denials`),
};
