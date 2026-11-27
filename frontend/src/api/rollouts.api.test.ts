import { describe, expect, it, vi } from 'vitest';
import { apiPost } from './client';
import { rolloutsApi } from './rollouts.api';

vi.mock('./client', () => ({
  apiPost: vi.fn(),
  apiGet: vi.fn(),
  apiPatch: vi.fn(),
  API_BASE_URL: 'http://127.0.0.1:8000',
  apiClient: {},
}));

describe('rolloutsApi', () => {
  it('sets explicit approval on approve and start requests', async () => {
    vi.mocked(apiPost).mockResolvedValue({ id: 'rol_1' });
    await rolloutsApi.approve('rol_1', { actor: 'operator', reason: 'reviewed' });
    expect(apiPost).toHaveBeenLastCalledWith('/api/rollouts/rol_1/approve', {
      actor: 'operator', reason: 'reviewed', approved: true,
    });

    await rolloutsApi.start('rol_1', { actor: 'operator', reason: 'reviewed', expected_target_percentage: 25 });
    expect(apiPost).toHaveBeenLastCalledWith('/api/rollouts/rol_1/start', {
      actor: 'operator', reason: 'reviewed', expected_target_percentage: 25, approved: true,
    });
  });
});
