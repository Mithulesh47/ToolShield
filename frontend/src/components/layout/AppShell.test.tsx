import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SAFETY_DISCLAIMER_TEXT } from '@/components/common/SafetyDisclaimer';
import { AppShell } from './AppShell';
import { NAV_ITEMS } from './navigation';

vi.mock('@/hooks/useConnectionStatus', () => ({
  useConnectionStatus: () => ({ connected: true, schemaVersion: 2, isLoading: false, error: null, refetch: vi.fn() }),
}));

function Harness({ route = '/dashboard' }: { route?: string }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route element={<AppShell />}>
            {NAV_ITEMS.map((item) => (
              <Route key={item.path} path={item.path} element={<p>{item.label} page</p>} />
            ))}
            {['/experiments/:experimentId', '/sessions/:sessionId'].map((path) => (
              <Route key={path} path={path} element={<p>Detail page</p>} />
            ))}
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('Application shell', () => {
  it('renders navigation, backend status and the active header title', async () => {
    render(<Harness />);
    expect(screen.getByTestId('sidebar')).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: /Overview|Experiments|Strategy Comparison|Sessions|Analytics|Rollouts|Rollback History|Red-Team Arena|Safety Demo|Settings/ })).toHaveLength(NAV_ITEMS.length);
    expect(screen.getByText('Overview page')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/Connected/)).toBeInTheDocument());
    const overviewLink = screen.getByRole('link', { name: 'Overview' });
    expect(overviewLink).toHaveClass('bg-sidebar-active');
  });

  it('navigates between routes through the sidebar', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole('link', { name: 'Experiments' }));
    expect(screen.getByText('Experiments page')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Experiments' })).toBeInTheDocument();

    await user.click(screen.getByRole('link', { name: 'Settings' }));
    expect(screen.getByText('Settings page')).toBeInTheDocument();
  });

  it('shows one identical safety disclaimer on every application route', () => {
    const paths = [
      ...NAV_ITEMS.map((item) => item.path),
      '/experiments/phase2-final-20261124',
      '/sessions/ses_abc123def456',
    ];
    for (const path of paths) {
      const { unmount } = render(<Harness route={path} />);
      const disclaimers = screen.getAllByTestId('safety-disclaimer');
      expect(disclaimers).toHaveLength(1);
      expect(disclaimers[0]).toHaveTextContent(SAFETY_DISCLAIMER_TEXT);
      expect(screen.getByRole('note', { name: 'Safety disclaimer' })).toBeInTheDocument();
      unmount();
    }
  });

  it('states all five required safety facts', () => {
    render(<Harness />);
    const disclaimer = screen.getByTestId('safety-disclaimer');
    expect(disclaimer).toHaveTextContent('security-policy evaluation and enforcement assistance');
    expect(disclaimer).toHaveTextContent('not a guarantee of complete security');
    expect(disclaimer).toHaveTextContent('Shadow evaluations are simulations and do not execute tools');
    expect(disclaimer).toHaveTextContent('Experiment results depend on the configurations and data tested');
    expect(disclaimer).toHaveTextContent('Human review remains necessary for consequential rollout and rollback decisions');
    expect(disclaimer).not.toHaveTextContent('guarantees');
  });

  it('is responsive and accessible', () => {
    render(<Harness />);
    const disclaimer = screen.getByTestId('safety-disclaimer');
    expect(disclaimer).toHaveAttribute('aria-label', 'Safety disclaimer');
    expect(screen.getByRole('note', { name: 'Safety disclaimer' })).toBe(disclaimer);
    expect(disclaimer.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    expect(disclaimer).toHaveClass('w-full', 'max-w-[1600px]', 'sm:px-4', 'sm:text-xs');
    expect(within(disclaimer).getByText(SAFETY_DISCLAIMER_TEXT)).toHaveClass('min-w-0', 'flex-1');
  });

  it('exposes a mobile navigation toggle', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const toggle = screen.getByRole('button', { name: 'Open navigation menu' });
    expect(toggle).toBeInTheDocument();
    await user.click(toggle);
    expect(screen.getByRole('button', { name: 'Close navigation menu' })).toBeInTheDocument();
  });
});
