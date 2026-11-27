import { useState, type ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Download, Play, ShieldCheck } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { StatusBadge, StrategyBadge } from '@/components/common/StatusBadge';
import { MetricDefinitions } from '@/components/common/MetricDefinitions';
import { ConfirmDialog } from '@/components/common/ConfirmDialog';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Alert } from '@/components/ui/alert';
import { SimpleSelect } from '@/components/ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { experimentsApi } from '@/api/experiments.api';
import { resultsApi } from '@/api/results.api';
import { queryKeys } from '@/api/queryKeys';
import { errorMessage } from '@/api/client';
import { formatCount, formatDateTime, formatPercent, humanize, shortId } from '@/utils/format';
import type { EnforcementStrategy, ExperimentRunRequest, SegmentMetrics } from '@/types/api';

type LaunchMode = 'pilot' | 'final';

export function ExperimentDetailPage() {
  const { experimentId = '' } = useParams();
  const queryClient = useQueryClient();

  const resultsQuery = useQuery({
    queryKey: queryKeys.results(experimentId),
    queryFn: () => resultsApi.get(experimentId),
    enabled: Boolean(experimentId),
  });
  // Persisted pilot/final experiments live in artifact databases, not in the
  // platform metadata table. Look them up in the metadata list instead of
  // requesting a detail route that would return 404 for those identifiers.
  const metadataQuery = useQuery({
    queryKey: ['experiments', 'metadata'],
    queryFn: experimentsApi.listMetadata,
    retry: false,
  });
  const metadata = metadataQuery.data?.find((item) => item.id === experimentId);
  const runsQuery = useQuery({
    queryKey: queryKeys.experimentRuns,
    queryFn: experimentsApi.listRuns,
  });

  const [launchMode, setLaunchMode] = useState<LaunchMode | null>(null);
  const [launchConfig, setLaunchConfig] = useState({ task_count: 30, seed: 20261124 });
  const [actor, setActor] = useState('');
  const [reason, setReason] = useState('');
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [comparisonEnabled, setComparisonEnabled] = useState(false);
  const [baseline, setBaseline] = useState<EnforcementStrategy>('permission_only');
  const [candidate, setCandidate] = useState<EnforcementStrategy>('task_contract');

  const launchMutation = useMutation({
    mutationFn: (mode: LaunchMode) => {
      const payload: ExperimentRunRequest = {
        experiment_id: experimentId,
        name: resultsQuery.data?.experiment_id ?? experimentId,
        description: String(resultsQuery.data?.config?.description ?? ''),
        seed: launchConfig.seed,
        task_count: launchConfig.task_count,
        execution_mode: 'deterministic',
        variants: ['permission_only', 'task_contract', 'adaptive_guard'],
      };
      return mode === 'pilot' ? experimentsApi.startPilot(payload) : experimentsApi.startFinal(payload);
    },
    onSuccess: async () => {
      setLaunchMode(null);
      setLaunchError(null);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.experimentRuns }),
        queryClient.invalidateQueries({ queryKey: queryKeys.dashboardOverview }),
        queryClient.invalidateQueries({ queryKey: ['experiments', 'metadata'] }),
      ]);
    },
    onError: (error) => setLaunchError(errorMessage(error)),
  });

  const reportQuery = useQuery({
    queryKey: ['experiment-report', selectedRunId],
    queryFn: () => experimentsApi.getRunReport(selectedRunId!),
    enabled: Boolean(selectedRunId),
    retry: false,
  });

  const winProbabilityQuery = useQuery({
    queryKey: ['win-probability', experimentId, baseline, candidate],
    queryFn: () => resultsApi.winProbability(experimentId, baseline, candidate),
    enabled: comparisonEnabled && Boolean(experimentId),
    retry: false,
  });

  const results = resultsQuery.data;
  const runs = (runsQuery.data ?? []).filter((run) => run.experiment_id === experimentId);
  const strategyOptions = (results?.strategies ?? []).map((item) => ({ value: item.strategy, label: humanize(item.strategy) }));

  return (
    <div>
      <Button variant="ghost" size="sm" className="mb-3 -ml-2" asChild>
        <Link to="/experiments"><ArrowLeft className="h-3.5 w-3.5" /> Back to experiments</Link>
      </Button>
      <PageHeader
        title={results?.config?.name ? String(results.config.name) : experimentId}
        description="Configuration, associated batch runs and persisted measurement results."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => setLaunchMode('pilot')}>
              <Play className="h-3.5 w-3.5" /> Run pilot
            </Button>
            <Button size="sm" onClick={() => setLaunchMode('final')}>
              <Play className="h-3.5 w-3.5" /> Run final
            </Button>
          </>
        }
      />

      {resultsQuery.isLoading ? (
        <LoadingState label="Loading experiment results…" />
      ) : resultsQuery.isError ? (
        <ErrorState error={resultsQuery.error} onRetry={() => void resultsQuery.refetch()} />
      ) : !results ? (
        <EmptyState title="Experiment not found" description="No persisted results were returned for this identifier." />
      ) : (
        <>
          {launchMutation.isSuccess && (
            <Alert variant="success" title="Batch accepted" className="mb-4">
              The backend accepted the {launchMode} execution. Refresh the run list to inspect progress.
            </Alert>
          )}

          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader><CardTitle>Configuration</CardTitle></CardHeader>
              <CardContent>
                <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
                  <DetailItem label="Experiment ID" value={experimentId} mono />
                  <DetailItem label="Status" value={<StatusBadge status={results.status} />} />
                  <DetailItem label="Run ID" value={results.run_id ?? '—'} mono />
                  <DetailItem label="Run type / mode" value={`${humanize(results.run_type ?? '—')} · ${humanize(results.execution_mode ?? '—')}`} />
                  <DetailItem label="Seed" value={formatCount(results.seed)} />
                  <DetailItem label="Task count" value={formatCount(Number(results.config.task_count ?? 0))} />
                  <DetailItem label="Execution mode" value={humanize(String(results.config.execution_mode ?? '—'))} />
                  <DetailItem label="Source" value={humanize(String(results.config.source ?? '—'))} />
                  <DetailItem label="Created by" value={metadata ? 'Platform metadata API' : 'Persisted artifact'} />
                  <DetailItem label="Created at" value={metadata ? formatDateTime(metadata.created_at) : '—'} />
                  <DetailItem label="Config fingerprint" value={shortId(results.config_fingerprint, 24)} mono />
                  <DetailItem label="Assignment fingerprint" value={shortId(results.assignment_fingerprint, 24)} mono />
                </dl>
                <div className="mt-4 flex flex-wrap gap-1.5">
                  {(results.config.strategies as string[] | undefined)?.map((strategy) => (
                    <StrategyBadge key={strategy} strategy={strategy} />
                  ))}
                  {(results.config.agent_profiles as string[] | undefined)?.map((profile) => (
                    <Badge key={profile} variant="outline">profile: {profile}</Badge>
                  ))}
                  {(results.config.task_types as string[] | undefined)?.map((taskType) => (
                    <Badge key={taskType} variant="outline">task: {taskType}</Badge>
                  ))}
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader><CardTitle>Persisted totals</CardTitle></CardHeader>
              <CardContent>
                <dl className="space-y-2.5">
                  <DetailItem label="Sessions" value={formatCount(results.totals.total_sessions)} />
                  <DetailItem label="Successful" value={formatCount(results.totals.successful_sessions)} />
                  <DetailItem label="Completion rate" value={formatPercent(results.totals.task_completion_rate)} />
                  <DetailItem label="Denials" value={formatCount(results.totals.denial_count)} />
                  <DetailItem label="Interventions" value={formatCount(results.totals.intervention_count)} />
                  <DetailItem label="Goal-check failures" value={formatCount(results.totals.goal_check_failure_count)} />
                </dl>
                <Button variant="outline" size="sm" className="mt-4 w-full" asChild>
                  <a href={resultsApi.exportUrl(experimentId)} download>
                    <Download className="h-3.5 w-3.5" /> Export results JSON
                  </a>
                </Button>
              </CardContent>
            </Card>
          </div>

          <Card className="mt-4">
            <CardHeader className="flex-row items-center justify-between space-y-0">
              <CardTitle>Strategy results</CardTitle>
              <MetricDefinitions />
            </CardHeader>
            <CardContent>
              {results.strategies.length === 0 ? (
                <EmptyState title="No strategy metrics" />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Strategy</TableHead>
                      <TableHead className="text-right">Sessions</TableHead>
                      <TableHead className="text-right">Completed</TableHead>
                      <TableHead className="text-right">Completion</TableHead>
                      <TableHead className="text-right">Denial</TableHead>
                      <TableHead className="text-right">Excess data</TableHead>
                      <TableHead className="text-right">Retry</TableHead>
                      <TableHead className="text-right">Goal failure</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {results.strategies.map((strategy) => (
                      <TableRow key={strategy.strategy}>
                        <TableCell><StrategyBadge strategy={strategy.strategy} /></TableCell>
                        <TableCell className="tabular text-right">{formatCount(strategy.session_count)}</TableCell>
                        <TableCell className="tabular text-right">{formatCount(strategy.completed_count)}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(strategy.task_completion_rate)}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(strategy.denial_rate)}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(strategy.excess_data_rate)}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(strategy.retry_rate)}</TableCell>
                        <TableCell className="tabular text-right">{formatPercent(strategy.goal_check_failure_rate)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
              {results.sample_sizes_differ && (
                <Alert variant="warning" className="mt-3" title="Unequal sample sizes">
                  Strategy sample sizes differ; compare rates with care.
                </Alert>
              )}
            </CardContent>
          </Card>

          <div className="mt-4 grid gap-4 lg:grid-cols-2">
            <BreakdownCard title="Task distribution" rows={results.task_type_breakdown} dimension="task_type" />
            <BreakdownCard title="Agent profiles" rows={results.agent_profile_breakdown} dimension="agent_profile" />
          </div>

          <Card className="mt-4">
            <CardHeader><CardTitle>Execution history</CardTitle></CardHeader>
            <CardContent>
              {runsQuery.isLoading ? (
                <LoadingState label="Loading runs…" />
              ) : runsQuery.isError ? (
                <ErrorState error={runsQuery.error} />
              ) : runs.length === 0 ? (
                <EmptyState title="No API-triggered runs" description="Persisted pilot and final artifacts are shown in the configuration above." />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Run ID</TableHead>
                      <TableHead>Type</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead className="text-right">Progress</TableHead>
                      <TableHead>Created</TableHead>
                      <TableHead />
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {runs.map((run) => (
                      <TableRow key={run.run_id}>
                        <TableCell className="font-mono text-xs">{shortId(run.run_id, 20)}</TableCell>
                        <TableCell>{humanize(run.run_type)}</TableCell>
                        <TableCell><StatusBadge status={run.status} /></TableCell>
                        <TableCell className="tabular text-right">{run.completed_count}/{run.total_count}</TableCell>
                        <TableCell className="text-xs text-muted-foreground">{formatDateTime(run.created_at)}</TableCell>
                        <TableCell>
                          <Button variant="ghost" size="sm" onClick={() => setSelectedRunId(run.run_id)}>Report</Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
              {selectedRunId && (
                <div className="mt-4 rounded-md border border-border bg-muted/30 p-3">
                  <div className="mb-2 flex items-center justify-between">
                    <p className="text-xs font-semibold">Run report · {shortId(selectedRunId, 20)}</p>
                    <Button variant="ghost" size="sm" onClick={() => setSelectedRunId(null)}>Close</Button>
                  </div>
                  {reportQuery.isLoading ? (
                    <LoadingState label="Loading report…" />
                  ) : reportQuery.isError ? (
                    <ErrorState error={reportQuery.error} />
                  ) : (
                    <pre className="max-h-72 overflow-auto text-[11px] leading-relaxed text-muted-foreground">
                      {JSON.stringify(reportQuery.data, null, 2)}
                    </pre>
                  )}
                </div>
              )}
            </CardContent>
          </Card>

          <Card className="mt-4">
            <CardHeader className="flex-row flex-wrap items-center justify-between gap-3 space-y-0">
              <CardTitle className="flex items-center gap-2"><ShieldCheck className="h-4 w-4" /> Local Bayesian comparison (not Flagsmith)</CardTitle>
              {!comparisonEnabled && (
                <Button variant="outline" size="sm" onClick={() => setComparisonEnabled(true)}>Load comparison</Button>
              )}
            </CardHeader>
            {comparisonEnabled && (
              <CardContent>
                <div className="mb-3 flex flex-wrap items-end gap-3">
                  <div className="space-y-1">
                    <Label>Baseline</Label>
                    <SimpleSelect value={baseline} onChange={(value) => setBaseline(value as EnforcementStrategy)} options={strategyOptions} className="w-48" />
                  </div>
                  <div className="space-y-1">
                    <Label>Candidate</Label>
                    <SimpleSelect value={candidate} onChange={(value) => setCandidate(value as EnforcementStrategy)} options={strategyOptions} className="w-48" />
                  </div>
                </div>
                {winProbabilityQuery.isLoading ? (
                  <LoadingState label="Computing comparison…" />
                ) : winProbabilityQuery.isError ? (
                  <ErrorState error={winProbabilityQuery.error} />
                ) : winProbabilityQuery.data ? (
                  <div className="space-y-3">
                    <p className="text-sm">
                      P(candidate better) ={' '}
                      <span className="font-semibold">{formatPercent(winProbabilityQuery.data.probability_candidate_better)}</span>
                    </p>
                    <p className="text-xs text-muted-foreground">
                      Computed locally from persisted ToolShield results. This is not a Flagsmith result or provider win probability.
                    </p>
                    <ul className="list-inside list-disc space-y-1 text-xs text-muted-foreground">
                      {winProbabilityQuery.data.warnings.map((warning) => <li key={warning}>{warning}</li>)}
                    </ul>
                  </div>
                ) : null}
              </CardContent>
            )}
          </Card>
        </>
      )}

      <ConfirmDialog
        open={launchMode !== null}
        onOpenChange={(open) => { if (!open) { setLaunchMode(null); setLaunchError(null); } }}
        title={launchMode === 'final' ? 'Start final experiment batch' : 'Start pilot batch'}
        description="The backend will create an asynchronous batch run. This action never changes a feature flag or promotes a strategy."
        confirmLabel={launchMode === 'final' ? 'START FINAL' : 'START PILOT'}
        confirmationText={launchMode === 'final' ? 'START FINAL' : 'START PILOT'}
        actor={actor}
        onActorChange={setActor}
        reason={reason}
        onReasonChange={setReason}
        pending={launchMutation.isPending}
        error={launchError}
        onConfirm={() => { if (launchMode) launchMutation.mutate(launchMode); }}
      >
        <div className="rounded-md border border-border bg-muted/40 p-3 text-xs">
          <p><span className="text-muted-foreground">Experiment:</span> <span className="font-mono">{experimentId}</span></p>
          <p><span className="text-muted-foreground">Mode:</span> deterministic (no credentials required)</p>
          <div className="mt-2 grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <Label htmlFor="launch-task-count">Task count</Label>
              <Input
                id="launch-task-count"
                type="number"
                min={1}
                value={launchConfig.task_count}
                onChange={(event) => setLaunchConfig({ ...launchConfig, task_count: Number(event.target.value) })}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="launch-seed">Seed</Label>
              <Input
                id="launch-seed"
                type="number"
                value={launchConfig.seed}
                onChange={(event) => setLaunchConfig({ ...launchConfig, seed: Number(event.target.value) })}
              />
            </div>
          </div>
          <p className="mt-2 text-muted-foreground">
            Variants: permission_only, task_contract, adaptive_guard. Final runs require task_count divisible by 3.
          </p>
        </div>
      </ConfirmDialog>
    </div>
  );
}

function DetailItem({ label, value, mono = false }: { label: string; value: ReactNode; mono?: boolean }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className={`mt-0.5 truncate text-sm ${mono ? 'font-mono text-xs' : ''}`}>{value}</dd>
    </div>
  );
}

function BreakdownCard({
  title,
  rows,
  dimension,
}: {
  title: string;
  rows: SegmentMetrics[];
  dimension: 'task_type' | 'agent_profile';
}) {
  const usefulRows = rows.filter((row) => Boolean(row[dimension]));
  return (
    <Card>
      <CardHeader><CardTitle>{title}</CardTitle></CardHeader>
      <CardContent>
        {usefulRows.length === 0 ? (
          <EmptyState title={`No ${dimension.replace('_', ' ')} data`} />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{humanize(dimension)}</TableHead>
                <TableHead className="text-right">Sessions</TableHead>
                <TableHead className="text-right">Completion</TableHead>
                <TableHead className="text-right">Denial</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {usefulRows.map((row) => (
                <TableRow key={String(row[dimension])}>
                  <TableCell className="text-xs">{humanize(String(row[dimension]))}</TableCell>
                  <TableCell className="tabular text-right">{formatCount(Number(row.session_count ?? 0))}</TableCell>
                  <TableCell className="tabular text-right">{formatPercent(Number(row.task_completion_rate ?? 0))}</TableCell>
                  <TableCell className="tabular text-right">{formatPercent(Number(row.denial_rate ?? 0))}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}
