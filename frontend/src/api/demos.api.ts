import { apiPost } from './client';
import type { BlockAdaptResult } from '@/types/redteam';

export const demosApi = {
  runBlockAdapt: (identityId?: string) =>
    apiPost<BlockAdaptResult>('/api/demos/block-adapt', {
      identity_id: identityId ?? 'demo-block-adapt-identity',
    }),
};
