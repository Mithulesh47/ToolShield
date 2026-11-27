import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import { dashboardApi } from '@/api/dashboard.api';
import { resultsApi } from '@/api/results.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import { analytics, experiments, results } from '@/test/fixtures';
import { AnalyticsPage } from './AnalyticsPage';

vi.mock('@/api/dashboard.api', () => ({
  dashboardApi: { experiments: vi.fn(), overview: vi.fn(), sessions: vi.fn(), sessionCount: vi.fn(), analytics: vi.fn(), comparison: vi.fn() },
}));
vi.mock('@/api/results.api', () => ({
  resultsApi: { get: vi.fn(), listExperiments: vi.fn(), winProbability: vi.fn(), exportUrl: vi.fn(() => '/export') },
}));

describe('AnalyticsPage', () => {
  beforeEach(() => {
    vi.mocked(dashboardApi.experiments).mockResolvedValue(experiments);
    vi.mocked(dashboardApi.analytics).mockResolvedValue(analytics);
    vi.mocked(resultsApi.get).mockResolvedValue(results);
  });

  it('renders aggregates, trends and behavior metrics from the API', async () => {
    renderWithProviders(<AnalyticsPage />);
    await waitFor(() => expect(screen.getByTestId('analytics-metrics')).toBeInTheDocument());
    expect(screen.getByText('345')).toBeInTheDocument();
    expect(screen.getByText('Completion by run')).toBeInTheDocument();
    expect(screen.getByText('Denial trend')).toBeInTheDocument();
    expect(screen.getByText('Behavior-classifier counts')).toBeInTheDocument();
    expect(screen.getByText('Strategy comparison')).toBeInTheDocument();
    expect(screen.getByText('Date range unavailable')).toBeInTheDocument();
  });

  it('exposes experiment, variant and task-type filters backed by real options', async () => {
    renderWithProviders(<AnalyticsPage />);
    await waitFor(() => expect(screen.getByTestId('analytics-metrics')).toBeInTheDocument());
    expect(screen.getByRole('combobox', { name: 'Filter analytics by experiment' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Filter analytics by variant' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Filter analytics by task type' })).toBeInTheDocument();
    expect(screen.queryByText('Segment view')).not.toBeInTheDocument();
  });

  it('shows a backend error without rendering invented analytics', async () => {
    vi.mocked(dashboardApi.analytics).mockRejectedValue(new Error('Analytics backend error'));
    renderWithProviders(<AnalyticsPage />);
    await waitFor(() => expect(screen.getByText('Analytics backend error')).toBeInTheDocument());
    expect(screen.queryByTestId('analytics-metrics')).not.toBeInTheDocument();
  });
});
