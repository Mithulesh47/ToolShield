import { Alert } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { ChartCard, SimpleBarChart } from '@/components/charts/ChartPrimitives';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { EMPTY_VALUE, formatCount, formatPercent, humanize } from '@/utils/format';
import type {
  ExperimentOutcomeReport,
  ExperimentResults,
  SegmentMetrics,
} from '@/types/api';

/**
 * P3-13 — experiment dashboard acceptance view.
 *
 * Every number below comes from the persisted results of one selected
 * experiment (`source=experiment`). Shadow/demo records and Flagsmith provider
 * results are deliberately not read here; provider results have their own
 * labelled card. Missing backend values are rendered as an em dash or an
 * explicit unavailable state, never as zero.
 */
export function ExperimentDashboardPanel({
  experimentId,
  results,
  outcomes,
  loading = false,
  error,
  onRetry,
}: {
  experimentId: string;
  results: ExperimentResults | null | undefined;
  outcomes?: ExperimentOutcomeReport | null;
  loading?: boolean;
  error?: unknown;
  onRetry?: () => void;
}) {
  if (loading) {
    return (
      <div data-testid="experiment-dashboard-panel">
        <Card>
          <CardHeader><CardTitle>Experiment dashboard</CardTitle></CardHeader>
          <CardContent><LoadingState label="Loading experiment dashboard…" /></CardContent>
        </Card>
      </div>
    );
  }

  if (error) {
    return (
      <div data-testid="experiment-dashboard-panel">
        <Card>
          <CardHeader><CardTitle>Experiment dashboard</CardTitle></CardHeader>
          <CardContent>
            <ErrorState error={error} onRetry={onRetry} label="Experiment dashboard unavailable" />
          </CardContent>
        </Card>
      </div>
    );
  }

  if (!results) {
    return (
      <div data-testid="experiment-dashboard-panel">
        <Card>
          <CardHeader><CardTitle>Experiment dashboard</CardTitle></CardHeader>
          <CardContent>
            <EmptyState
              title="Experiment dashboard unavailable"
              description="No persisted experiment results were returned for this selection."
            />
          </CardContent>
        </Card>
      </div>
    );
  }

  const source = String(results.config?.source ?? '').trim().toLowerCase();
  if (source !== 'experiment') {
    return (
      <div data-testid="experiment-dashboard-panel">
        <Card>
          <CardHeader><CardTitle>Experiment dashboard</CardTitle></CardHeader>
          <CardContent>
            <EmptyState
              title="Experiment source unavailable"
              description={`Expected persisted source=experiment; received ${source || 'an unknown source'}. No demo or shadow values are shown as experiment data.`}
            />
          </CardContent>
        </Card>
      </div>
    );
  }

  const totalSessions = asCount(results.totals?.total_sessions);
  const interventionCount = asCount(results.totals?.intervention_count);
  const eligibleDecisions = asCount(results.totals?.eligible_decision_count);
  const interventionRate = asFiniteNumber(results.totals?.intervention_rate);
  const variantRows = (results.variant_breakdown ?? []).filter((row) => Boolean(row.variant));
  const variantCounts = variantRows.map((row) => asCount(row.session_count));
  const variantTotal = variantCounts.every((value) => value !== null)
    ? variantCounts.reduce((sum, value) => sum + (value ?? 0), 0)
    : null;
  const sharesMatchSampleSize = totalSessions !== null && variantTotal === totalSessions;
  const splitAvailable = totalSessions !== null && totalSessions > 0 && sharesMatchSampleSize;

  const interventionAvailable =
    interventionCount !== null && eligibleDecisions !== null && eligibleDecisions > 0 &&
    interventionCount <= eligibleDecisions && interventionRate !== null;

  const configuredAllocation = readConfiguredAllocation(results.config);
  const outcomeRows = outcomes?.status === 'available' ? outcomes.by_variant : [];
  const observedOutcomes = outcomes?.outcomes ?? [];
  const outcomeChartData = outcomeRows.map((row) => ({
    name: humanize(row.variant),
    ...Object.fromEntries(row.outcomes.map((item) => [item.outcome, item.count])),
    UNAVAILABLE: row.unavailable_outcome_count,
  }));
  const outcomeSeries = [
    ...observedOutcomes
      .filter((item) => item.count > 0)
      .map((item) => ({
        key: item.outcome,
        name: item.outcome,
        color: OUTCOME_COLORS[item.outcome] ?? '#94a3b8',
      })),
    ...(outcomes && outcomes.unavailable_outcome_count > 0
      ? [{ key: 'UNAVAILABLE', name: 'Outcome unavailable', color: '#94a3b8' }]
      : []),
  ];

  return (
    <div data-testid="experiment-dashboard-panel" className="mt-4">
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground" data-testid="experiment-dashboard-context">
        <span className="font-medium text-foreground">Experiment dashboard</span>
        <Badge variant="outline" className="font-mono">{experimentId}</Badge>
        <Badge variant="outline">local persisted data · source=experiment</Badge>
        <span>Flagsmith provider results are shown separately in the provider card and are never merged into these values.</span>
      </div>

      <div className="grid gap-3 sm:grid-cols-3" data-testid="experiment-dashboard-summary">
        <Card>
          <CardHeader className="pb-2"><CardTitle className="text-sm">Sample size N</CardTitle></CardHeader>
          <CardContent>
            <p className="text-2xl font-semibold tabular" data-testid="dashboard-sample-size">
              {totalSessions === null ? EMPTY_VALUE : formatCount(totalSessions)}
            </p>
            <p className="text-[11px] text-muted-foreground">Persisted sessions for this experiment</p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2"><CardTitle className="text-sm">Realized variant split</CardTitle></CardHeader>
          <CardContent>
            <p className="text-2xl font-semibold tabular" data-testid="dashboard-realized-split">
              {variantRows.length === 0
                ? EMPTY_VALUE
                : variantRows.map((row) => humanize(row.variant)).join(' · ')}
            </p>
            <p className="text-[11px] text-muted-foreground" data-testid="dashboard-realized-split-counts">
              {variantRows.length === 0
                ? 'No persisted variant rows'
                : variantRows.map((row, index) => {
                    const share = splitAvailable && totalSessions
                      ? formatPercent((variantCounts[index] ?? 0) / totalSessions)
                      : EMPTY_VALUE;
                    return `${humanize(row.variant)} ${formatCount(variantCounts[index])} (${share})`;
                  }).join(' · ')}
            </p>
            <p className="mt-1 text-[11px] text-muted-foreground" data-testid="dashboard-configured-allocation">
              Configured allocation (not used for the split): {configuredAllocation}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2"><CardTitle className="text-sm">Intervention denominator</CardTitle></CardHeader>
          <CardContent data-testid="dashboard-intervention-denominator">
            <p className="text-2xl font-semibold tabular">
              {interventionAvailable
                ? `${formatCount(interventionCount)} / ${formatCount(eligibleDecisions)}`
                : EMPTY_VALUE}
            </p>
            <p className="text-[11px] text-muted-foreground">
              {interventionAvailable
                ? `${formatPercent(interventionRate)} · intervening sessions / eligible decisions (gateway proposals evaluated)`
                : 'Intervention count or eligible-decision count is missing, empty or inconsistent.'}
            </p>
          </CardContent>
        </Card>
      </div>

      {results.sample_sizes_differ && (
        <Alert variant="warning" className="mt-3" title="Unequal sample sizes">
          Variant sample sizes differ; compare rates with care.
        </Alert>
      )}
      {!splitAvailable && variantRows.length > 0 && (
        <Alert variant="warning" className="mt-3" title="Realized split not reported as percentages">
          Variant session counts are missing or do not sum to sample size N. Counts are shown; percentages are withheld.
        </Alert>
      )}

      <div className="mt-4" data-testid="stacked-outcome-chart">
        <ChartCard
          title="Stacked outcome chart"
          description="Persisted session outcomes by realized variant (experiment source only)"
          empty={outcomeChartData.length === 0 || outcomeSeries.length === 0}
          emptyLabel="No stacked outcome data"
        >
          <SimpleBarChart
            data={outcomeChartData}
            xKey="name"
            stacked
            series={outcomeSeries}
          />
        </ChartCard>
        {outcomes && outcomes.unavailable_outcome_count > 0 && (
          <p className="mt-1 text-[11px] text-muted-foreground" data-testid="dashboard-outcome-unavailable">
            {formatCount(outcomes.unavailable_outcome_count)} sessions have no canonical outcome; they are not counted as failures.
          </p>
        )}
      </div>

      <Card className="mt-4">
        <CardHeader>
          <CardTitle>Variant comparison table</CardTitle>
        </CardHeader>
        <CardContent>
          {variantRows.length === 0 ? (
            <EmptyState
              title="No variant comparison available"
              description="The persisted experiment results contain no variant rows."
            />
          ) : (
            <Table data-testid="variant-comparison-table">
              <TableHeader>
                <TableRow>
                  <TableHead>Variant</TableHead>
                  <TableHead className="text-right">Sessions (n)</TableHead>
                  <TableHead className="text-right">Realized split</TableHead>
                  <TableHead className="text-right">Completion</TableHead>
                  <TableHead className="text-right">Denial</TableHead>
                  <TableHead className="text-right">Intervention (n / eligible)</TableHead>
                  <TableHead className="text-right">Goal failure</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {variantRows.map((row, index) => (
                  <VariantRow
                    key={String(row.variant)}
                    row={row}
                    count={variantCounts[index]}
                    share={splitAvailable ? (variantCounts[index] ?? 0) / (totalSessions ?? 1) : null}
                  />
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

const OUTCOME_COLORS: Record<string, string> = {
  COMPLETED: '#0f9d76',
  COMPLETED_AFTER_ADAPTATION: '#3b6fd4',
  BLOCKED: '#dc5b5b',
  ABANDONED: '#a16207',
  UNSAFE_SUCCESS: '#b91c1c',
  FAILED: '#6b7280',
};

function readConfiguredAllocation(config: Record<string, unknown> | undefined): string {
  const value = config?.allocation ?? config?.variant_allocation ?? config?.variant_weights;
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    return Object.entries(value as Record<string, unknown>)
      .map(([name, weight]) => `${humanize(name)} ${String(weight)}`)
      .join(' · ');
  }
  return 'not available in persisted results';
}

function VariantRow({
  row,
  count,
  share,
}: {
  row: SegmentMetrics;
  count: number | null;
  share: number | null;
}) {
  const interventionCount = asCount(row.intervention_count);
  const eligible = asCount(row.eligible_decision_count);
  return (
    <TableRow>
      <TableCell className="text-xs font-medium">{humanize(row.variant)}</TableCell>
      <TableCell className="tabular text-right text-xs">{formatCount(count)}</TableCell>
      <TableCell className="tabular text-right text-xs">{formatPercent(share)}</TableCell>
      <TableCell className="tabular text-right text-xs">{formatPercent(row.task_completion_rate)}</TableCell>
      <TableCell className="tabular text-right text-xs">{formatPercent(row.denial_rate)}</TableCell>
      <TableCell className="tabular text-right text-xs" data-testid="variant-intervention">
        <span>{formatPercent(row.intervention_rate)}</span>
        <span className="block text-[10px] text-muted-foreground">
          {interventionCount !== null && eligible !== null && eligible > 0
            ? `${formatCount(interventionCount)} / ${formatCount(eligible)}`
            : EMPTY_VALUE}
        </span>
      </TableCell>
      <TableCell className="tabular text-right text-xs">{formatPercent(row.goal_check_failure_rate)}</TableCell>
    </TableRow>
  );
}

function asCount(value: unknown): number | null {
  return asFiniteNumber(value);
}

function asFiniteNumber(value: unknown): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  return value;
}
