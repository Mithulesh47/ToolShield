import { useState, type ElementType, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  Ban,
  CheckCircle2,
  FlaskConical,
  Layers3,
  PlayCircle,
  ShieldAlert,
  Users,
} from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { MetricCard } from '@/components/charts/MetricCard';
import { ChartCard, DonutChart, SimpleBarChart, TrendChart } from '@/components/charts/ChartPrimitives';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { SimpleSelect } from '@/components/ui/select';
import { dashboardApi } from '@/api/dashboard.api';
import { resultsApi } from '@/api/results.api';
import { rolloutsApi } from '@/api/rollouts.api';
import { queryKeys } from '@/api/queryKeys';
import { defaultExperimentId, useExperiments } from '@/hooks/useExperiments';
import { ExperimentDashboardPanel } from '@/features/experiments/ExperimentDashboardPanel';
import { formatCount, formatDateTime, formatPercent, humanize, shortId } from '@/utils/format';
import type { SessionFilters } from '@/types/filters';

const recentCompletedFilters: SessionFilters = { status: 'completed', limit: 5, offset: 0 };

export function DashboardPage() {
  const experimentsQuery = useExperiments();
  const overviewQuery = useQuery({
    queryKey: queryKeys.dashboardOverview,
    queryFn: dashboardApi.overview,
  });
  const analyticsQuery = useQuery({
    queryKey: queryKeys.analytics(undefined),
    queryFn: () => dashboardApi.analytics(),
  });
  const providerQuery = useQuery({
    queryKey: queryKeys.providerState,
    queryFn: dashboardApi.flagsmithState,
    retry: false,
  });
  const rolloutsQuery = useQuery({
    queryKey: queryKeys.rollouts(),
    queryFn: () => rolloutsApi.list(),
  });
  const recentSessionsQuery = useQuery({
    queryKey: queryKeys.sessions(recentCompletedFilters),
    queryFn: () => dashboardApi.sessions(recentCompletedFilters),
  });

  const [selectedExperiment, setSelectedExperiment] = useState<string>('');
  const ids = (experimentsQuery.data ?? []).map((item) => item.experiment_id);
  const activeExperiment = selectedExperiment || defaultExperimentId(ids);
  const resultsQuery = useQuery({
    queryKey: queryKeys.results(activeExperiment || undefined),
    queryFn: () => resultsApi.get(activeExperiment),
    enabled: Boolean(activeExperiment),
  });
  const outcomesQuery = useQuery({
    queryKey: queryKeys.outcomes(activeExperiment || undefined),
    queryFn: () => resultsApi.outcomes(activeExperiment),
    enabled: Boolean(activeExperiment),
  });

  const overview = overviewQuery.data;
  const results = resultsQuery.data;
  const strategies = results?.strategies ?? [];
  const taskBreakdown = (results?.task_type_breakdown ?? []).filter((item) => item.task_type);

  const activityData = (overview?.latest_runs ?? []).map((run) => ({
    name: `${humanize(run.run_type)} · ${shortId(run.experiment_id, 14)}`,
    total_sessions: run.total_sessions,
    completed_sessions: run.completed_sessions,
  }));

  const denialData = strategies.map((item) => ({
    name: humanize(item.strategy),
    value: item.total_denials,
  }));

  const taskData = taskBreakdown.map((item) => ({
    task_type: humanize(item.task_type),
    completion: item.task_completion_rate ?? 0,
    denial: item.denial_rate ?? 0,
  }));

  const denialTrends = (analyticsQuery.data?.completion_trends ?? []).map((item) => ({
    experiment: shortId(String(item.experiment_id ?? ''), 16),
    denials: Number(item.denial_count ?? 0),
  }));

  const rollouts = [...(rolloutsQuery.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 4);

  return (
    <div>
      <PageHeader
        title="Overview"
        description="Live view of persisted experiment and enforcement data. All figures come from the ToolShield API."
        actions={
          experimentsQuery.isSuccess && ids.length > 0 ? (
            <div className="flex items-center gap-2">
              <span className="text-xs text-muted-foreground">Chart scope</span>
              <SimpleSelect
                value={activeExperiment}
                onChange={setSelectedExperiment}
                options={ids.map((id) => ({ value: id, label: id }))}
                className="w-64"
                aria-label="Select experiment"
              />
            </div>
          ) : undefined
        }
      />

      {overviewQuery.isLoading ? (
        <LoadingState label="Loading dashboard metrics…" />
      ) : overviewQuery.isError ? (
        <ErrorState error={overviewQuery.error} onRetry={() => void overviewQuery.refetch()} />
      ) : overview ? (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7" data-testid="dashboard-metrics">
            <MetricCard label="Total experiments" value={formatCount(overview.total_experiments)} icon={FlaskConical} />
            <MetricCard label="Running" value={formatCount(overview.running_experiments)} icon={PlayCircle} tone={overview.running_experiments ? 'warning' : 'default'} />
            <MetricCard label="Completed" value={formatCount(overview.completed_experiments)} icon={CheckCircle2} tone="success" />
            <MetricCard label="Total sessions" value={formatCount(overview.total_sessions)} icon={Users} />
            <MetricCard label="Task completion" value={formatPercent(overview.task_completion_rate)} icon={Activity} tone="primary" />
            <MetricCard label="Denied actions" value={formatCount(overview.total_denials)} icon={Ban} tone="danger" />
            <MetricCard label="Interventions" value={formatCount(overview.intervention_count)} icon={ShieldAlert} tone="warning" />
          </div>

          <Card className="mt-4" data-testid="flagsmith-provider-results">
            <CardHeader className="flex-row items-center gap-2 pb-3">
              <FlaskConical className="h-4 w-4 text-muted-foreground" />
              <CardTitle>Flagsmith experiment results</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-sm">
              {providerQuery.isLoading ? (
                <LoadingState label="Loading Flagsmith results…" />
              ) : providerQuery.isError ? (
                <ErrorState error={providerQuery.error} label="Flagsmith results request failed" />
              ) : providerQuery.data ? (
                <>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant={providerQuery.data.results.status === 'available' ? 'success' : 'outline'}>
                      {humanize(providerQuery.data.results.status)}
                    </Badge>
                    <span className="text-xs text-muted-foreground">
                      Source: {providerQuery.data.source} · retrieved {formatDateTime(providerQuery.data.retrieved_at)}
                    </span>
                    {providerQuery.data.validation_mode === 'mocked' && (
                      <Badge variant="warning">mocked test data — not external validation</Badge>
                    )}
                  </div>
                  {providerQuery.data.results.win_probability ? (
                    <p>
                      P(candidate beats baseline) ={' '}
                      <span className="font-semibold">
                        {formatPercent(providerQuery.data.results.win_probability.chance_to_win)}
                      </span>{' '}
                      <span className="text-xs text-muted-foreground">
                        (Flagsmith-reported: {providerQuery.data.results.win_probability.candidate_variant} vs{' '}
                        {providerQuery.data.results.win_probability.baseline_variant})
                      </span>
                    </p>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      No Flagsmith win probability available ({humanize(providerQuery.data.results.status)}
                      {providerQuery.data.results.reason ? `: ${humanize(providerQuery.data.results.reason)}` : ''}).
                      Local persisted results are shown separately and are never presented as provider results.
                    </p>
                  )}
                  <p className="text-[11px] text-muted-foreground">
                    Event ingestion: {humanize(providerQuery.data.ingestion?.status ?? 'unavailable')}.
                    Manual dashboard inspection of Exposures/Results remains required.
                  </p>
                </>
              ) : (
                <EmptyState title="Flagsmith results unavailable" />
              )}
            </CardContent>
          </Card>

          <ExperimentDashboardPanel
            experimentId={activeExperiment}
            results={results ?? null}
            outcomes={outcomesQuery.data ?? null}
            loading={resultsQuery.isLoading || outcomesQuery.isLoading}
            error={resultsQuery.error ?? outcomesQuery.error}
            onRetry={() => {
              void resultsQuery.refetch();
              void outcomesQuery.refetch();
            }}
          />

          <div className="mt-5 grid gap-4 xl:grid-cols-2">
            <ChartCard
              title="Experiment activity"
              description="Sessions completed per persisted batch run"
              empty={activityData.length === 0}
            >
              <TrendChart data={activityData} xKey="name" series={[
                { key: 'total_sessions', name: 'Total sessions', color: '#94a3b8' },
                { key: 'completed_sessions', name: 'Completed sessions', color: '#3b6fd4' },
              ]} />
            </ChartCard>

            {resultsQuery.isLoading ? (
              <Card><CardContent><LoadingState label="Loading experiment results…" /></CardContent></Card>
            ) : resultsQuery.isError ? (
              <Card><CardContent><ErrorState error={resultsQuery.error} onRetry={() => void resultsQuery.refetch()} /></CardContent></Card>
            ) : (
              <ChartCard
                title="Task completion by strategy"
                description={`Persisted results · ${activeExperiment || 'no experiment'}`}
                empty={strategies.length === 0}
              >
                <TrendChart
                  data={strategies.map((item) => ({ name: humanize(item.strategy), rate: item.task_completion_rate ?? 0 }))}
                  xKey="name"
                  series={[{ key: 'rate', name: 'Completion rate', color: '#3b6fd4' }]}
                />
              </ChartCard>
            )}
          </div>

          <div className="mt-4 grid gap-4 xl:grid-cols-2">
            <ChartCard title="Denial distribution" description="Denied actions by enforcement strategy" empty={denialData.length === 0}>
              <DonutChart data={denialData} />
            </ChartCard>
            <ChartCard
              title="Task-type breakdown"
              description="Completion and denial rates by task type"
              empty={taskData.length === 0}
            >
              <SimpleBarChart
                data={taskData}
                xKey="task_type"
                percent
                series={[
                  { key: 'completion', name: 'Completion rate', color: '#0f9d76' },
                  { key: 'denial', name: 'Denial rate', color: '#dc5b5b' },
                ]}
              />
            </ChartCard>
          </div>

          <div className="mt-5 grid gap-4 lg:grid-cols-2 xl:grid-cols-4">
            <ActivityCard title="Recent experiment runs" icon={FlaskConical}>
              {overview.latest_runs.length === 0 ? (
                <EmptyState title="No runs persisted" />
              ) : (
                <ul className="divide-y divide-border">
                  {overview.latest_runs.slice(0, 5).map((run) => (
                    <li key={run.run_id} className="flex items-center justify-between gap-2 py-2.5">
                      <div className="min-w-0">
                        <p className="truncate font-mono text-xs">{shortId(run.experiment_id, 20)}</p>
                        <p className="text-[11px] text-muted-foreground">{humanize(run.run_type)} · {humanize(run.execution_mode)}</p>
                      </div>
                      <div className="text-right">
                        <p className="tabular text-xs font-medium">{formatPercent(run.task_completion_rate)}</p>
                        <p className="text-[11px] text-muted-foreground">{run.completed_sessions}/{run.total_sessions}</p>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </ActivityCard>

            <ActivityCard title="Latest completed sessions" icon={CheckCircle2}>
              {recentSessionsQuery.isLoading ? (
                <LoadingState label="Loading sessions…" />
              ) : recentSessionsQuery.isError ? (
                <ErrorState error={recentSessionsQuery.error} />
              ) : !recentSessionsQuery.data?.length ? (
                <EmptyState title="No completed sessions" />
              ) : (
                <ul className="divide-y divide-border">
                  {recentSessionsQuery.data.map((session) => (
                    <li key={session.id} className="flex items-center justify-between gap-2 py-2.5">
                      <div className="min-w-0">
                        <Link to={`/sessions/${session.id}`} className="truncate font-mono text-xs hover:underline">
                          {shortId(session.id, 16)}
                        </Link>
                        <p className="text-[11px] text-muted-foreground">{humanize(session.task_type ?? 'unknown task')} · {humanize(session.variant)}</p>
                      </div>
                      <span className="text-[11px] text-muted-foreground">{formatDateTime(session.completed_at)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </ActivityCard>

            <ActivityCard title="Recent denial activity" icon={Ban}>
              {analyticsQuery.isLoading ? (
                <LoadingState label="Loading denials…" />
              ) : analyticsQuery.isError ? (
                <ErrorState error={analyticsQuery.error} />
              ) : denialTrends.length === 0 ? (
                <EmptyState title="No denial records" />
              ) : (
                <ul className="divide-y divide-border">
                  {denialTrends.map((item, index) => (
                    <li key={`${item.experiment}-${index}`} className="flex items-center justify-between gap-2 py-2.5">
                      <span className="truncate font-mono text-xs" title={item.experiment}>{item.experiment}</span>
                      <Badge variant="danger">{formatCount(item.denials)} denied</Badge>
                    </li>
                  ))}
                </ul>
              )}
            </ActivityCard>

            <ActivityCard title="Recent rollout activity" icon={Layers3}>
              {rolloutsQuery.isLoading ? (
                <LoadingState label="Loading rollouts…" />
              ) : rolloutsQuery.isError ? (
                <ErrorState error={rolloutsQuery.error} />
              ) : rollouts.length === 0 ? (
                <EmptyState title="No rollouts recorded" description="Rollouts are created manually from the Rollouts page." />
              ) : (
                <ul className="divide-y divide-border">
                  {rollouts.map((rollout) => (
                    <li key={rollout.id} className="flex items-center justify-between gap-2 py-2.5">
                      <div className="min-w-0">
                        <p className="truncate font-mono text-xs">{shortId(rollout.id, 16)}</p>
                        <p className="text-[11px] text-muted-foreground">{humanize(rollout.current_strategy)} → {humanize(rollout.proposed_strategy)}</p>
                      </div>
                      <span className="text-[11px] text-muted-foreground">{formatDateTime(rollout.created_at)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </ActivityCard>
          </div>

          <div className="mt-4 flex justify-end">
            <Button variant="ghost" size="sm" asChild>
              <Link to="/experiments">View all experiments →</Link>
            </Button>
          </div>
        </>
      ) : null}
    </div>
  );
}

function ActivityCard({
  title,
  icon: Icon,
  children,
}: {
  title: string;
  icon: ElementType;
  children: ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="flex-row items-center gap-2 pb-3">
        <Icon className="h-4 w-4 text-muted-foreground" />
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent className="min-h-[150px]">{children}</CardContent>
    </Card>
  );
}
