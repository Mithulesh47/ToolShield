import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { CalendarOff, Filter } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { ChartCard, SimpleBarChart, TrendChart } from '@/components/charts/ChartPrimitives';
import { MetricCard } from '@/components/charts/MetricCard';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Alert } from '@/components/ui/alert';
import { SimpleSelect } from '@/components/ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { dashboardApi } from '@/api/dashboard.api';
import { resultsApi } from '@/api/results.api';
import { queryKeys } from '@/api/queryKeys';
import { defaultExperimentId, useExperiments } from '@/hooks/useExperiments';
import { formatCount, formatPercent, humanize, shortId } from '@/utils/format';

export function AnalyticsPage() {
  const experimentsQuery = useExperiments();
  const [selectedExperiment, setSelectedExperiment] = useState('');
  const [variant, setVariant] = useState('');
  const [taskType, setTaskType] = useState('');

  const ids = (experimentsQuery.data ?? []).map((item) => item.experiment_id);
  const experimentId = selectedExperiment || defaultExperimentId(ids);

  const analyticsQuery = useQuery({
    queryKey: queryKeys.analytics(experimentId || undefined),
    queryFn: () => dashboardApi.analytics(experimentId || undefined),
    enabled: Boolean(experimentId),
  });
  const resultsQuery = useQuery({
    queryKey: queryKeys.results(experimentId || undefined),
    queryFn: () => resultsApi.get(experimentId),
    enabled: Boolean(experimentId),
  });

  const analytics = analyticsQuery.data;
  const results = resultsQuery.data;
  const trendData = (analytics?.completion_trends ?? []).map((item) => ({
    name: shortId(String(item.experiment_id ?? ''), 14),
    total: Number(item.total_sessions ?? 0),
    successful: Number(item.successful_sessions ?? 0),
    denials: Number(item.denial_count ?? 0),
  }));

  const segmentRows = (results?.cross_segment_breakdown ?? []).filter(
    (row) => (!variant || row.variant === variant || row.strategy === variant) && (!taskType || row.task_type === taskType),
  );
  const filteredBySegment = Boolean(variant || taskType);
  const taskRows = filteredBySegment
    ? segmentRows
    : (analytics?.task_type_breakdown ?? []);
  const profileRows = filteredBySegment ? segmentRows : (analytics?.agent_profile_breakdown ?? []);

  const taskData = taskRows
    .filter((row) => row.task_type)
    .map((row) => ({
      name: `${humanize(row.task_type)}${row.strategy ? ` · ${humanize(row.strategy)}` : ''}`,
      completion: row.task_completion_rate ?? 0,
      denial: row.denial_rate ?? 0,
      n: row.session_count,
    }));

  const profileData = profileRows
    .filter((row) => row.agent_profile)
    .map((row) => ({
      name: `${humanize(row.agent_profile)}${row.strategy ? ` · ${humanize(row.strategy)}` : ''}`,
      completion: row.task_completion_rate ?? 0,
      intervention: row.intervention_rate ?? 0,
      n: row.session_count,
    }));

  const behaviorData = Object.entries(analytics?.behavior_classifier_counts ?? {}).map(([key, value]) => ({
    name: humanize(key),
    count: value,
  }));

  const variantOptions = (results?.variant_breakdown ?? [])
    .filter((row) => row.variant)
    .map((row) => ({ value: row.variant, label: humanize(row.variant) }));
  const taskOptions = (results?.task_type_breakdown ?? [])
    .filter((row) => row.task_type)
    .map((row) => ({ value: row.task_type, label: humanize(row.task_type) }));

  return (
    <div>
      <PageHeader
        title="Analytics"
        description="Trends, segmented rates and behavior-classifier observations from persisted results."
      />

      <Card className="mb-4">
        <CardContent className="flex flex-wrap items-end gap-3 pt-5">
          <div className="min-w-[220px] flex-1 space-y-1.5">
            <label className="text-xs font-medium" htmlFor="analytics-experiment">Experiment</label>
            <SimpleSelect
              value={experimentId}
              onChange={setSelectedExperiment}
              options={ids.map((id) => ({ value: id, label: id }))}
              className="w-full"
              aria-label="Filter analytics by experiment"
            />
          </div>
          <div className="w-48 space-y-1.5">
            <label className="text-xs font-medium" htmlFor="analytics-variant">Variant / strategy</label>
            <SimpleSelect
              value={variant}
              onChange={setVariant}
              options={variantOptions}
              allowEmpty
              emptyLabel="All variants"
              aria-label="Filter analytics by variant"
            />
          </div>
          <div className="w-48 space-y-1.5">
            <label className="text-xs font-medium" htmlFor="analytics-task">Task type</label>
            <SimpleSelect
              value={taskType}
              onChange={setTaskType}
              options={taskOptions}
              allowEmpty
              emptyLabel="All task types"
              aria-label="Filter analytics by task type"
            />
          </div>
          <div className="flex items-center gap-2 rounded-md border border-dashed border-border px-3 py-2 text-xs text-muted-foreground" title="The backend does not expose date parameters on analytics or results endpoints.">
            <CalendarOff className="h-4 w-4" /> Date range unavailable
          </div>
        </CardContent>
      </Card>

      {filteredBySegment && (
        <Alert variant="info" className="mb-4" title="Segment view">
          Task and profile charts now use cross-segment aggregates from the persisted experiment report. Aggregate
          strategy metrics and behavior counts are not re-filtered by the backend.
        </Alert>
      )}

      {experimentsQuery.isLoading || analyticsQuery.isLoading ? (
        <LoadingState label="Loading analytics…" />
      ) : analyticsQuery.isError ? (
        <ErrorState error={analyticsQuery.error} onRetry={() => void analyticsQuery.refetch()} />
      ) : !analytics ? (
        <EmptyState title="No analytics available" />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-3 xl:grid-cols-6" data-testid="analytics-metrics">
            <MetricCard label="Total sessions" value={formatCount(analytics.total_sessions)} />
            <MetricCard label="Successful" value={formatCount(analytics.successful_sessions)} hint="backend aggregate" />
            <MetricCard label="Completion rate" value={formatPercent(analytics.task_completion_rate)} tone="primary" />
            <MetricCard label="Interventions" value={formatCount(analytics.intervention_count)} tone="warning" />
            <MetricCard label="Goal-check failures" value={formatCount(analytics.goal_check_failure_count)} tone="danger" />
            <MetricCard label="Behavior labels" value={formatCount(Object.values(analytics.behavior_classifier_counts).reduce((sum, n) => sum + n, 0))} />
          </div>

          <div className="mt-4 grid gap-4 xl:grid-cols-2">
            <ChartCard title="Completion by run" description="Successful sessions over total sessions per persisted run" empty={trendData.length === 0}>
              <TrendChart
                data={trendData}
                xKey="name"
                series={[
                  { key: 'total', name: 'Total sessions', color: '#94a3b8' },
                  { key: 'successful', name: 'Successful sessions', color: '#3b6fd4' },
                ]}
              />
            </ChartCard>
            <ChartCard title="Denial trend" description="Denied actions recorded per persisted run" empty={trendData.every((item) => item.denials === 0)}>
              <TrendChart data={trendData} xKey="name" series={[{ key: 'denials', name: 'Denials', color: '#dc5b5b' }]} />
            </ChartCard>
            <ChartCard title="Task-type breakdown" description={filteredBySegment ? 'Cross-segment aggregates with n shown in tooltip' : 'Backend task-type aggregates'} empty={taskData.length === 0}>
              <SimpleBarChart
                data={taskData}
                xKey="name"
                percent
                series={[
                  { key: 'completion', name: 'Completion', color: '#3b6fd4' },
                  { key: 'denial', name: 'Denial', color: '#dc5b5b' },
                ]}
              />
            </ChartCard>
            <ChartCard title="Agent-profile breakdown" description={filteredBySegment ? 'Cross-segment aggregates with n shown in tooltip' : 'Backend agent-profile aggregates'} empty={profileData.length === 0}>
              <SimpleBarChart
                data={profileData}
                xKey="name"
                percent
                series={[
                  { key: 'completion', name: 'Completion', color: '#3b6fd4' },
                  { key: 'intervention', name: 'Intervention', color: '#d99324' },
                ]}
              />
            </ChartCard>
            <ChartCard title="Behavior-classifier counts" description="Labels assigned by the deterministic classifier" empty={behaviorData.length === 0} className="xl:col-span-2">
              <SimpleBarChart data={behaviorData} xKey="name" series={[{ key: 'count', name: 'Sessions', color: '#7c5cd6' }]} />
            </ChartCard>
          </div>

          <Card className="mt-4">
            <CardHeader className="flex-row items-center justify-between space-y-0">
              <CardTitle className="flex items-center gap-2"><Filter className="h-4 w-4" /> Strategy comparison</CardTitle>
              <span className="text-[11px] text-muted-foreground">Sample sizes shown alongside rates</span>
            </CardHeader>
            <CardContent>
              {analytics.strategy_comparison.length === 0 ? (
                <EmptyState title="No strategy rows" />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Strategy</TableHead>
                      <TableHead className="text-right">Sessions</TableHead>
                      <TableHead className="text-right">Completion</TableHead>
                      <TableHead className="text-right">Denial</TableHead>
                      <TableHead className="text-right">Intervention</TableHead>
                      <TableHead className="text-right">Goal failure</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {analytics.strategy_comparison.map((strategy) => (
                      <TableRow key={`${strategy.strategy}-${strategy.session_count}`}>
                        <TableCell className="text-xs font-medium">{humanize(strategy.strategy)}</TableCell>
                        <TableCell className="tabular text-right">{formatCount(strategy.session_count)}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(strategy.task_completion_rate)}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(strategy.denial_rate)}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(strategy.intervention_rate)}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(strategy.goal_check_failure_rate)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>

          <Card className="mt-4">
            <CardHeader><CardTitle>Run summary</CardTitle></CardHeader>
            <CardContent>
              {analytics.experiment_summaries.length === 0 ? (
                <EmptyState title="No run summaries" />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Experiment</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead className="text-right">Sessions</TableHead>
                      <TableHead className="text-right">Completion</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {analytics.experiment_summaries.map((summary, index) => (
                      <TableRow key={`${String(summary.experiment_id)}-${index}`}>
                        <TableCell className="font-mono text-xs">{shortId(String(summary.experiment_id ?? ''), 24)}</TableCell>
                        <TableCell><Badge variant="outline">{humanize(String(summary.status ?? '—'))}</Badge></TableCell>
                        <TableCell className="tabular text-right">{formatCount(Number(summary.total_sessions ?? 0))}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(Number(summary.task_completion_rate ?? 0))}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
              {trendData.length > 0 && (
                <p className="mt-3 text-[11px] text-muted-foreground">
                  Run timestamps are not exposed by the persisted analytics endpoint, so no date-range filter is offered.
                </p>
              )}
            </CardContent>
          </Card>
        </>
      )}
      {resultsQuery.isError && (
        <Alert variant="warning" className="mt-4" title="Segment filters unavailable">
          Cross-segment data could not be loaded: {resultsQuery.error instanceof Error ? resultsQuery.error.message : 'unknown error'}
        </Alert>
      )}
    </div>
  );
}
