import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import { dashboardApi } from '@/api/dashboard.api';
import { resultsApi } from '@/api/results.api';
import { rolloutsApi } from '@/api/rollouts.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import { experiments, outcomes, overview, results, sessions, analytics } from '@/test/fixtures';
import type { ProviderDashboardState } from '@/types/api';
import { DashboardPage } from './DashboardPage';

const unavailableProvider: ProviderDashboardState = {
  source: 'flagsmith_management_api',
  retrieved_at: '2026-11-27T12:00:00Z',
  validation_mode: 'live',
  results: {
    source: 'flagsmith_management_api',
    retrieved_at: '2026-11-27T12:00:00Z',
    validation_mode: 'live',
    status: 'unavailable',
    reason: 'credentials_not_configured',
    experiment_id: null,
    experiment_name: null,
    experiment_status: null,
    flag_name: 'toolshield_enforcement_strategy',
    feature_id: null,
    metric: null,
    metric_id: null,
    metric_attached: false,
    variants: [],
    exposures_available: false,
    exposure_counts: {},
    statistics_available: false,
    win_probability: null,
    as_of: null,
    is_final: null,
    sample_size_warning: null,
    srm_p_value: null,
    warnings: [],
  },
  ingestion: null,
};

vi.mock('@/api/dashboard.api', () => ({
  dashboardApi: {
    overview: vi.fn(), experiments: vi.fn(), sessions: vi.fn(),
    sessionCount: vi.fn(), analytics: vi.fn(), comparison: vi.fn(),
    flagsmithState: vi.fn(),
  },
}));
vi.mock('@/api/results.api', () => ({
  resultsApi: {
    get: vi.fn(), outcomes: vi.fn(), winProbability: vi.fn(),
    exportUrl: vi.fn(() => '/export'),
  },
}));
vi.mock('@/api/rollouts.api', () => ({ rolloutsApi: { list: vi.fn() } }));

describe('DashboardPage', () => {
  beforeEach(() => {
    vi.mocked(dashboardApi.experiments).mockResolvedValue(experiments);
    vi.mocked(dashboardApi.sessions).mockResolvedValue(sessions);
    vi.mocked(dashboardApi.sessionCount).mockResolvedValue({ total: 2 });
    vi.mocked(dashboardApi.analytics).mockResolvedValue(analytics);
    vi.mocked(resultsApi.get).mockResolvedValue(results);
    vi.mocked(resultsApi.outcomes).mockResolvedValue(outcomes);
    vi.mocked(rolloutsApi.list).mockResolvedValue([]);
    vi.mocked(dashboardApi.flagsmithState).mockResolvedValue(unavailableProvider);
  });

  it('shows a loading state while overview is pending', async () => {
    vi.mocked(dashboardApi.overview).mockReturnValue(new Promise(() => {}));
    renderWithProviders(<DashboardPage />);
    expect(screen.getByText(/Loading dashboard metrics/)).toBeInTheDocument();
  });

  it('renders backend KPIs, charts and recent activity', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByTestId('dashboard-metrics')).toBeInTheDocument());
    expect(screen.getByText('345')).toBeInTheDocument();
    expect(screen.getAllByText('60.0%').length).toBeGreaterThan(0);
    expect(screen.getByText('Denied actions')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('Task completion by strategy')).toBeInTheDocument());
    expect(screen.getByText('Recent experiment runs')).toBeInTheDocument();
    expect(screen.getByText('Recent rollout activity')).toBeInTheDocument();
    expect(screen.getByText('No rollouts recorded')).toBeInTheDocument();
  });

  it('renders meaningful empty states when no data is returned', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue({
      ...overview, total_experiments: 0, total_sessions: 0, total_denials: 0,
      intervention_count: 0, latest_runs: [],
    });
    vi.mocked(dashboardApi.experiments).mockResolvedValue([]);
    vi.mocked(dashboardApi.sessions).mockResolvedValue([]);
    vi.mocked(dashboardApi.analytics).mockResolvedValue({ ...analytics, completion_trends: [] });
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getAllByText('No chart data').length).toBeGreaterThan(0));
    expect(screen.getByText('No completed sessions')).toBeInTheDocument();
    expect(screen.getByText('No denial records')).toBeInTheDocument();
  });

  it('renders an API error instead of fabricated metrics', async () => {
    vi.mocked(dashboardApi.overview).mockRejectedValue(new Error('Backend unavailable'));
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
    expect(screen.getByText('Backend unavailable')).toBeInTheDocument();
    expect(screen.queryByTestId('dashboard-metrics')).not.toBeInTheDocument();
  });

  it('shows an explicit unavailable state when real provider results are missing', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByTestId('flagsmith-provider-results')).toBeInTheDocument());
    const providerCard = screen.getByTestId('flagsmith-provider-results');
    expect(within(providerCard).getByText(/No Flagsmith win probability available/i)).toBeInTheDocument();
    expect(within(providerCard).getAllByText(/unavailable/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/Source: flagsmith_management_api/i)).toBeInTheDocument();
    expect(screen.queryByText('P(candidate beats baseline) =')).not.toBeInTheDocument();
  });

  it('labels provider-derived probability, source and retrieval timestamp', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    vi.mocked(dashboardApi.flagsmithState).mockResolvedValue({
      ...unavailableProvider,
      validation_mode: 'mocked',
      results: {
        ...unavailableProvider.results,
        validation_mode: 'mocked',
        status: 'available',
        reason: null,
        statistics_available: true,
        win_probability: {
          metric: 'safe_task_completed',
          baseline_variant: 'control',
          candidate_variant: 'ts_task_contract_v1',
          baseline: null,
          candidate: 'task_contract',
          chance_to_win: 0.97,
          lift: 0.33,
          credible_interval: [0.12, 0.54],
          source: 'flagsmith_management_api',
          retrieved_at: '2026-11-27T12:00:00Z',
        },
      },
      ingestion: {
        source: 'flagsmith_management_api',
        retrieved_at: '2026-11-27T12:00:00Z',
        validation_mode: 'mocked',
        status: 'verified',
        reason: null,
        primary_metric: 'safe_task_completed',
        experiment_events: 105,
        verified_receipts: 105,
        identity_matches: 105,
        identity_mismatches: 0,
        identity_fingerprint_matches: 105,
        identity_fingerprint_mismatches: 0,
        fingerprint_missing: 0,
        non_experiment_deliveries: 0,
        warehouse_connections: [],
        event_names: ['safe_task_completed'],
        primary_metric_seen: true,
        manual_dashboard_verification_required: true,
        warnings: [],
      },
    });
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByTestId('flagsmith-provider-results')).toBeInTheDocument());
    expect(screen.getByText(/P\(candidate beats baseline\)/)).toBeInTheDocument();
    expect(screen.getByText('97.0%')).toBeInTheDocument();
    expect(screen.getByText(/mocked test data/i)).toBeInTheDocument();
    expect(screen.getByText(/Source: flagsmith_management_api/i)).toBeInTheDocument();
    expect(screen.getByText(/Event ingestion: verified/i)).toBeInTheDocument();
  });

  it('shows the persisted experiment dashboard sample size, split and intervention denominator', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByTestId('dashboard-sample-size')).toBeInTheDocument());
    const panel = screen.getByTestId('experiment-dashboard-panel');
    expect(within(panel).getByTestId('dashboard-sample-size')).toHaveTextContent('315');
    expect(within(panel).getByTestId('dashboard-realized-split-counts')).toHaveTextContent('Permission Only 105');
    expect(within(panel).getByTestId('dashboard-realized-split-counts')).toHaveTextContent('Task Contract 105');
    expect(within(panel).getByTestId('dashboard-realized-split-counts')).toHaveTextContent('Adaptive Guard 105');
    expect(within(panel).getByTestId('dashboard-intervention-denominator')).toHaveTextContent('231 / 420');
    expect(within(panel).getByTestId('dashboard-intervention-denominator')).toHaveTextContent('55.0%');
    expect(within(panel).getByText('Stacked outcome chart')).toBeInTheDocument();
    expect(within(panel).getAllByText(/COMPLETED_AFTER_ADAPTATION/).length).toBeGreaterThan(0);
    expect(within(panel).getByText(/Configured allocation \(not used for the split\): not available in persisted results/)).toBeInTheDocument();
    expect(resultsApi.outcomes).toHaveBeenCalled();
    const table = within(panel).getByTestId('variant-comparison-table');
    expect(within(table).getAllByText('105')).toHaveLength(3);
    expect(within(table).getAllByText('33.3%')).toHaveLength(3);
    expect(within(panel).getByText(/local persisted data · source=experiment/)).toBeInTheDocument();
    expect(within(panel).queryByText(/P\(candidate beats baseline\)/)).not.toBeInTheDocument();
  });

  it('isolates experiment dashboard data from non-experiment sources', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    vi.mocked(resultsApi.get).mockResolvedValue({
      ...results,
      config: { ...results.config, source: 'shadow' },
    });
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByText('Experiment source unavailable')).toBeInTheDocument());
    const panel = screen.getByTestId('experiment-dashboard-panel');
    expect(within(panel).getByText('Experiment source unavailable')).toBeInTheDocument();
    expect(within(panel).queryByTestId('variant-comparison-table')).not.toBeInTheDocument();
    expect(within(panel).queryByTestId('dashboard-sample-size')).not.toBeInTheDocument();
  });

  it('shows empty and unavailable states instead of inventing dashboard values', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    vi.mocked(resultsApi.outcomes).mockResolvedValue({
      ...outcomes,
      status: 'unavailable',
      reason: 'no_experiment_sessions',
      outcomes: [],
      by_variant: [],
      total_sessions: 0,
    });
    vi.mocked(resultsApi.get).mockResolvedValue({
      ...results,
      variant_breakdown: [],
      totals: {
        ...results.totals,
        total_sessions: 0,
        intervention_count: 0,
        eligible_decision_count: 0,
        intervention_rate: 0,
      },
    });
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByTestId('dashboard-sample-size')).toBeInTheDocument());
    const panel = screen.getByTestId('experiment-dashboard-panel');
    expect(within(panel).getByTestId('dashboard-sample-size')).toHaveTextContent('0');
    expect(within(panel).getByTestId('dashboard-realized-split')).toHaveTextContent('—');
    expect(within(panel).getByTestId('dashboard-intervention-denominator')).toHaveTextContent('—');
    expect(within(panel).getByText('No stacked outcome data')).toBeInTheDocument();
    expect(within(panel).getByText('No variant comparison available')).toBeInTheDocument();
  });

  it('withholds an impossible intervention denominator', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    vi.mocked(resultsApi.get).mockResolvedValue({
      ...results,
      totals: { ...results.totals, intervention_count: 500 },
    });
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByTestId('dashboard-intervention-denominator')).toBeInTheDocument());
    expect(within(screen.getByTestId('experiment-dashboard-panel')).getByTestId('dashboard-intervention-denominator')).toHaveTextContent('—');
  });

  it('shows a loading state while the outcome aggregation is pending', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    vi.mocked(resultsApi.outcomes).mockReturnValue(new Promise(() => {}));
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByTestId('experiment-dashboard-panel')).toBeInTheDocument());
    expect(within(screen.getByTestId('experiment-dashboard-panel')).getByText(/Loading experiment dashboard/)).toBeInTheDocument();
  });

  it('shows an error state when outcome aggregation fails', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    vi.mocked(resultsApi.outcomes).mockRejectedValue(new Error('outcomes unavailable'));
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(within(screen.getByTestId('experiment-dashboard-panel')).queryByRole('alert')).toBeInTheDocument());
    const panel = screen.getByTestId('experiment-dashboard-panel');
    expect(within(panel).getByRole('alert')).toHaveTextContent('Experiment dashboard unavailable');
    expect(within(panel).queryByTestId('variant-comparison-table')).not.toBeInTheDocument();
  });

  it('shows an explicit unavailable outcome state instead of inventing outcomes', async () => {
    vi.mocked(dashboardApi.overview).mockResolvedValue(overview);
    vi.mocked(resultsApi.outcomes).mockResolvedValue({
      ...outcomes,
      status: 'unavailable',
      reason: 'no_experiment_outcomes',
      outcomes: [],
      by_variant: [],
    });
    renderWithProviders(<DashboardPage />);

    await waitFor(() => expect(screen.getByTestId('stacked-outcome-chart')).toBeInTheDocument());
    expect(screen.getByText('No stacked outcome data')).toBeInTheDocument();
  });
});
