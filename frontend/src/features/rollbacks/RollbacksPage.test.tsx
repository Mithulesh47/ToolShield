import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import { rolloutsApi } from '@/api/rollouts.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import { rollout, rollbackEvent } from '@/test/fixtures';
import { RollbacksPage } from './RollbacksPage';

vi.mock('@/api/rollouts.api', () => ({
  rolloutsApi: {
    list: vi.fn(), history: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(),
    requestApproval: vi.fn(), approve: vi.fn(), start: vi.fn(), pause: vi.fn(), rollback: vi.fn(),
  },
}));

describe('RollbacksPage', () => {
  beforeEach(() => {
    vi.mocked(rolloutsApi.list).mockResolvedValue([rollout]);
    vi.mocked(rolloutsApi.history).mockResolvedValue([rollbackEvent]);
  });

  it('derives rollback records from the backend audit trail', async () => {
    renderWithProviders(<RollbacksPage />);
    await waitFor(() => expect(screen.getByTestId('rollback-row')).toBeInTheDocument());
    expect(screen.getByText('Task Contract')).toBeInTheDocument();
    expect(screen.getByText('Permission Only')).toBeInTheDocument();
    expect(screen.getByText('Security review')).toBeInTheDocument();
    expect(screen.getByText('operator')).toBeInTheDocument();
    expect(screen.getByText('Flag verified')).toBeInTheDocument();
  });

  it('preserves an empty history instead of inventing records', async () => {
    vi.mocked(rolloutsApi.history).mockResolvedValue([]);
    renderWithProviders(<RollbacksPage />);
    await waitFor(() => expect(screen.getByText('No rollbacks recorded')).toBeInTheDocument());
  });
});
