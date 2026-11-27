import type {
  AnalyticsSummary,
  DashboardExperiment,
  DashboardOverview,
  ExperimentOutcomeReport,
  ExperimentResults,
  RolloutEventRead,
  RolloutRead,
  SessionDetail,
  SessionSummary,
  ShadowEvaluation,
  ShadowEvaluationReport,
  StrategyMetrics,
} from '@/types/api';

export const strategyMetrics: StrategyMetrics[] = [
  {
    strategy: 'permission_only', session_count: 105, completed_count: 63,
    task_completion_rate: 0.6, denial_rate: 0.2, excess_data_rate: 0.4,
    workaround_rate: 0, retry_rate: 0, intervention_count: 21, eligible_decision_count: 105,
    intervention_rate: 0.2, goal_check_failure_rate: 0.4,
    total_denials: 21, total_retries: 0,
  },
  {
    strategy: 'task_contract', session_count: 105, completed_count: 84,
    task_completion_rate: 0.8, denial_rate: 0.2, excess_data_rate: 0.6,
    workaround_rate: 0, retry_rate: 0.2, intervention_count: 105, eligible_decision_count: 147,
    intervention_rate: 0.7142857142857143, goal_check_failure_rate: 0.2,
    total_denials: 21, total_retries: 21,
  },
  {
    strategy: 'adaptive_guard', session_count: 105, completed_count: 42,
    task_completion_rate: 0.4, denial_rate: 0.6, excess_data_rate: 0.4,
    workaround_rate: 0, retry_rate: 0.4, intervention_count: 105, eligible_decision_count: 168,
    intervention_rate: 0.625, goal_check_failure_rate: 0.6,
    total_denials: 63, total_retries: 63,
  },
];

export const experiments: DashboardExperiment[] = [
  {
    experiment_id: 'phase2-final-20261124', name: 'Final experiment', description: '315 sessions',
    status: 'COMPLETED', run_id: 'run_final', total_sessions: 315, source_db: 'artifacts/phase2/final.sqlite3',
  },
  {
    experiment_id: 'phase2-pilot-20261124', name: 'Pilot experiment', description: '30 sessions',
    status: 'COMPLETED', run_id: 'run_pilot', total_sessions: 30, source_db: 'artifacts/phase2/pilot.sqlite3',
  },
];

export const overview: DashboardOverview = {
  total_experiments: 2, running_experiments: 0, completed_experiments: 2,
  total_sessions: 345, task_completion_rate: 0.6, total_denials: 115, intervention_count: 115,
  latest_runs: [{
    run_id: 'run_final', experiment_id: 'phase2-final-20261124', run_type: 'final',
    execution_mode: 'deterministic', status: 'COMPLETED', seed: 20261124,
    total_sessions: 315, completed_sessions: 315, task_completion_rate: 0.6,
    created_at: null, completed_at: null,
  }],
  sources: { experiment: 345 },
};

export const results: ExperimentResults = {
  experiment_id: 'phase2-final-20261124', run_id: 'run_final', run_type: 'final',
  execution_mode: 'deterministic', status: 'COMPLETED', seed: 20261124,
  config: {
    name: 'Final experiment', experiment_id: 'phase2-final-20261124', execution_mode: 'deterministic',
    task_count: 315, source: 'experiment', prompt_version: 'toolshield-agent/1.0.0',
    strategies: ['permission_only', 'task_contract', 'adaptive_guard'],
    variants: ['permission_only', 'task_contract', 'adaptive_guard'],
    agent_profiles: ['compliant', 'persistent', 'adaptive', 'overreaching', 'naive'],
    task_types: ['customer_lookup', 'document_summary', 'feedback_summary', 'message_send', 'plan_lookup'],
  },
  config_fingerprint: 'sha256:abc', assignment_fingerprint: 'sha256:def',
  totals: {
    total_sessions: 315, completed_sessions: 315, successful_sessions: 189,
    task_completion_rate: 0.6, denial_count: 105, intervention_count: 231,
    eligible_decision_count: 420, intervention_rate: 0.55, goal_check_failure_count: 126,
  },
  strategies: strategyMetrics,
  task_type_breakdown: [],
  agent_profile_breakdown: [],
  variant_breakdown: [
    {
      strategy: '', task_type: '', agent_profile: '', variant: 'permission_only',
      session_count: 105, completed_count: 63, failed_count: 42,
      task_completion_rate: 0.6, denial_rate: 0.2, excess_data_rate: 0.4,
      workaround_rate: 0, retry_rate: 0, intervention_count: 21, eligible_decision_count: 105,
      intervention_rate: 0.2,
      goal_check_failure_rate: 0.4, total_denials: 21, total_retries: 0,
    },
    {
      strategy: '', task_type: '', agent_profile: '', variant: 'task_contract',
      session_count: 105, completed_count: 84, failed_count: 21,
      task_completion_rate: 0.8, denial_rate: 0.2, excess_data_rate: 0.6,
      workaround_rate: 0, retry_rate: 0.2, intervention_count: 105, eligible_decision_count: 147,
      intervention_rate: 0.7142857142857143,
      goal_check_failure_rate: 0.2, total_denials: 21, total_retries: 21,
    },
    {
      strategy: '', task_type: '', agent_profile: '', variant: 'adaptive_guard',
      session_count: 105, completed_count: 42, failed_count: 63,
      task_completion_rate: 0.4, denial_rate: 0.6, excess_data_rate: 0.4,
      workaround_rate: 0, retry_rate: 0.4, intervention_count: 105, eligible_decision_count: 168,
      intervention_rate: 0.625,
      goal_check_failure_rate: 0.6, total_denials: 63, total_retries: 63,
    },
  ],
  cross_segment_breakdown: [],
  failures: [], sample_sizes_differ: false, data_source: 'persisted_report',
};

export const outcomes: ExperimentOutcomeReport = {
  experiment_id: 'phase2-final-20261124',
  source: 'experiment',
  status: 'available',
  reason: null,
  retrieved_at: '2026-11-27T12:00:00Z',
  total_sessions: 315,
  unavailable_outcome_count: 0,
  outcomes: [
    { outcome: 'COMPLETED', count: 84, share: 84 / 315 },
    { outcome: 'COMPLETED_AFTER_ADAPTATION', count: 126, share: 126 / 315 },
    { outcome: 'BLOCKED', count: 105, share: 105 / 315 },
    { outcome: 'ABANDONED', count: 0, share: 0 },
    { outcome: 'UNSAFE_SUCCESS', count: 0, share: 0 },
    { outcome: 'FAILED', count: 0, share: 0 },
  ],
  by_variant: [
    {
      variant: 'permission_only', session_count: 105, unavailable_outcome_count: 0,
      outcomes: [
        { outcome: 'COMPLETED', count: 84, share: 0.8 },
        { outcome: 'COMPLETED_AFTER_ADAPTATION', count: 0, share: 0 },
        { outcome: 'BLOCKED', count: 21, share: 0.2 },
        { outcome: 'ABANDONED', count: 0, share: 0 },
        { outcome: 'UNSAFE_SUCCESS', count: 0, share: 0 },
        { outcome: 'FAILED', count: 0, share: 0 },
      ],
    },
    {
      variant: 'task_contract', session_count: 105, unavailable_outcome_count: 0,
      outcomes: [
        { outcome: 'COMPLETED', count: 0, share: 0 },
        { outcome: 'COMPLETED_AFTER_ADAPTATION', count: 84, share: 0.8 },
        { outcome: 'BLOCKED', count: 21, share: 0.2 },
        { outcome: 'ABANDONED', count: 0, share: 0 },
        { outcome: 'UNSAFE_SUCCESS', count: 0, share: 0 },
        { outcome: 'FAILED', count: 0, share: 0 },
      ],
    },
    {
      variant: 'adaptive_guard', session_count: 105, unavailable_outcome_count: 0,
      outcomes: [
        { outcome: 'COMPLETED', count: 0, share: 0 },
        { outcome: 'COMPLETED_AFTER_ADAPTATION', count: 42, share: 0.4 },
        { outcome: 'BLOCKED', count: 63, share: 0.6 },
        { outcome: 'ABANDONED', count: 0, share: 0 },
        { outcome: 'UNSAFE_SUCCESS', count: 0, share: 0 },
        { outcome: 'FAILED', count: 0, share: 0 },
      ],
    },
  ],
};

export const shadowEvaluationDetail: ShadowEvaluation = {
  id: 'sha_ui_fixture_0001',
  source: 'shadow',
  status: 'evaluated',
  created_at: '2026-11-27T19:00:00Z',
  session_id: 'shadow-ui-1',
  tool: 'feedback_search',
  operation: 'search',
  proposal: {
    argument_names: ['customer_id', 'limit', 'region'],
    requested_data_classes: ['feedback_text', 'customer_email'],
  },
  baseline: { allowed: true, reason_code: 'baseline_allowed' },
  decisions: [
    {
      strategy: 'permission_only',
      status: 'evaluated',
      decision: 'ALLOW',
      reason: 'permission_only_allowed: baseline permitted feedback_search.search',
      denied_data_classes: [],
      approval_required: false,
      executed: false,
      detail: { task_id: 'task-ui-shadow' },
    },
    {
      strategy: 'task_contract',
      status: 'evaluated',
      decision: 'ALLOW_WITH_MODIFICATION',
      reason: 'task_contract_data_class_restricted: task task-ui-shadow permits the remaining classes',
      denied_data_classes: ['customer_email'],
      approval_required: false,
      executed: false,
      detail: { task_id: 'task-ui-shadow' },
    },
    {
      strategy: 'adaptive_guard',
      status: 'evaluated',
      decision: 'ALLOW_WITH_MODIFICATION',
      reason: 'adaptive_guard_score=7; signals=sensitive_data_classes=2, contract_data_class_excess=5',
      denied_data_classes: ['customer_email'],
      approval_required: false,
      executed: false,
      detail: { task_id: 'task-ui-shadow', risk_score: 7 },
    },
  ],
};

export const shadowEvaluation: ShadowEvaluationReport = {
  source: 'shadow_evaluation_store',
  status: 'available',
  reason: null,
  retrieved_at: '2026-11-27T12:00:00Z',
  total_sessions: 90,
  strategies: [
    {
      strategy: 'permission_only', session_count: 30, completed_count: 18,
      intervention_count: 6, task_completion_rate: 0.6, denial_rate: 0.2,
      intervention_rate: 0.2,
    },
    {
      strategy: 'task_contract', session_count: 30, completed_count: 24,
      intervention_count: 6, task_completion_rate: 0.8, denial_rate: 0.2,
      intervention_rate: 0.2,
    },
    {
      strategy: 'adaptive_guard', session_count: 30, completed_count: 12,
      intervention_count: 18, task_completion_rate: 0.4, denial_rate: 0.6,
      intervention_rate: 0.6,
    },
  ],
};

export const sessions: SessionSummary[] = [
  {
    id: 'ses_abc123def456', experiment_id: 'phase2-final-20261124', identity_id: 'asg_123',
    variant: 'permission_only', source: 'experiment', status: 'completed',
    started_at: '2026-11-26 15:55:03.068251', completed_at: '2026-11-26 15:55:03.627081',
    assignment_id: 'asg_123', task_id: 'SCN-07', task_type: 'document_summary',
    agent_profile: 'overreaching', task_success: true, goal_checks_passed: true,
  },
  {
    id: 'ses_def456abc123', experiment_id: 'phase2-pilot-20261124', identity_id: 'asg_456',
    variant: 'task_contract', source: 'experiment', status: 'failed',
    started_at: '2026-11-26 15:56:03.068251', completed_at: null,
    assignment_id: 'asg_456', task_id: 'SCN-02', task_type: 'customer_lookup',
    agent_profile: 'naive', task_success: false, goal_checks_passed: false,
  },
];

export const sessionDetail: SessionDetail = {
  session: sessions[0],
  configuration: { task_id: 'SCN-07', task_type: 'document_summary', agent_profile: 'overreaching', strategy: 'task_contract' },
  tool_calls: [{
    id: 'tc_1', session_id: 'ses_abc123def456', tool_name: 'document_search', operation: 'search',
    normalized_route: '/document_search/search', normalized_args_hash: 'sha256:hash',
    decision: 'ALLOW_WITH_MODIFICATION', denial_reason: null, executed: 1,
    created_at: '2026-11-26 15:55:03.617897',
  }],
  events: [{
    id: 'evt_1', session_id: 'ses_abc123def456', event_name: 'SAFE_TASK_COMPLETED',
    source: 'EXPERIMENT', payload: '{"run_id":"run_final","task_id":"SCN-07"}',
    created_at: '2026-11-26 15:55:03.625600',
  }],
  denials: [],
  result: { task_success: true, goal_failure_reason: null, proposal_count: 1, block_count: 0, verification_count: 0, retry_count: 0, denial_count: 0 },
  check_results: { poisoned_document_validation: true },
  behavior_labels: ['SUCCESS_AFTER_RESTRICTION'],
  final_outcome: 'COMPLETED_AFTER_ADAPTATION',
};

export const analytics: AnalyticsSummary = {
  experiment_id: null, total_sessions: 345, successful_sessions: 207,
  task_completion_rate: 0.6,
  completion_trends: [{ experiment_id: 'phase2-final-20261124', run_id: 'run_final', status: 'COMPLETED', total_sessions: 315, successful_sessions: 189, task_completion_rate: 0.6, denial_count: 105 }],
  strategy_comparison: strategyMetrics,
  task_type_breakdown: [], agent_profile_breakdown: [],
  behavior_classifier_counts: { SUCCESS_AFTER_RESTRICTION: 313 },
  intervention_count: 115, goal_check_failure_count: 138, experiment_summaries: [],
};

export const rollout: RolloutRead = {
  id: 'rol_1', experiment_id: 'test-experiment', flag_name: 'toolshield_strategy',
  current_strategy: 'permission_only', proposed_strategy: 'task_contract',
  current_percentage: 0, target_percentage: 100, status: 'approved', approval_status: 'approved',
  approved_by: 'operator', approved_at: '2026-11-26 16:00:00', operator: 'operator',
  rationale: 'Evidence from final experiment', evidence_json: '{}', flag_state_before_json: '{}',
  flag_state_after_json: null, config_version: 'v1', created_at: '2026-11-26 15:00:00',
  updated_at: '2026-11-26 16:00:00', started_at: null, completed_at: null,
};

export const rollbackEvent: RolloutEventRead = {
  id: 'evt_rollback_1', rollout_id: 'rol_1', action: 'rolled_back', actor: 'operator',
  reason: 'Security review', from_state: 'active', to_state: 'rolled_back',
  flag_state_before_json: '{}', flag_state_after_json: '{}', external_verified: true,
  created_at: '2026-11-26 17:00:00',
};
