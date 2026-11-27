import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { dashboardApi } from '@/api/dashboard.api';
import { experimentsApi } from '@/api/experiments.api';
import { resultsApi } from '@/api/results.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import { experiments, results } from '@/test/fixtures';
import { ExperimentsPage } from './ExperimentsPage';
import { ExperimentDetailPage } from './ExperimentDetailPage';

vi.mock('@/api/dashboard.api', () => ({
  dashboardApi: { experiments: vi.fn(), overview: vi.fn(), sessions: vi.fn(), sessionCount: vi.fn(), analytics: vi.fn(), comparison: vi.fn() },
}));
vi.mock('@/api/experiments.api', () => ({
  experimentsApi: {
    listMetadata: vi.fn(), getMetadata: vi.fn(), createMetadata: vi.fn(),
    listRuns: vi.fn(), getRun: vi.fn(), getRunReport: vi.fn(), startPilot: vi.fn(), startFinal: vi.fn(), resumeRun: vi.fn(),
  },
}));
vi.mock('@/api/results.api', () => ({
  resultsApi: {
    get: vi.fn(), listExperiments: vi.fn(), winProbability: vi.fn(), exportUrl: vi.fn(() => '/export'),
  },
}));

describe('ExperimentsPage', () => {
  beforeEach(() => {
    vi.mocked(dashboardApi.experiments).mockResolvedValue(experiments);
    vi.mocked(experimentsApi.listMetadata).mockResolvedValue([
      { id: experiments[0].experiment_id, name: 'Final experiment', description: '', created_at: '2026-11-26T10:00:00', status: 'COMPLETED' },
    ]);
    vi.mocked(experimentsApi.listRuns).mockResolvedValue([]);
    vi.mocked(resultsApi.get).mockResolvedValue(results);
  });

  it('lists experiments with ID, status, sessions, mode and variants', async () => {
    renderWithProviders(<ExperimentsPage />);
    await waitFor(() => expect(screen.getAllByTestId('experiment-row')).toHaveLength(2));
    expect(screen.getByText('Final experiment')).toBeInTheDocument();
    expect(screen.getAllByText('phase2-final-20261124').length).toBeGreaterThan(0);
    expect(screen.getAllByText('315').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Permission Only').length).toBeGreaterThan(0);
  });

  it('filters the listing by search text', async () => {
    const user = userEvent.setup();
    renderWithProviders(<ExperimentsPage />);
    await waitFor(() => expect(screen.getAllByTestId('experiment-row')).toHaveLength(2));
    await user.type(screen.getByLabelText('Search experiments'), 'pilot');
    await waitFor(() => expect(screen.getAllByTestId('experiment-row')).toHaveLength(1));
    expect(screen.getByText('Pilot experiment')).toBeInTheDocument();
  });

  it('shows an error when experiment listing fails', async () => {
    vi.mocked(dashboardApi.experiments).mockRejectedValue(new Error('Experiments API down'));
    renderWithProviders(<ExperimentsPage />);
    await waitFor(() => expect(screen.getByText('Experiments API down')).toBeInTheDocument());
  });
});

describe('ExperimentDetailPage', () => {
  beforeEach(() => {
    vi.mocked(experimentsApi.listMetadata).mockResolvedValue([{
      id: results.experiment_id, name: 'Final experiment', description: '',
      created_at: '2026-11-26T10:00:00', status: 'COMPLETED',
    }]);
    vi.mocked(experimentsApi.listRuns).mockResolvedValue([]);
    vi.mocked(resultsApi.get).mockResolvedValue(results);
  });

  it('renders configuration, persisted results and strategy metrics', async () => {
    renderWithProviders(<ExperimentDetailPage />, {
      route: `/experiments/${results.experiment_id}`,
      path: '/experiments/:experimentId',
    });
    await waitFor(() => expect(screen.getByText('Strategy results')).toBeInTheDocument());
    expect(screen.getByText('Persisted totals')).toBeInTheDocument();
    expect(screen.getAllByText('60.0%').length).toBeGreaterThan(0);
    expect(screen.getByText('80.0%')).toBeInTheDocument();
    expect(screen.getByText('Execution history')).toBeInTheDocument();
  });

  it('shows a missing-experiment state on 404', async () => {
    vi.mocked(resultsApi.get).mockRejectedValue(new Error('404 Not Found'));
    renderWithProviders(<ExperimentDetailPage />, {
      route: '/experiments/missing',
      path: '/experiments/:experimentId',
    });
    await waitFor(() => expect(screen.getByText('404 Not Found')).toBeInTheDocument());
  });
});
