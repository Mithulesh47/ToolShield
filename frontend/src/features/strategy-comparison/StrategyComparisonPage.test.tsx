import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { dashboardApi } from '@/api/dashboard.api';
import { resultsApi } from '@/api/results.api';
import { shadowEvaluationsApi } from '@/api/shadowEvaluations.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import { shadowEvaluation, shadowEvaluationDetail } from '@/test/fixtures';
import type { ShadowEvaluation } from '@/types/api';
import { StrategyComparisonPage } from './StrategyComparisonPage';

vi.mock('@/api/dashboard.api', () => ({
  dashboardApi: {
    experiments: vi.fn(), overview: vi.fn(), sessions: vi.fn(),
    sessionCount: vi.fn(), analytics: vi.fn(), comparison: vi.fn(),
    flagsmithState: vi.fn(), shadowEvaluation: vi.fn(),
  },
}));
vi.mock('@/api/results.api', () => ({
  resultsApi: { get: vi.fn(), listExperiments: vi.fn(), winProbability: vi.fn(), exportUrl: vi.fn(() => '/export') },
}));
vi.mock('@/api/shadowEvaluations.api', () => ({
  shadowEvaluationsApi: { list: vi.fn(), get: vi.fn(), create: vi.fn() },
}));

const LABEL = 'Shadow evaluation, not experiment data';

function partialEvaluation(): ShadowEvaluation {
  return {
    ...shadowEvaluationDetail,
    id: 'sha_partial_0001',
    status: 'partial',
    decisions: shadowEvaluationDetail.decisions.map((decision, index) =>
      index === 2
        ? {
            ...decision,
            status: 'error' as const,
            decision: null,
            reason: 'shadow_policy_evaluation_error',
            denied_data_classes: [],
            detail: { error_type: 'RuntimeError' },
          }
        : decision,
    ),
  };
}

describe('StrategyComparisonPage — shadow evaluation (P3-16)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(dashboardApi.shadowEvaluation).mockResolvedValue(shadowEvaluation);
    vi.mocked(shadowEvaluationsApi.list).mockResolvedValue([]);
    vi.mocked(shadowEvaluationsApi.get).mockResolvedValue(shadowEvaluationDetail);
    vi.mocked(shadowEvaluationsApi.create).mockResolvedValue(shadowEvaluationDetail);
  });

  it('shows the exact shadow-evaluation label and only reads shadow endpoints', async () => {
    renderWithProviders(<StrategyComparisonPage />);

    await waitFor(() => expect(screen.getByTestId('shadow-context')).toBeInTheDocument());
    expect(screen.getAllByText(LABEL).length).toBeGreaterThan(0);
    expect(screen.getByText(/not Flagsmith experiment results/)).toBeInTheDocument();
    expect(screen.getByText('shadow_evaluation_store')).toBeInTheDocument();
    expect(dashboardApi.shadowEvaluation).toHaveBeenCalledTimes(1);
    expect(shadowEvaluationsApi.list).toHaveBeenCalledTimes(1);
    expect(dashboardApi.comparison).not.toHaveBeenCalled();
    expect(dashboardApi.flagsmithState).not.toHaveBeenCalled();
    expect(resultsApi.get).not.toHaveBeenCalled();
  });

  it('compares all three policies using shadow rows only', async () => {
    renderWithProviders(<StrategyComparisonPage />);

    await waitFor(() => expect(screen.getByTestId('shadow-policy-table')).toBeInTheDocument());
    const table = screen.getByTestId('shadow-policy-table');
    expect(within(table).getByText('Permission Only')).toBeInTheDocument();
    expect(within(table).getByText('Task Contract')).toBeInTheDocument();
    expect(within(table).getByText('Adaptive Guard')).toBeInTheDocument();
    expect(within(table).getAllByText('30')).toHaveLength(3);
    expect(within(table).getAllByText('60.0%').length).toBeGreaterThan(0);
    expect(within(table).getAllByText('80.0%').length).toBeGreaterThan(0);
    expect(within(table).getAllByText('40.0%').length).toBeGreaterThan(0);
    expect(screen.getByText('90')).toBeInTheDocument();
  });

  it('creates a shadow evaluation from the UI and shows all three decisions', async () => {
    const user = userEvent.setup();
    renderWithProviders(<StrategyComparisonPage />);

    await waitFor(() => expect(screen.getByTestId('shadow-evaluate-button')).toBeEnabled());
    await user.click(screen.getByTestId('shadow-evaluate-button'));

    await waitFor(() => expect(shadowEvaluationsApi.create).toHaveBeenCalledTimes(1));
    expect(shadowEvaluationsApi.create).toHaveBeenCalledWith(
      expect.objectContaining({
        session_id: 'shadow-ui-1',
        tool_name: 'feedback_search',
        operation: 'search',
        requested_data_classes: ['feedback_text', 'customer_email'],
      }),
    );
    const submittedPayload = vi.mocked(shadowEvaluationsApi.create).mock.calls[0][0];
    expect(submittedPayload.security_context).toEqual(
      expect.objectContaining({ principal_id: 'agent-support-synthetic', is_synthetic: true }),
    );
    expect(submittedPayload.task_contract).toEqual(
      expect.objectContaining({ task_id: 'task-ui-shadow' }),
    );

    await waitFor(() => expect(screen.getByTestId('shadow-policy-decisions')).toBeInTheDocument());
    const decisions = within(screen.getByTestId('shadow-policy-decisions'));
    expect(decisions.getByTestId('shadow-decision-permission_only')).toHaveTextContent('Allow');
    expect(decisions.getByTestId('shadow-decision-task_contract')).toHaveTextContent('Allow With Modification');
    expect(decisions.getByTestId('shadow-decision-adaptive_guard')).toHaveTextContent('Risk score: 7');
    expect(decisions.getByTestId('shadow-decision-task_contract')).toHaveTextContent('Customer Email');
    expect(screen.getAllByText('No tool executed').length).toBeGreaterThanOrEqual(3);
    expect(shadowEvaluationsApi.get).toHaveBeenCalledWith(shadowEvaluationDetail.id);
  });

  it('retrieves a previous evaluation by id from the history list', async () => {
    const user = userEvent.setup();
    vi.mocked(shadowEvaluationsApi.list).mockResolvedValue([shadowEvaluationDetail]);
    renderWithProviders(<StrategyComparisonPage />);

    await waitFor(() => expect(screen.getByTestId('shadow-evaluation-history')).toBeInTheDocument());
    await user.click(screen.getByTestId(`shadow-history-view-${shadowEvaluationDetail.id}`));

    await waitFor(() => expect(shadowEvaluationsApi.get).toHaveBeenCalledWith(shadowEvaluationDetail.id));
    await waitFor(() => expect(screen.getByTestId('shadow-policy-decisions')).toBeInTheDocument());
    expect(screen.getByTestId('shadow-evaluation-meta')).toHaveTextContent('source: shadow');
    expect(screen.getByTestId('shadow-evaluation-meta')).toHaveTextContent('no tool executed');
  });

  it('shows partial evaluations without inventing a missing decision', async () => {
    const user = userEvent.setup();
    const partial = partialEvaluation();
    vi.mocked(shadowEvaluationsApi.list).mockResolvedValue([partial]);
    vi.mocked(shadowEvaluationsApi.get).mockResolvedValue(partial);
    renderWithProviders(<StrategyComparisonPage />);

    await waitFor(() => expect(screen.getByTestId('shadow-evaluation-history')).toBeInTheDocument());
    await user.click(screen.getByTestId(`shadow-history-view-${partial.id}`));

    await waitFor(() => expect(screen.getByText('Shadow evaluation is partial')).toBeInTheDocument());
    const failed = within(screen.getByTestId('shadow-policy-decisions')).getByTestId(
      'shadow-no-decision-adaptive_guard',
    );
    expect(failed).toHaveTextContent('No decision (evaluation error)');
    expect(
      within(screen.getByTestId('shadow-policy-decisions')).getByTestId(
        'shadow-decision-adaptive_guard',
      ),
    ).toHaveTextContent('shadow_policy_evaluation_error');
    expect(screen.getByTestId('shadow-decision-permission_only')).toHaveTextContent('Allow');
  });

  it('shows creation and history error states', async () => {
    const user = userEvent.setup();
    vi.mocked(shadowEvaluationsApi.create).mockRejectedValue(new Error('shadow backend down'));
    vi.mocked(shadowEvaluationsApi.list).mockRejectedValue(new Error('history unavailable'));
    renderWithProviders(<StrategyComparisonPage />);

    await waitFor(() => expect(screen.getByTestId('shadow-evaluate-button')).toBeEnabled());
    await user.click(screen.getByTestId('shadow-evaluate-button'));

    await waitFor(() => expect(screen.getByText('Shadow evaluation failed')).toBeInTheDocument());
    expect(screen.getByText('shadow backend down')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('Shadow evaluation history unavailable')).toBeInTheDocument());
    expect(screen.getByText('history unavailable')).toBeInTheDocument();
  });

  it('shows an accurate empty state when the shadow store is empty', async () => {
    vi.mocked(dashboardApi.shadowEvaluation).mockResolvedValue({
      ...shadowEvaluation,
      status: 'unavailable',
      reason: 'no_shadow_evaluation_data',
      strategies: [],
      total_sessions: 0,
    });
    renderWithProviders(<StrategyComparisonPage />);

    await waitFor(() => expect(screen.getByText('No shadow evaluation data')).toBeInTheDocument());
    expect(screen.getByText(/No experiment results are substituted/)).toBeInTheDocument();
    expect(screen.queryByTestId('shadow-policy-table')).not.toBeInTheDocument();
  });

  it('does not fabricate values for policies without shadow data', async () => {
    vi.mocked(dashboardApi.shadowEvaluation).mockResolvedValue({
      ...shadowEvaluation,
      total_sessions: 30,
      strategies: [shadowEvaluation.strategies[0]],
    });
    renderWithProviders(<StrategyComparisonPage />);

    await waitFor(() => expect(screen.getByTestId('shadow-policy-table')).toBeInTheDocument());
    const table = screen.getByTestId('shadow-policy-table');
    expect(within(table).getAllByText('no shadow data')).toHaveLength(2);
    const dashes = within(table).queryAllByText('—');
    expect(dashes.length).toBeGreaterThanOrEqual(2);
  });

  it('shows an unavailable state when the endpoint fails', async () => {
    vi.mocked(dashboardApi.shadowEvaluation).mockRejectedValue(new Error('Shadow backend error'));
    renderWithProviders(<StrategyComparisonPage />);

    await waitFor(() => expect(screen.getByText('Shadow evaluation unavailable')).toBeInTheDocument());
    expect(screen.getByText('Shadow backend error')).toBeInTheDocument();
  });
});
