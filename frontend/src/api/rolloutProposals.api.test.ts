import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiGet, apiPost } from './client';
import { rolloutProposalsApi } from './rolloutProposals.api';

vi.mock('./client', () => ({
  apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn(),
  errorMessage: (error: unknown) => (error instanceof Error ? error.message : 'error'),
}));

describe('rolloutProposalsApi', () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockResolvedValue([]);
    vi.mocked(apiPost).mockResolvedValue({});
  });

  it('uses distinct approval and application endpoints with explicit confirmation', async () => {
    await rolloutProposalsApi.approve('prop_1', { actor: 'approver-1', confirm: true });
    expect(apiPost).toHaveBeenLastCalledWith('/api/rollout-proposals/prop_1/approve', {
      actor: 'approver-1', confirm: true,
    });
    await rolloutProposalsApi.apply('prop_1', { actor: 'applier-1', confirm: true });
    expect(apiPost).toHaveBeenLastCalledWith('/api/rollout-proposals/prop_1/apply', {
      actor: 'applier-1', confirm: true,
    });
    await rolloutProposalsApi.rollback('prop_1', { actor: 'roller-1', confirm: true });
    expect(apiPost).toHaveBeenLastCalledWith('/api/rollout-proposals/prop_1/rollback', {
      actor: 'roller-1', confirm: true,
    });
    expect(apiGet).not.toHaveBeenCalled();
  });

  it('reads proposals and their audit history', async () => {
    await rolloutProposalsApi.list('exp-1');
    expect(apiGet).toHaveBeenLastCalledWith('/api/rollout-proposals?experiment_id=exp-1');
    await rolloutProposalsApi.history('prop_1');
    expect(apiGet).toHaveBeenLastCalledWith('/api/rollout-proposals/prop_1/history');
  });
});
