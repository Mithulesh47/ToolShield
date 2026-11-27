import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { rolloutsApi } from '@/api/rollouts.api';
import { rolloutProposalsApi } from '@/api/rolloutProposals.api';
import { experimentsApi } from '@/api/experiments.api';
import { resultsApi } from '@/api/results.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import { results, rollout } from '@/test/fixtures';
import { RolloutsPage } from './RolloutsPage';

vi.mock('@/api/rollouts.api', () => ({
  rolloutsApi: {
    list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(),
    requestApproval: vi.fn(), approve: vi.fn(), start: vi.fn(), pause: vi.fn(),
    rollback: vi.fn(), history: vi.fn(),
  },
}));
vi.mock('@/api/rolloutProposals.api', () => ({
  rolloutProposalsApi: {
    list: vi.fn(), get: vi.fn(), create: vi.fn(),
    approve: vi.fn(), apply: vi.fn(), rollback: vi.fn(), history: vi.fn(),
  },
}));
vi.mock('@/api/experiments.api', () => ({
  experimentsApi: { listMetadata: vi.fn(), getMetadata: vi.fn(), createMetadata: vi.fn(), listRuns: vi.fn(), getRunReport: vi.fn() },
}));
vi.mock('@/api/results.api', () => ({
  resultsApi: { get: vi.fn(), winProbability: vi.fn(), listExperiments: vi.fn(), exportUrl: vi.fn(() => '/export') },
}));

describe('RolloutsPage', () => {
  beforeEach(() => {
    vi.mocked(rolloutsApi.list).mockResolvedValue([rollout]);
    vi.mocked(rolloutsApi.history).mockResolvedValue([]);
    vi.mocked(experimentsApi.listMetadata).mockResolvedValue([]);
    vi.mocked(resultsApi.get).mockResolvedValue(results);
    vi.mocked(rolloutProposalsApi.list).mockResolvedValue([]);
    vi.mocked(rolloutProposalsApi.history).mockResolvedValue([]);
  });

  it('requires explicit typed confirmation before starting a rollout', async () => {
    const user = userEvent.setup();
    vi.mocked(rolloutsApi.start).mockResolvedValue({ ...rollout, status: 'active' });
    renderWithProviders(<RolloutsPage />);

    await waitFor(() => expect(screen.getByTestId('rollout-row')).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Start' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/changes the feature flag allocation/)).toBeInTheDocument();
    const confirm = within(dialog).getByRole('button', { name: 'Start' });
    expect(confirm).toBeDisabled();

    await user.type(within(dialog).getByLabelText('Operator identity'), 'operator-1');
    await user.type(within(dialog).getByLabelText(/Type 100 to confirm/), '100');
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);

    await waitFor(() => expect(rolloutsApi.start).toHaveBeenCalledTimes(1));
    // The API layer adds `approved: true`; the page sends the explicit operator payload.
    expect(rolloutsApi.start).toHaveBeenCalledWith('rol_1', expect.objectContaining({
      actor: 'operator-1', reason: '', expected_target_percentage: 100,
    }));
    await waitFor(() => expect(screen.getByText(/Start confirmed by backend/)).toBeInTheDocument());
  });

  it('shows the backend failure message and does not claim success', async () => {
    const user = userEvent.setup();
    vi.mocked(rolloutsApi.start).mockRejectedValue(new Error('flagsmith verification failed'));
    renderWithProviders(<RolloutsPage />);

    await waitFor(() => expect(screen.getByTestId('rollout-row')).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Start' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Operator identity'), 'operator-1');
    await user.type(within(dialog).getByLabelText(/Type 100 to confirm/), '100');
    await user.click(within(dialog).getByRole('button', { name: 'Start' }));

    await waitFor(() => expect(screen.getAllByText(/flagsmith verification failed/).length).toBeGreaterThan(0));
    expect(screen.queryByText(/confirmed by backend/)).not.toBeInTheDocument();
  });

  it('shows an empty state when no rollouts exist', async () => {
    vi.mocked(rolloutsApi.list).mockResolvedValue([]);
    renderWithProviders(<RolloutsPage />);
    await waitFor(() => expect(screen.getByText('No rollouts')).toBeInTheDocument());
  });
});
