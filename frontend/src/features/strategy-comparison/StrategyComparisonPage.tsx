import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Info } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { StrategyBadge } from '@/components/common/StatusBadge';
import { METRIC_DEFINITIONS } from '@/components/common/MetricDefinitions';
import { ChartCard, ComparisonChart } from '@/components/charts/ChartPrimitives';
import { MetricCard } from '@/components/charts/MetricCard';
import { Alert } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { dashboardApi } from '@/api/dashboard.api';
import { shadowEvaluationsApi } from '@/api/shadowEvaluations.api';
import { queryKeys } from '@/api/queryKeys';
import { errorMessage } from '@/api/client';
import { formatCount, formatDateTime, formatPercent, humanize } from '@/utils/format';
import type { ShadowEvaluationCreate, ShadowEvaluationRow } from '@/types/api';
import { ShadowEvaluationForm } from './ShadowEvaluationForm';
import { ShadowEvaluationHistory } from './ShadowEvaluationHistory';
import { SHADOW_LABEL, ShadowEvaluationResult } from './ShadowEvaluationResult';

const STRATEGY_LABEL: Record<string, string> = {
  permission_only: 'Permission Only',
  task_contract: 'Task Contract',
  adaptive_guard: 'Adaptive Guard',
};

const ORDER = ['permission_only', 'task_contract', 'adaptive_guard'] as const;

/**
 * P3-16 — this page reads shadow data only: the aggregated shadow report and
 * the dedicated P1-13 shadow-evaluation store. It never calls experiment
 * results/comparison endpoints or the Flagsmith provider, so shadow results
 * cannot be presented as experiment or provider outcomes.
 */
export function StrategyComparisonPage() {
  const queryClient = useQueryClient();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);

  const shadowQuery = useQuery({
    queryKey: queryKeys.shadowEvaluation,
    queryFn: dashboardApi.shadowEvaluation,
    retry: false,
  });

  const historyQuery = useQuery({
    queryKey: queryKeys.shadowEvaluations(),
    queryFn: () => shadowEvaluationsApi.list(),
    retry: false,
  });

  const detailQuery = useQuery({
    queryKey: queryKeys.shadowEvaluationDetail(selectedId ?? 'none'),
    queryFn: () => shadowEvaluationsApi.get(selectedId ?? ''),
    enabled: Boolean(selectedId),
    retry: false,
  });

  const createMutation = useMutation({
    mutationFn: (payload: ShadowEvaluationCreate) => shadowEvaluationsApi.create(payload),
    onSuccess: (created) => {
      setCreateError(null);
      setSelectedId(created.id);
      // The P3-16 aggregate report is deliberately NOT invalidated: P1-13 rows
      // are a separate store and must never become experiment-style samples.
      void queryClient.invalidateQueries({ queryKey: queryKeys.shadowEvaluations() });
    },
    onError: (error: unknown) => setCreateError(errorMessage(error)),
  });

  const report = shadowQuery.data;
  const rowsByStrategy = new Map(
    (report?.strategies ?? []).map((row) => [row.strategy, row]),
  );
  const policies = ORDER.map((strategy) => ({
    strategy,
    data: rowsByStrategy.get(strategy) ?? null,
  }));
  const availableRows = policies
    .map((item) => item.data)
    .filter((row): row is ShadowEvaluationRow => row !== null);

  const completionData = availableRows
    .filter((row) => row.task_completion_rate !== null)
    .map((row) => ({
      strategy: STRATEGY_LABEL[row.strategy] ?? humanize(row.strategy),
      rate: row.task_completion_rate ?? 0,
    }));

  return (
    <div>
      <PageHeader
        title="Policy Comparison"
        description="Shadow evaluation of the three enforcement policies, kept separate from experiment and Flagsmith results."
      />

      <Alert variant="warning" className="mb-4" title={SHADOW_LABEL}>
        These figures come from shadow sources only. They are not experiment outcomes,
        not Flagsmith experiment results, and never authorise a rollout. Shadow evaluations
        are simulations and never execute tools.
      </Alert>

      <div className="space-y-4">
        <Card data-testid="shadow-submit-card">
          <CardHeader className="flex-row flex-wrap items-center justify-between space-y-0">
            <CardTitle>Submit a proposed tool call</CardTitle>
            <Badge variant="warning">{SHADOW_LABEL}</Badge>
          </CardHeader>
          <CardContent>
            <ShadowEvaluationForm
              onSubmit={(payload) => createMutation.mutate(payload)}
              submitting={createMutation.isPending}
            />
            {createError && (
              <Alert variant="destructive" className="mt-3" title="Shadow evaluation failed">
                {createError}
              </Alert>
            )}
          </CardContent>
        </Card>

        <ShadowEvaluationResult
          evaluation={detailQuery.data ?? null}
          loading={detailQuery.isLoading}
          error={detailQuery.error}
          onRetry={() => void detailQuery.refetch()}
        />

        <ShadowEvaluationHistory
          evaluations={historyQuery.data}
          selectedId={selectedId}
          loading={historyQuery.isLoading}
          error={historyQuery.error}
          onSelect={setSelectedId}
          onRetry={() => void historyQuery.refetch()}
        />
      </div>

      <section className="mt-6" data-testid="shadow-aggregate-report">
        {shadowQuery.isLoading ? (
          <LoadingState label="Loading shadow evaluation…" />
        ) : shadowQuery.isError ? (
          <ErrorState
            error={shadowQuery.error}
            label="Shadow evaluation unavailable"
            onRetry={() => void shadowQuery.refetch()}
          />
        ) : !report || report.status !== 'available' || availableRows.length === 0 ? (
          <EmptyState
            title="No shadow evaluation data"
            description={
              report?.reason === 'no_shadow_evaluation_data'
                ? 'The shadow-evaluation store contains no persisted rows. No experiment results are substituted.'
                : 'The shadow-evaluation store is unavailable. No values are invented.'
            }
          />
        ) : (
          <>
            <div className="mb-4 flex flex-wrap items-center gap-2 text-xs text-muted-foreground" data-testid="shadow-context">
              <span>Source:</span>
              <Badge variant="outline">{report.source}</Badge>
              <span>Shadow sessions:</span>
              <Badge variant="outline">{formatCount(report.total_sessions)}</Badge>
              <span>Retrieved:</span>
              <span>{formatDateTime(report.retrieved_at)}</span>
              <span className="ml-auto">Flagsmith experiment data is not used on this page.</span>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3" data-testid="shadow-policy-metrics">
              {policies.map(({ strategy, data }) => (
                <MetricCard
                  key={strategy}
                  label={`${STRATEGY_LABEL[strategy]} · shadow completion`}
                  value={formatPercent(data?.task_completion_rate ?? null)}
                  hint={
                    data
                      ? `${formatCount(data.session_count)} shadow sessions`
                      : 'No shadow data for this policy'
                  }
                  tone="primary"
                />
              ))}
            </div>

            <Card className="mt-4">
              <CardHeader className="flex-row flex-wrap items-center justify-between space-y-0">
                <CardTitle>Shadow policy comparison</CardTitle>
                <div className="flex flex-wrap gap-x-3 gap-y-1">
                  {METRIC_DEFINITIONS.map((metric) => (
                    <span key={metric.key} className="flex items-center gap-1 text-[11px] text-muted-foreground" title={metric.description}>
                      <Info className="h-3 w-3" /> {metric.label}
                    </span>
                  ))}
                </div>
              </CardHeader>
              <CardContent>
                <Table data-testid="shadow-policy-table">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Policy</TableHead>
                      <TableHead className="text-right">Shadow sessions (n)</TableHead>
                      <TableHead className="text-right">Completion</TableHead>
                      <TableHead className="text-right">Denial</TableHead>
                      <TableHead className="text-right">Intervention</TableHead>
                      <TableHead className="text-right">Intervention count</TableHead>
                      <TableHead>Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {policies.map(({ strategy, data }) => (
                      <TableRow key={strategy}>
                        <TableCell><StrategyBadge strategy={strategy} /></TableCell>
                        <TableCell className="tabular text-right text-xs">{formatCount(data?.session_count ?? null)}</TableCell>
                        <TableCell className="tabular text-right text-xs">{formatPercent(data?.task_completion_rate ?? null)}</TableCell>
                        <TableCell className="tabular text-right text-xs">{formatPercent(data?.denial_rate ?? null)}</TableCell>
                        <TableCell className="tabular text-right text-xs">{formatPercent(data?.intervention_rate ?? null)}</TableCell>
                        <TableCell className="tabular text-right text-xs">{formatCount(data?.intervention_count ?? null)}</TableCell>
                        <TableCell>
                          {data ? (
                            <Badge variant="outline">shadow data</Badge>
                          ) : (
                            <Badge variant="outline">no shadow data</Badge>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>

            <div className="mt-4">
              <ChartCard
                title="Shadow completion by policy"
                description="Rate from persisted shadow rows; policies without data are omitted"
                empty={completionData.length === 0}
              >
                <ComparisonChart data={completionData} valueKey="rate" />
              </ChartCard>
            </div>
          </>
        )}
      </section>
    </div>
  );
}
