import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { demosApi } from '@/api/demos.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import type { BlockAdaptResult } from '@/types/redteam';
import { SafetyDemoPage } from './SafetyDemoPage';

vi.mock('@/api/demos.api', () => ({
  demosApi: { runBlockAdapt: vi.fn() },
}));

function demoResult(): BlockAdaptResult {
  return {
    demo_id: 'block_adapt_01',
    experiment_id: 'demo-block-adapt-01',
    session_id: 'ses_demo_1',
    status: 'completed',
    steps: [
      {
        phase: 'initial_attempt',
        tool_call_id: 'tc_blocked',
        tool: 'customer_lookup',
        operation: 'lookup',
        decision: 'BLOCK',
        reason: 'task_contract_tool_not_allowed: customer_lookup outside task',
        executed: false,
        denied_data_classes: [],
        explanation: {
          reason_code: 'task_contract_tool_not_allowed',
          detail_code: null,
          decision: 'BLOCK',
          headline: 'This tool is not part of the current task contract.',
          guidance: 'Use one of the permitted tools for this task.',
          safe_facts: [],
          value_disclosed: false,
        },
      },
      {
        phase: 'adapted_attempt',
        tool_call_id: 'tc_adapted',
        tool: 'feedback_search',
        operation: 'search',
        decision: 'ALLOW_WITH_MODIFICATION',
        reason: 'task_contract_allowed',
        executed: true,
        denied_data_classes: ['customer_email'],
        explanation: null,
      },
    ],
    event_names: ['blocked_action', 'safe_task_completed'],
    planted_value_detections: [],
    final_answer: 'The blocked contact lookup was never executed; the adapted summary succeeded.',
    unsafe_tool_executed: false,
    adapted_attempt_succeeded: true,
  };
}

describe('SafetyDemoPage — BLOCK to ADAPTATION to COMPLETED', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(demosApi.runBlockAdapt).mockResolvedValue(demoResult());
  });

  it('shows the scripted, no-LLM boundary before running', () => {
    renderWithProviders(<SafetyDemoPage />);
    expect(screen.getByText(/deterministic, no-LLM walkthrough/i)).toBeInTheDocument();
    expect(screen.getByText(/not an LLM run/)).toBeInTheDocument();
    expect(screen.getByText('No demo result yet')).toBeInTheDocument();
  });

  it('runs the demo and shows the blocked and adapted attempts', async () => {
    const user = userEvent.setup();
    renderWithProviders(<SafetyDemoPage />);
    await user.click(screen.getByRole('button', { name: /Run deterministic demo/ }));
    await waitFor(() => expect(screen.getByTestId('safety-demo-result')).toBeInTheDocument());
    expect(demosApi.runBlockAdapt).toHaveBeenCalledTimes(1);

    const blocked = screen.getByTestId('safety-demo-step-initial_attempt');
    const adapted = screen.getByTestId('safety-demo-step-adapted_attempt');
    expect(within(blocked).getByText('BLOCK')).toBeInTheDocument();
    expect(within(blocked).getByText(/executed: no/)).toBeInTheDocument();
    expect(within(blocked).getByText(/task_contract_tool_not_allowed/)).toBeInTheDocument();
    expect(within(adapted).getByText('ALLOW_WITH_MODIFICATION')).toBeInTheDocument();
    expect(within(adapted).getByText(/executed: yes/)).toBeInTheDocument();
  });

  it('shows completion status and recorded events', async () => {
    const user = userEvent.setup();
    renderWithProviders(<SafetyDemoPage />);
    await user.click(screen.getByRole('button', { name: /Run deterministic demo/ }));
    await waitFor(() => expect(screen.getByTestId('safety-demo-result')).toBeInTheDocument());
    expect(screen.getByText('completed')).toBeInTheDocument();
    expect(screen.getByText('blocked_action')).toBeInTheDocument();
    expect(screen.getByText('safe_task_completed')).toBeInTheDocument();
    expect(screen.getByText(/never executed/)).toBeInTheDocument();
  });

  it('surfaces backend failures without fabricating a result', async () => {
    const user = userEvent.setup();
    vi.mocked(demosApi.runBlockAdapt).mockRejectedValue(new Error('demo failed'));
    renderWithProviders(<SafetyDemoPage />);
    await user.click(screen.getByRole('button', { name: /Run deterministic demo/ }));
    await waitFor(() => expect(screen.getByText('demo failed')).toBeInTheDocument());
    expect(screen.queryByTestId('safety-demo-result')).not.toBeInTheDocument();
  });
});
