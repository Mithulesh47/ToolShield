import { apiGet, apiPost } from './client';
import type { ContractDraft, PredefinedTaskSpec, TaskContract } from '@/types/redteam';

export interface ContractDraftRequest {
  task_description: string;
  task_type: string;
  spec_id?: string;
}

export interface ContractValidation {
  accepted: boolean;
  spec_id: string;
  contract: TaskContract;
  validation_notes: string[];
  execution_authorized: boolean;
}

export const taskContractsApi = {
  predefined: () => apiGet<PredefinedTaskSpec[]>('/api/task-contracts/predefined'),
  draft: (payload: ContractDraftRequest) =>
    apiPost<ContractDraft>('/api/task-contracts/draft', payload),
  validate: (payload: { payload: unknown; task_type: string; spec_id?: string }) =>
    apiPost<ContractValidation>('/api/task-contracts/validate', payload),
};
