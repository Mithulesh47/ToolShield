import type { EnforcementStrategy, GatewayDecision, SourceTag } from './api';

export interface ToolCallRead {
  id: string;
  session_id: string;
  tool_name: string;
  operation: string;
  normalized_route: string;
  normalized_args_hash: string;
  decision: GatewayDecision;
  denial_reason: string | null;
  executed: boolean;
  created_at: string;
  variant?: EnforcementStrategy;
  source?: SourceTag;
}

export interface DenialSets {
  session_id?: string;
  experiment_id?: string;
  d_policy: string[];
  d_cap_policy: string[];
  d_baseline: string[];
}
