import type { EnforcementStrategy, SessionStatus, SourceTag } from './api';

export interface SessionRead {
  id: string;
  experiment_id: string;
  identity_id: string;
  variant: EnforcementStrategy;
  source: SourceTag;
  status: SessionStatus;
  started_at: string;
  completed_at: string | null;
}
