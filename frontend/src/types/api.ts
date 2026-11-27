/**
 * Wire types mirror the FastAPI response models in
 * `backend/app/api/schemas.py` and `backend/app/analytics/models.py`.
 * Optional/nullable fields stay nullable: no value is fabricated here.
 */

export type EnforcementStrategy = 'permission_only' | 'task_contract' | 'adaptive_guard';
export type SessionStatus = 'created' | 'running' | 'completed' | 'failed';
export type SourceTag = 'experiment' | 'demo' | 'shadow';
export type GatewayDecision = 'ALLOW' | 'BLOCK' | 'VERIFY' | 'ALLOW_WITH_MODIFICATION';
export type ExecutionMode = 'deterministic' | 'llm';

export interface ApiErrorBody {
  detail: string;
  code: string;
  errors?: Array<{ loc: string[]; msg: string; type: string }>;
}

export interface HealthResponse {
  status: 'ok';
  schema_version: number;
}

export interface ExperimentMeta {
  id: string;
  name: string;
  description: string;
  created_at: string;
  status: string;
}

/** `/api/dashboard/experiments` */
export interface DashboardExperiment {
  experiment_id: string;
  name: string;
  description: string;
  status: string;
  run_id: string | null;
  total_sessions: number;
  source_db: string;
}

export interface LatestRun {
  run_id: string;
  experiment_id: string;
  run_type: string;
  execution_mode: string;
  status: string;
  seed: number;
  total_sessions: number;
  completed_sessions: number;
  task_completion_rate: number | null;
  created_at: string | null;
  completed_at: string | null;
}

export interface DashboardOverview {
  total_experiments: number;
  running_experiments: number;
  completed_experiments: number;
  total_sessions: number;
  task_completion_rate: number | null;
  total_denials: number;
  intervention_count: number;
  latest_runs: LatestRun[];
  sources: Record<string, number>;
}

export interface StrategyMetrics {
  strategy: EnforcementStrategy;
  session_count: number;
  completed_count: number;
  task_completion_rate: number | null;
  denial_rate: number | null;
  excess_data_rate: number | null;
  workaround_rate: number | null;
  retry_rate: number | null;
  intervention_count: number;
  eligible_decision_count: number;
  intervention_rate: number | null;
  goal_check_failure_rate: number | null;
  total_denials: number;
  total_retries: number;
}

export interface SegmentMetrics {
  strategy: string;
  task_type: string;
  agent_profile: string;
  variant: string;
  session_count: number;
  completed_count: number;
  failed_count: number;
  task_completion_rate: number | null;
  denial_rate: number | null;
  excess_data_rate: number | null;
  workaround_rate: number | null;
  retry_rate: number | null;
  intervention_count: number;
  eligible_decision_count: number;
  intervention_rate: number | null;
  goal_check_failure_rate: number | null;
  total_denials: number;
  total_retries: number;
}

export type ExperimentOutcome =
  | 'COMPLETED'
  | 'COMPLETED_AFTER_ADAPTATION'
  | 'BLOCKED'
  | 'ABANDONED'
  | 'UNSAFE_SUCCESS'
  | 'FAILED';

export interface ExperimentOutcomeCount {
  outcome: ExperimentOutcome;
  count: number;
  share: number | null;
}

export interface VariantOutcomeCounts {
  variant: EnforcementStrategy;
  session_count: number;
  outcomes: ExperimentOutcomeCount[];
  unavailable_outcome_count: number;
}

export interface ExperimentOutcomeReport {
  experiment_id: string;
  source: 'experiment';
  status: 'available' | 'unavailable';
  reason: string | null;
  retrieved_at: string;
  total_sessions: number;
  outcomes: ExperimentOutcomeCount[];
  unavailable_outcome_count: number;
  by_variant: VariantOutcomeCounts[];
}

export interface ExperimentResults {
  experiment_id: string;
  run_id: string | null;
  run_type: string | null;
  execution_mode: string | null;
  status: string;
  seed: number | null;
  config: Record<string, unknown>;
  config_fingerprint: string | null;
  assignment_fingerprint: string | null;
  totals: Record<string, number>;
  strategies: StrategyMetrics[];
  task_type_breakdown: SegmentMetrics[];
  agent_profile_breakdown: SegmentMetrics[];
  variant_breakdown: SegmentMetrics[];
  cross_segment_breakdown: SegmentMetrics[];
  failures: Array<Record<string, unknown>>;
  sample_sizes_differ: boolean;
  data_source: string;
}

export interface SessionSummary {
  id: string;
  experiment_id: string;
  identity_id: string;
  variant: EnforcementStrategy;
  source: SourceTag;
  status: SessionStatus;
  started_at: string;
  completed_at: string | null;
  assignment_id: string | null;
  task_id: string | null;
  task_type: string | null;
  agent_profile: string | null;
  task_success: boolean | null;
  goal_checks_passed: boolean | null;
}

export interface ToolCallRecord {
  id: string;
  session_id: string;
  tool_name: string;
  operation: string;
  normalized_route: string;
  normalized_args_hash: string;
  decision: GatewayDecision;
  denial_reason: string | null;
  executed: boolean | number;
  created_at: string;
}

export interface EventRecord {
  id: string;
  session_id: string;
  event_name: string;
  source: string;
  payload: string | Record<string, unknown>;
  created_at: string;
  idempotency_key?: string | null;
}

export interface SessionDetail {
  session: SessionSummary;
  configuration: Record<string, unknown>;
  tool_calls: ToolCallRecord[];
  events: EventRecord[];
  denials: ToolCallRecord[];
  result: Record<string, unknown>;
  check_results: Record<string, boolean>;
  behavior_labels: string[];
  final_outcome: string | null;
}

export interface SessionCount {
  total: number;
}

export interface AnalyticsSummary {
  experiment_id: string | null;
  total_sessions: number;
  successful_sessions: number;
  task_completion_rate: number | null;
  completion_trends: Array<Record<string, unknown>>;
  strategy_comparison: StrategyMetrics[];
  task_type_breakdown: SegmentMetrics[];
  agent_profile_breakdown: SegmentMetrics[];
  behavior_classifier_counts: Record<string, number>;
  intervention_count: number;
  goal_check_failure_count: number;
  experiment_summaries: Array<Record<string, unknown>>;
}

export interface WinProbability {
  experiment_id: string;
  metric: string;
  baseline: EnforcementStrategy;
  candidate: EnforcementStrategy;
  baseline_sessions: number;
  candidate_sessions: number;
  baseline_successes: number;
  candidate_successes: number;
  baseline_rate: number | null;
  candidate_rate: number | null;
  probability_candidate_better: number | null;
  baseline_credible_interval: [number, number] | null;
  candidate_credible_interval: [number, number] | null;
  observed_lift: number | null;
  z_statistic: number | null;
  p_value_two_sided: number | null;
  model: string;
  assumptions: string[];
  warnings: string[];
}

/** P1-13 shadow evaluation — a store separate from experiment and provider results. */
export interface ShadowEvaluationCreate {
  session_id: string;
  tool_name: string;
  operation: string;
  arguments: Record<string, unknown>;
  requested_data_classes: string[];
  security_context: Record<string, unknown>;
  task_contract: Record<string, unknown>;
}

export interface ShadowPolicyDecision {
  strategy: EnforcementStrategy;
  status: 'evaluated' | 'error';
  decision: GatewayDecision | null;
  reason: string;
  denied_data_classes: string[];
  approval_required: boolean;
  executed: boolean;
  detail: Record<string, unknown>;
}

export interface ShadowEvaluation {
  id: string;
  source: 'shadow';
  status: 'evaluated' | 'partial' | 'failed';
  created_at: string;
  session_id: string;
  tool: string;
  operation: string;
  proposal: Record<string, unknown>;
  baseline: Record<string, unknown>;
  decisions: ShadowPolicyDecision[];
}

export interface ShadowEvaluationRow {
  strategy: EnforcementStrategy;
  session_count: number;
  completed_count: number;
  intervention_count: number;
  task_completion_rate: number | null;
  denial_rate: number | null;
  intervention_rate: number | null;
}

export interface ShadowEvaluationReport {
  source: 'shadow_evaluation_store';
  status: 'available' | 'unavailable';
  reason: string | null;
  retrieved_at: string;
  total_sessions: number;
  strategies: ShadowEvaluationRow[];
}

/** Provider-reported statistics only. Never filled with a locally computed value. */
export interface ProviderWinProbability {
  metric: string;
  baseline_variant: string;
  candidate_variant: string;
  baseline: EnforcementStrategy | null;
  candidate: EnforcementStrategy;
  chance_to_win: number;
  lift: number | null;
  credible_interval: [number, number] | null;
  source: 'flagsmith_management_api';
  retrieved_at: string;
}

export interface ProviderVariantResult {
  variant: string;
  identities: number | null;
  value_sum: number | null;
  value_sum_squares: number | null;
}

export interface ProviderResults {
  source: 'flagsmith_management_api';
  retrieved_at: string;
  validation_mode: 'live' | 'mocked';
  status: 'available' | 'pending' | 'incomplete' | 'malformed' | 'unavailable';
  reason: string | null;
  experiment_id: number | null;
  experiment_name: string | null;
  experiment_status: string | null;
  flag_name: string | null;
  feature_id: number | null;
  metric: string | null;
  metric_id: number | null;
  metric_attached: boolean;
  variants: ProviderVariantResult[];
  exposures_available: boolean;
  exposure_counts: Record<string, number>;
  statistics_available: boolean;
  win_probability: ProviderWinProbability | null;
  as_of: string | null;
  is_final: boolean | null;
  sample_size_warning: string | null;
  srm_p_value: number | null;
  warnings: string[];
}

export interface EventIngestionEvidence {
  source: 'flagsmith_management_api';
  retrieved_at: string;
  validation_mode: 'live' | 'mocked';
  status: 'verified' | 'pending' | 'not_delivered' | 'mismatch' | 'isolation_violation' | 'unavailable';
  reason: string | null;
  primary_metric: string;
  experiment_events: number;
  verified_receipts: number;
  identity_matches: number;
  identity_mismatches: number;
  identity_fingerprint_matches: number;
  identity_fingerprint_mismatches: number;
  fingerprint_missing: number;
  non_experiment_deliveries: number;
  warehouse_connections: Array<Record<string, unknown>>;
  event_names: string[];
  primary_metric_seen: boolean;
  manual_dashboard_verification_required: boolean;
  warnings: string[];
}

export interface ProviderDashboardState {
  source: 'flagsmith_management_api';
  retrieved_at: string;
  validation_mode: 'live' | 'mocked';
  results: ProviderResults;
  ingestion: EventIngestionEvidence | null;
}

export interface BatchRunRead {
  run_id: string;
  experiment_id: string;
  run_type: string;
  execution_mode: string;
  status: string;
  seed: number;
  config_fingerprint: string;
  assignment_fingerprint: string;
  total_count: number;
  completed_count: number;
  failed_count: number;
  pending_count: number;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
}

export interface BatchRunReport {
  [key: string]: unknown;
}

export interface RolloutRead {
  id: string;
  experiment_id: string;
  flag_name: string;
  current_strategy: EnforcementStrategy;
  proposed_strategy: EnforcementStrategy;
  current_percentage: number;
  target_percentage: number;
  status: string;
  approval_status: string;
  approved_by: string | null;
  approved_at: string | null;
  operator: string;
  rationale: string;
  evidence_json: string;
  flag_state_before_json: string;
  flag_state_after_json: string | null;
  config_version: string;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface RolloutEventRead {
  id: string;
  rollout_id: string;
  action: string;
  actor: string;
  reason: string;
  from_state: string | null;
  to_state: string | null;
  flag_state_before_json: string;
  flag_state_after_json: string;
  external_verified: boolean;
  created_at: string;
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

export interface ExperimentRunRequest {
  experiment_id: string;
  name?: string;
  description?: string;
  seed?: number;
  task_count?: number;
  execution_mode?: ExecutionMode;
  variants?: EnforcementStrategy[];
  agent_profiles?: string[];
  strategies?: EnforcementStrategy[];
  task_types?: string[];
  max_concurrency?: number;
  requests_per_minute?: number;
  timeout_seconds?: number;
  operator_approval?: boolean;
  source?: SourceTag;
}

export interface RolloutCreateRequest {
  experiment_id: string;
  flag_name?: string;
  current_strategy: EnforcementStrategy;
  proposed_strategy: EnforcementStrategy;
  current_percentage: number;
  target_percentage: number;
  rationale?: string;
  operator: string;
  evidence?: Record<string, unknown>;
}

export interface RolloutActionRequest {
  approved?: boolean;
  actor: string;
  reason?: string;
  expected_target_percentage?: number;
}

/** P3-17 approval-controlled rollout workflow. */
export interface ConfigurationChange {
  path: string;
  before: unknown;
  after: unknown;
}

export interface ConfigurationDiff {
  flag_name: string;
  changes: ConfigurationChange[];
}

export interface FlagVariantConfiguration {
  value: string;
  percentage: number;
}

export interface FlagConfiguration {
  flag_name: string;
  enabled: boolean;
  variants: Record<string, FlagVariantConfiguration>;
}

export interface RolloutProposalRead {
  id: string;
  experiment_id: string;
  flag_name: string;
  workflow: string;
  workflow_state: string;
  current_configuration: FlagConfiguration;
  original_configuration: FlagConfiguration;
  proposed_configuration: FlagConfiguration;
  applied_configuration: FlagConfiguration | null;
  configuration_diff: ConfigurationDiff | null;
  creator: string | null;
  approval_status: string;
  approved_by: string | null;
  approved_at: string | null;
  application_status: string;
  applied_by: string | null;
  applied_at: string | null;
  rollback_status: string;
  rolled_back_by: string | null;
  rolled_back_at: string | null;
  current_strategy: EnforcementStrategy;
  proposed_strategy: EnforcementStrategy;
  current_percentage: number;
  target_percentage: number;
  provider_status: string;
  provider_detail: string | null;
  rationale: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface RolloutProposalCreateRequest {
  experiment_id: string;
  proposed_strategy: EnforcementStrategy;
  target_percentage: number;
  actor: string;
  flag_name?: string;
  rationale?: string;
  evidence?: Record<string, unknown>;
}

export interface RolloutProposalActionRequest {
  actor: string;
  confirm: boolean;
  reason?: string;
  expected_target_percentage?: number;
}
