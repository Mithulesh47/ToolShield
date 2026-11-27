import type { EnforcementStrategy, SessionStatus, SourceTag } from './api';

export interface SessionFilters {
  experiment_id?: string;
  variant?: EnforcementStrategy;
  task_type?: string;
  agent_profile?: string;
  source?: SourceTag;
  status?: SessionStatus;
  search?: string;
  limit: number;
  offset: number;
}
