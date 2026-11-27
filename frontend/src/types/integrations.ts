import type { EnforcementStrategy } from './api';

export interface AssignmentResolveRead {
  id: string;
  experiment_id: string;
  identity_id: string;
  variant: EnforcementStrategy;
  source: string;
  environment_fingerprint: string;
  assignment_fingerprint: string;
  config_fingerprint: string;
  resolver_version: string;
  resolved_at: string;
}

export interface OutboxEvent {
  id: string;
  event_id: string;
  target: string;
  operation: string;
  status: string;
  attempts: number;
  last_error: string | null;
  created_at: string | null;
  sent_at: string | null;
}
