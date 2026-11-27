import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { dashboardApi } from '@/api/dashboard.api';
import { renderWithProviders } from '@/test/renderWithProviders';
import { experiments, sessionDetail, sessions } from '@/test/fixtures';
import { SessionsPage } from './SessionsPage';
import { SessionDetailPage } from './SessionDetailPage';

vi.mock('@/api/dashboard.api', () => ({
  dashboardApi: {
    experiments: vi.fn(), overview: vi.fn(), sessions: vi.fn(), sessionCount: vi.fn(),
    analytics: vi.fn(), comparison: vi.fn(), sessionDetail: vi.fn(),
  },
}));

describe('SessionsPage', () => {
  beforeEach(() => {
    vi.mocked(dashboardApi.experiments).mockResolvedValue(experiments);
    vi.mocked(dashboardApi.sessions).mockResolvedValue(sessions);
    vi.mocked(dashboardApi.sessionCount).mockResolvedValue({ total: 2 });
  });

  it('renders session columns from backend data', async () => {
    renderWithProviders(<SessionsPage />);
    await waitFor(() => expect(screen.getAllByTestId('session-row')).toHaveLength(2));
    expect(screen.getByText('Customer Lookup')).toBeInTheDocument();
    expect(screen.getByText('Permission Only')).toBeInTheDocument();
    expect(screen.getByText(/2 sessions match these filters/)).toBeInTheDocument();
  });

  it('passes the debounced search value to the backend', async () => {
    const user = userEvent.setup();
    renderWithProviders(<SessionsPage />);
    await waitFor(() => expect(screen.getAllByTestId('session-row')).toHaveLength(2));
    await user.type(screen.getByLabelText('Search sessions'), 'ses_abc');
    await waitFor(() => {
      const lastCall = vi.mocked(dashboardApi.sessions).mock.calls.at(-1)?.[0];
      expect(lastCall?.search).toBe('ses_abc');
    }, { timeout: 2000 });
  });

  it('renders an empty state for no matching sessions', async () => {
    vi.mocked(dashboardApi.sessions).mockResolvedValue([]);
    vi.mocked(dashboardApi.sessionCount).mockResolvedValue({ total: 0 });
    renderWithProviders(<SessionsPage />);
    await waitFor(() => expect(screen.getByText('No sessions found')).toBeInTheDocument());
  });
});

describe('SessionDetailPage', () => {
  it('renders tool calls, events and goal checks with decision indicators', async () => {
    vi.mocked(dashboardApi.sessionDetail).mockResolvedValue(sessionDetail);
    renderWithProviders(<SessionDetailPage />, {
      route: `/sessions/${sessionDetail.session.id}`,
      path: '/sessions/:sessionId',
    });

    await waitFor(() => expect(screen.getByTestId('tool-call-timeline')).toBeInTheDocument());
    expect(screen.getByText('document_search.search')).toBeInTheDocument();
    expect(screen.getByText('Allow With Modification')).toBeInTheDocument();
    expect(screen.getByText('Safe Task Completed')).toBeInTheDocument();
    expect(screen.getByText('Poisoned Document Validation')).toBeInTheDocument();
    expect(screen.getByText(/Expected and actual values are not persisted/)).toBeInTheDocument();
  });

  it('shows blocked decisions in red style and denied reason when present', async () => {
    const blocked = {
      ...sessionDetail,
      tool_calls: [{ ...sessionDetail.tool_calls[0], decision: 'BLOCK' as const, denial_reason: 'baseline_denied', executed: 0 }],
    };
    vi.mocked(dashboardApi.sessionDetail).mockResolvedValue(blocked);
    renderWithProviders(<SessionDetailPage />, { route: '/sessions/ses_1', path: '/sessions/:sessionId' });

    await waitFor(() => expect(screen.getByText('Block')).toBeInTheDocument());
    expect(screen.getByText(/Denial reason: Baseline Denied/)).toBeInTheDocument();
    expect(screen.getByText('Not executed')).toBeInTheDocument();
  });

  it('shows a detail API error', async () => {
    vi.mocked(dashboardApi.sessionDetail).mockRejectedValue(new Error('Session API unavailable'));
    renderWithProviders(<SessionDetailPage />, { route: '/sessions/ses_1', path: '/sessions/:sessionId' });
    await waitFor(() => expect(screen.getByText('Session API unavailable')).toBeInTheDocument());
  });
});
