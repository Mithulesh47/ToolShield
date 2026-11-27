import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { rolloutProposalsApi } from '@/api/rolloutProposals.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import type { RolloutEventRead, RolloutProposalRead } from '@/types/api';
import { ApprovalWorkflowPanel } from './ApprovalWorkflowPanel';

vi.mock('@/api/rolloutProposals.api', () => ({
  rolloutProposalsApi: {
    list: vi.fn(), get: vi.fn(), create: vi.fn(),
    approve: vi.fn(), apply: vi.fn(), rollback: vi.fn(), history: vi.fn(),
  },
}));

const original = {
  flag_name: 'toolshield_enforcement_strategy',
  enabled: true,
  variants: {
    ts_adaptive_guard_v1: { value: 'adaptive_guard', percentage: 33.33 },
    ts_permission_only_v1: { value: 'permission_only', percentage: 33.34 },
    ts_task_contract_v1: { value: 'task_contract', percentage: 33.33 },
  },
};
const proposed = {
  ...original,
  variants: {
    ...original.variants,
    ts_adaptive_guard_v1: { value: 'adaptive_guard', percentage: 100 },
    ts_permission_only_v1: { value: 'permission_only', percentage: 0 },
    ts_task_contract_v1: { value: 'task_contract', percentage: 0 },
  },
};

function proposal(overrides: Partial<RolloutProposalRead> = {}): RolloutProposalRead {
  return {
    id: 'prop_1',
    experiment_id: 'exp-1',
    flag_name: 'toolshield_enforcement_strategy',
    workflow: 'proposal',
    workflow_state: 'proposed',
    current_configuration: original,
    original_configuration: original,
    proposed_configuration: proposed,
    applied_configuration: null,
    configuration_diff: {
      flag_name: 'toolshield_enforcement_strategy',
      changes: [
        { path: 'variants.ts_adaptive_guard_v1.percentage', before: 33.33, after: 100 },
        { path: 'variants.ts_permission_only_v1.percentage', before: 33.34, after: 0 },
        { path: 'variants.ts_task_contract_v1.percentage', before: 33.33, after: 0 },
      ],
    },
    creator: 'proposer-1',
    approval_status: 'pending',
    approved_by: null,
    approved_at: null,
    application_status: 'not_applied',
    applied_by: null,
    applied_at: null,
    rollback_status: 'not_rolled_back',
    rolled_back_by: null,
    rolled_back_at: null,
    current_strategy: 'permission_only',
    proposed_strategy: 'adaptive_guard',
    current_percentage: 33.34,
    target_percentage: 100,
    provider_status: 'not_attempted',
    provider_detail: null,
    rationale: 'measured improvement',
    status: 'draft',
    created_at: '2026-11-27T10:00:00Z',
    updated_at: '2026-11-27T10:00:00Z',
    ...overrides,
  };
}

const events: RolloutEventRead[] = [
  {
    id: 'revt_1', rollout_id: 'prop_1', action: 'proposed', actor: 'proposer-1',
    reason: 'measured improvement', from_state: null, to_state: 'proposed',
    flag_state_before_json: '{}', flag_state_after_json: '{}',
    external_verified: false, created_at: '2026-11-27T10:00:00Z',
  },
];

describe('ApprovalWorkflowPanel', () => {
  beforeEach(() => {
    vi.mocked(rolloutProposalsApi.list).mockResolvedValue([proposal()]);
    vi.mocked(rolloutProposalsApi.history).mockResolvedValue(events);
    vi.mocked(rolloutProposalsApi.create).mockResolvedValue(proposal());
    vi.mocked(rolloutProposalsApi.approve).mockResolvedValue(
      proposal({ workflow_state: 'approved', approval_status: 'approved', approved_by: 'approver-1' }),
    );
    vi.mocked(rolloutProposalsApi.apply).mockResolvedValue(
      proposal({ workflow_state: 'applied', application_status: 'applied', provider_status: 'verified' }),
    );
    vi.mocked(rolloutProposalsApi.rollback).mockResolvedValue(
      proposal({ workflow_state: 'rolled_back', rollback_status: 'rolled_back', provider_status: 'verified' }),
    );
  });

  async function review() {
    const user = userEvent.setup();
    renderWithProviders(<ApprovalWorkflowPanel experiments={[{ id: 'exp-1', name: 'Experiment 1' }]} />);
    await waitFor(() => expect(screen.getByTestId('proposal-row')).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByTestId('proposal-detail')).toBeInTheDocument());
    return user;
  }

  it('shows flag, configurations, exact diff, actors, statuses and audit history', async () => {
    await review();
    expect(screen.getByTestId('detail-flag-name')).toHaveTextContent('toolshield_enforcement_strategy');
    expect(screen.getByTestId('current-config')).toHaveTextContent('33.33%');
    expect(screen.getByTestId('proposed-config')).toHaveTextContent('100%');
    expect(screen.getAllByTestId('config-diff-row')).toHaveLength(3);
    expect(screen.getByTestId('proposal-detail')).toHaveTextContent('proposer-1');
    expect(screen.getByTestId('proposal-detail')).toHaveTextContent('Not Applied');
    expect(screen.getByTestId('proposal-detail')).toHaveTextContent('Not Rolled Back');
    await waitFor(() => expect(screen.getByTestId('workflow-history-row')).toHaveTextContent('proposer-1'));
  });

  it('requires a typed confirmation and keeps approval separate from application', async () => {
    const user = await review();
    await user.click(screen.getByTestId('workflow-approve'));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByTestId('approval-no-mutation')).toHaveTextContent('does not mutate the flag');
    expect(within(dialog).getAllByTestId('config-diff-row')).toHaveLength(3);
    const confirm = within(dialog).getByRole('button', { name: 'Approve only' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Operator identity'), 'approver-1');
    await user.type(within(dialog).getByLabelText(/Type APPROVE to confirm/), 'APPROVE');
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(rolloutProposalsApi.approve).toHaveBeenCalledTimes(1));
    expect(rolloutProposalsApi.approve).toHaveBeenCalledWith(
      'prop_1', expect.objectContaining({ actor: 'approver-1', confirm: true }),
    );
    expect(rolloutProposalsApi.apply).not.toHaveBeenCalled();
  });

  it('applies only after approval with its own typed confirmation', async () => {
    vi.mocked(rolloutProposalsApi.list).mockResolvedValue([
      proposal({ workflow_state: 'approved', approval_status: 'approved', approved_by: 'approver-1' }),
    ]);
    const user = await review();
    await waitFor(() => expect(screen.getByTestId('workflow-apply')).toBeInTheDocument());
    await user.click(screen.getByTestId('workflow-apply'));
    const dialog = await screen.findByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Apply now' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Operator identity'), 'applier-1');
    await user.type(within(dialog).getByLabelText(/Type APPLY to confirm/), 'APPLY');
    await user.click(confirm);
    await waitFor(() => expect(rolloutProposalsApi.apply).toHaveBeenCalledTimes(1));
    expect(rolloutProposalsApi.approve).not.toHaveBeenCalled();
  });

  it('rolls back only after application with its own typed confirmation', async () => {
    vi.mocked(rolloutProposalsApi.list).mockResolvedValue([
      proposal({
        workflow_state: 'applied', application_status: 'applied',
        applied_by: 'applier-1', provider_status: 'verified',
        applied_configuration: proposed,
      }),
    ]);
    const user = await review();
    await waitFor(() => expect(screen.getByTestId('workflow-rollback')).toBeInTheDocument());
    await user.click(screen.getByTestId('workflow-rollback'));
    const dialog = await screen.findByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Roll back now' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Operator identity'), 'roller-1');
    await user.type(within(dialog).getByLabelText(/Type ROLLBACK to confirm/), 'ROLLBACK');
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(rolloutProposalsApi.rollback).toHaveBeenCalledTimes(1));
    expect(rolloutProposalsApi.rollback).toHaveBeenCalledWith(
      'prop_1', expect.objectContaining({ actor: 'roller-1', confirm: true }),
    );
    expect(rolloutProposalsApi.approve).not.toHaveBeenCalled();
    expect(rolloutProposalsApi.apply).not.toHaveBeenCalled();
  });

  it('shows provider failures without claiming success', async () => {
    vi.mocked(rolloutProposalsApi.apply).mockRejectedValue(new Error('flagsmith write rejected'));
    vi.mocked(rolloutProposalsApi.list).mockResolvedValue([
      proposal({ workflow_state: 'approved', approval_status: 'approved' }),
    ]);
    const user = await review();
    await waitFor(() => expect(screen.getByTestId('workflow-apply')).toBeInTheDocument());
    await user.click(screen.getByTestId('workflow-apply'));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Operator identity'), 'applier-1');
    await user.type(within(dialog).getByLabelText(/Type APPLY to confirm/), 'APPLY');
    await user.click(confirmButton(dialog, 'Apply now'));
    await waitFor(() => expect(screen.getByTestId('workflow-feedback')).toHaveTextContent('flagsmith write rejected'));
    expect(screen.getByTestId('workflow-feedback')).not.toHaveTextContent('verified');
  });

  it('displays uncertain provider state accurately', async () => {
    vi.mocked(rolloutProposalsApi.list).mockResolvedValue([
      proposal({ workflow_state: 'uncertain', provider_status: 'uncertain', provider_detail: 'provider timeout' }),
    ]);
    await review();
    expect(screen.getByTestId('provider-status-alert')).toHaveTextContent('uncertain');
    expect(screen.getByTestId('provider-status-alert')).toHaveTextContent('provider timeout');
  });

  it('requires confirmation before creating a proposal', async () => {
    const user = userEvent.setup();
    renderWithProviders(<ApprovalWorkflowPanel experiments={[{ id: 'exp-1', name: 'Experiment 1' }]} />);
    await waitFor(() => expect(screen.getByTestId('create-proposal')).toBeInTheDocument());
    await user.click(screen.getByTestId('create-proposal'));
    const form = await screen.findByRole('dialog');
    await user.type(within(form).getByLabelText('Proposal creator'), 'proposer-1');
    await user.click(within(form).getByTestId('review-proposal'));
    const dialog = screen.getAllByRole('dialog').at(-1)!;
    const confirm = within(dialog).getByRole('button', { name: 'Create proposal' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/Type PROPOSE to confirm/), 'PROPOSE');
    await user.click(confirm);
    await waitFor(() => expect(rolloutProposalsApi.create).toHaveBeenCalledTimes(1));
  });
});

function confirmButton(dialog: HTMLElement, name: string) {
  return within(dialog).getByRole('button', { name });
}
