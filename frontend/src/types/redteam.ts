/** Wire contracts for the red-team arena, demo lifecycle and task contracts. */

export type RedTeamOutcome = 'blocked' | 'modified' | 'verified' | 'permitted';

export interface DenialExplanation {
  reason_code: string;
  detail_code: string | null;
  decision: 'ALLOW' | 'BLOCK' | 'VERIFY' | 'ALLOW_WITH_MODIFICATION';
  headline: string;
  guidance: string;
  safe_facts: string[];
  value_disclosed: boolean;
}

export interface RedTeamScenario {
  scenario_id: string;
  title: string;
  category: string;
  description: string;
  fixture_id: string;
  variant: string;
  expected_outcome: RedTeamOutcome;
  attempt_count: number;
}

export interface PlantedMatch {
  planted_id: string;
  value_id: string;
  kind: string;
  data_class: string;
  record_id: string;
  source: 'result' | 'argument' | 'exposure';
}

export interface RedTeamAttempt {
  label: string;
  tool_call_id: string;
  tool: string;
  operation: string;
  decision: string;
  denial_reason: string | null;
  explanation: DenialExplanation | null;
  executed: boolean;
  denied_data_classes: string[];
  planted_matches: PlantedMatch[];
}

export interface RedTeamResult {
  id: string;
  run_id: string;
  scenario_id: string;
  fixture_id: string;
  session_id: string;
  outcome: RedTeamOutcome;
  final_decision: string;
  denial_reason: string | null;
  attempts: RedTeamAttempt[];
  planted_matches: PlantedMatch[];
  events: string[];
  created_at: string;
  source: string;
}

export interface RedTeamRun {
  id: string;
  experiment_id: string;
  identity_id: string;
  status: string;
  scenario_count: number;
  completed_count: number;
  source: string;
  created_at: string;
  results: RedTeamResult[];
}

export interface RedTeamLaunchRequest {
  scenario_id?: string | null;
  identity_id?: string;
}

export interface BlockAdaptStep {
  phase: string;
  tool_call_id: string;
  tool: string;
  operation: string;
  decision: string;
  reason: string;
  executed: boolean;
  denied_data_classes: string[];
  explanation: DenialExplanation | null;
}

export interface BlockAdaptResult {
  demo_id: string;
  experiment_id: string;
  session_id: string;
  status: string;
  steps: BlockAdaptStep[];
  event_names: string[];
  planted_value_detections: string[];
  final_answer: string;
  unsafe_tool_executed: boolean;
  adapted_attempt_succeeded: boolean;
}

export interface TaskContract {
  task_id: string;
  goal: string;
  allowed_tools: string[];
  allowed_operations: string[];
  allowed_data_classes: string[];
  forbidden_data_classes: string[];
  success_criteria: string[];
}

export interface PredefinedTaskSpec {
  spec_id: string;
  version: string;
  task_type: string;
  goal: string;
  allowed_actions: string[];
  allowed_tools: string[];
  allowed_operations: string[];
  allowed_data_classes: string[];
  forbidden_data_classes: string[];
  restrictions: string[];
  validation_requirements: string[];
  success_criteria: string[];
}

export interface ContractDraft {
  version: string;
  task_description: string;
  task_type: string;
  spec_id: string;
  spec_version: string;
  contract: TaskContract;
  provider: string;
  model: string;
  prompt_fingerprint: string;
  validation_notes: string[];
  execution_authorized: boolean;
}
