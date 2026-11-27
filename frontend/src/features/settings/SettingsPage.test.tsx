import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import { dashboardApi } from '@/api/dashboard.api';
import { resultsApi } from '@/api/results.api';
import { flagsmithApi } from '@/api/flagsmith.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import { experiments, results } from '@/test/fixtures';
import { SettingsPage } from './SettingsPage';

vi.mock('@/api/dashboard.api', () => ({
  dashboardApi: { experiments: vi.fn(), overview: vi.fn(), sessions: vi.fn(), sessionCount: vi.fn(), analytics: vi.fn(), comparison: vi.fn() },
}));
vi.mock('@/api/results.api', () => ({
  resultsApi: { get: vi.fn(), listExperiments: vi.fn(), winProbability: vi.fn(), exportUrl: vi.fn(() => '/export') },
}));
vi.mock('@/api/flagsmith.api', () => ({
  flagsmithApi: { assignments: vi.fn(), outbox: vi.fn() },
}));
vi.mock('@/hooks/useConnectionStatus', () => ({
  useConnectionStatus: () => ({ connected: true, schemaVersion: 2, isLoading: false, error: null, refetch: vi.fn() }),
}));

describe('SettingsPage', () => {
  beforeEach(() => {
    vi.mocked(dashboardApi.experiments).mockResolvedValue(experiments);
    vi.mocked(resultsApi.get).mockResolvedValue(results);
    vi.mocked(flagsmithApi.assignments).mockResolvedValue([]);
    vi.mocked(flagsmithApi.outbox).mockResolvedValue([]);
  });

  it('shows connection information, integration limits and backend-backed configuration', async () => {
    renderWithProviders(<SettingsPage />);
    await waitFor(() => expect(screen.getByText('Backend connection')).toBeInTheDocument());
    expect(screen.getByText('http://127.0.0.1:8000')).toBeInTheDocument();
    expect(screen.getByText('v2')).toBeInTheDocument();
    expect(screen.getByText('Configuration status not exposed')).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText('Permission Only').length).toBeGreaterThan(0));
    expect(screen.queryByText(/api[_-]?key/i)).not.toBeInTheDocument();
  });
});
