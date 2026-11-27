import { lazy, Suspense, type ReactNode } from 'react';
import { createBrowserRouter, Navigate } from 'react-router-dom';
import { AppShell } from '@/components/layout/AppShell';
import { LoadingState } from '@/components/common/States';

const DashboardPage = lazy(() => import('@/features/dashboard/DashboardPage').then((m) => ({ default: m.DashboardPage })));
const ExperimentsPage = lazy(() => import('@/features/experiments/ExperimentsPage').then((m) => ({ default: m.ExperimentsPage })));
const ExperimentDetailPage = lazy(() => import('@/features/experiments/ExperimentDetailPage').then((m) => ({ default: m.ExperimentDetailPage })));
const StrategyComparisonPage = lazy(() => import('@/features/strategy-comparison/StrategyComparisonPage').then((m) => ({ default: m.StrategyComparisonPage })));
const SessionsPage = lazy(() => import('@/features/sessions/SessionsPage').then((m) => ({ default: m.SessionsPage })));
const SessionDetailPage = lazy(() => import('@/features/sessions/SessionDetailPage').then((m) => ({ default: m.SessionDetailPage })));
const AnalyticsPage = lazy(() => import('@/features/analytics/AnalyticsPage').then((m) => ({ default: m.AnalyticsPage })));
const RolloutsPage = lazy(() => import('@/features/rollouts/RolloutsPage').then((m) => ({ default: m.RolloutsPage })));
const RollbacksPage = lazy(() => import('@/features/rollbacks/RollbacksPage').then((m) => ({ default: m.RollbacksPage })));
const SettingsPage = lazy(() => import('@/features/settings/SettingsPage').then((m) => ({ default: m.SettingsPage })));
const RedTeamArenaPage = lazy(() => import('@/features/redteam/RedTeamArenaPage').then((m) => ({ default: m.RedTeamArenaPage })));
const SafetyDemoPage = lazy(() => import('@/features/demos/SafetyDemoPage').then((m) => ({ default: m.SafetyDemoPage })));

function withSuspense(page: ReactNode) {
  return <Suspense fallback={<LoadingState label="Loading page…" />}>{page}</Suspense>;
}

export const router = createBrowserRouter([
  {
    path: '/',
    element: <AppShell />,
    children: [
      { index: true, element: <Navigate to="/dashboard" replace /> },
      { path: 'dashboard', element: withSuspense(<DashboardPage />) },
      { path: 'experiments', element: withSuspense(<ExperimentsPage />) },
      { path: 'experiments/:experimentId', element: withSuspense(<ExperimentDetailPage />) },
      { path: 'strategy-comparison', element: withSuspense(<StrategyComparisonPage />) },
      { path: 'sessions', element: withSuspense(<SessionsPage />) },
      { path: 'sessions/:sessionId', element: withSuspense(<SessionDetailPage />) },
      { path: 'analytics', element: withSuspense(<AnalyticsPage />) },
      { path: 'rollouts', element: withSuspense(<RolloutsPage />) },
      { path: 'rollbacks', element: withSuspense(<RollbacksPage />) },
      { path: 'red-team', element: withSuspense(<RedTeamArenaPage />) },
      { path: 'safety-demo', element: withSuspense(<SafetyDemoPage />) },
      { path: 'settings', element: withSuspense(<SettingsPage />) },
      { path: '*', element: <Navigate to="/dashboard" replace /> },
    ],
  },
]);
