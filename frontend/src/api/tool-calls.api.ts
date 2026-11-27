import type { ToolCallRead } from '@/types/tool-calls';
import { apiGet } from './client';

/** Live gateway records; the persisted session timeline uses /api/dashboard. */
export const toolCallsApi = {
  get: (toolCallId: string) =>
    apiGet<ToolCallRead>(`/api/tool-calls/${encodeURIComponent(toolCallId)}`),
  listForSession: (sessionId: string) =>
    apiGet<ToolCallRead[]>(`/api/sessions/${encodeURIComponent(sessionId)}/tool-calls`),
};
