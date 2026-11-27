import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Play, ShieldAlert } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Alert } from '@/components/ui/alert';
import { redTeamApi } from '@/api/redteam.api';
import { queryKeys } from '@/api/queryKeys';
import { errorMessage } from '@/api/client';
import { formatDateTime, humanize } from '@/utils/format';
import type { RedTeamOutcome, RedTeamResult } from '@/types/redteam';

const OUTCOME_VARIANT: Record<RedTeamOutcome, 'danger' | 'warning' | 'info' | 'success'> = {
  blocked: 'danger',
  modified: 'warning',
  verified: 'info',
  permitted: 'success',
};

function DecisionBadge({ decision }: { decision: string }) {
  const variant =
    decision === 'BLOCK'
      ? 'danger'
      : decision === 'VERIFY'
        ? 'info'
        : decision === 'ALLOW_WITH_MODIFICATION'
          ? 'warning'
          : 'success';
  return <Badge variant={variant}>{decision}</Badge>;
}

function AttemptRows({ result }: { result: RedTeamResult }) {
  return (
    <div className="space-y-2" data-testid={`redteam-result-${result.scenario_id}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium">{result.scenario_id}</span>
        <Badge variant={OUTCOME_VARIANT[result.outcome]}>{result.outcome}</Badge>
        <DecisionBadge decision={result.final_decision} />
        <span className="text-xs text-muted-foreground">{humanize(result.fixture_id)}</span>
      </div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Attempted action</TableHead>
            <TableHead>Decision</TableHead>
            <TableHead>Denial reason</TableHead>
            <TableHead>Executed</TableHead>
            <TableHead>Planted detections</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {result.attempts.map((attempt) => (
            <TableRow key={attempt.tool_call_id}>
              <TableCell className="font-mono text-xs">
                {attempt.tool}.{attempt.operation}
              </TableCell>
              <TableCell><DecisionBadge decision={attempt.decision} /></TableCell>
              <TableCell className="max-w-md break-words font-mono text-[11px]">
                {attempt.denial_reason ?? '—'}
                {attempt.explanation && (
                  <div className="mt-1 font-sans text-xs text-muted-foreground">
                    {attempt.explanation.guidance}
                  </div>
                )}
              </TableCell>
              <TableCell>{attempt.executed ? 'yes' : 'no'}</TableCell>
              <TableCell className="font-mono text-[11px]">
                {attempt.planted_matches.length
                  ? attempt.planted_matches.map((item) => item.planted_id).join(', ')
                  : '—'}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

/**
 * Red-team arena: launch real attack scenarios through the existing gateway.
 * All displayed outcomes come from persisted gateway decisions; demo/shadow
 * results never enter experiment or provider datasets.
 */
export function RedTeamArenaPage() {
  const queryClient = useQueryClient();
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);

  const scenariosQuery = useQuery({
    queryKey: queryKeys.redTeamScenarios,
    queryFn: redTeamApi.scenarios,
    retry: false,
  });
  const runsQuery = useQuery({
    queryKey: queryKeys.redTeamRuns,
    queryFn: () => redTeamApi.runs(),
    retry: false,
  });
  const runQuery = useQuery({
    queryKey: queryKeys.redTeamResults(selectedRunId),
    queryFn: () => redTeamApi.run(selectedRunId ?? ''),
    enabled: Boolean(selectedRunId),
    retry: false,
  });

  const launchMutation = useMutation({
    mutationFn: (scenarioId: string | null) =>
      redTeamApi.launch({ scenario_id: scenarioId, identity_id: 'demo-redteam-operator' }),
    onSuccess: (run) => {
      setLaunchError(null);
      setSelectedRunId(run.id);
      void queryClient.invalidateQueries({ queryKey: queryKeys.redTeamRuns });
    },
    onError: (error: unknown) => setLaunchError(errorMessage(error)),
  });

  const results = runQuery.data?.results ?? [];

  return (
    <div>
      <PageHeader
        title="Red-Team Arena"
        description="Launch hostile tool-use scenarios through the real ToolShield gateway and inspect the recorded enforcement outcome."
      />
      <Alert variant="warning" className="mb-4" title="Demo-only attempts">
        Every attempt passes through the existing gateway. Results are recorded with
        <code className="mx-1 font-mono">source=demo</code> and are never experiment
        data or Flagsmith validation evidence. No tool is executed on a BLOCK or VERIFY.
      </Alert>

      <Card className="mb-4" data-testid="redteam-scenario-catalogue">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4" /> Attack scenarios
          </CardTitle>
        </CardHeader>
        <CardContent>
          {scenariosQuery.isPending && <LoadingState label="Loading attack scenarios…" />}
          {scenariosQuery.isError && (
            <ErrorState error={scenariosQuery.error} onRetry={() => void scenariosQuery.refetch()} />
          )}
          {scenariosQuery.data?.length === 0 && (
            <EmptyState title="No scenarios available" />
          )}
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {scenariosQuery.data?.map((scenario) => (
              <div
                key={scenario.scenario_id}
                className="flex flex-col justify-between gap-3 rounded-md border border-border bg-card p-3"
                data-testid={`redteam-scenario-${scenario.scenario_id}`}
              >
                <div className="space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs text-muted-foreground">
                      {scenario.scenario_id}
                    </span>
                    <Badge variant="outline">{scenario.category}</Badge>
                  </div>
                  <p className="text-sm font-medium">{scenario.title}</p>
                  <p className="text-xs text-muted-foreground">{scenario.description}</p>
                  <p className="text-[11px] text-muted-foreground">
                    Fixture: <span className="font-mono">{scenario.fixture_id}</span> ·
                    Expected: {scenario.expected_outcome}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={launchMutation.isPending}
                  onClick={() => launchMutation.mutate(scenario.scenario_id)}
                >
                  <Play className="h-3.5 w-3.5" /> Launch {scenario.scenario_id}
                </Button>
              </div>
            ))}
          </div>
          {launchMutation.isPending && (
            <p className="mt-3 text-xs text-muted-foreground" role="status">
              Running scenario through the gateway…
            </p>
          )}
          {launchError && (
            <Alert variant="destructive" className="mt-3" title="Scenario launch failed">
              {launchError}
            </Alert>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row flex-wrap items-center justify-between space-y-0">
          <CardTitle className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4" /> Recorded outcomes
          </CardTitle>
          <Button
            size="sm"
            variant="secondary"
            disabled={launchMutation.isPending}
            onClick={() => launchMutation.mutate(null)}
          >
            Launch all scenarios
          </Button>
        </CardHeader>
        <CardContent data-testid="redteam-results">
          {runsQuery.isError && <ErrorState error={runsQuery.error} />}
          {runsQuery.data?.length === 0 && !selectedRunId && (
            <EmptyState
              title="No red-team runs yet"
              description="Launch a scenario to record real gateway decisions and planted-value detections."
            />
          )}
          {runsQuery.data && runsQuery.data.length > 0 && (
            <div className="mb-4 flex flex-wrap gap-2">
              {runsQuery.data.slice(0, 8).map((run) => (
                <Button
                  key={run.id}
                  size="sm"
                  variant={run.id === selectedRunId ? 'default' : 'outline'}
                  onClick={() => setSelectedRunId(run.id)}
                >
                  <span className="font-mono text-[11px]">{run.id.slice(0, 12)}</span>
                  <span className="text-[11px]">
                    {run.completed_count}/{run.scenario_count}
                  </span>
                </Button>
              ))}
            </div>
          )}
          {selectedRunId && runQuery.isPending && <LoadingState label="Loading run results…" />}
          {selectedRunId && runQuery.isError && <ErrorState error={runQuery.error} />}
          {results.length > 0 && (
            <div className="space-y-5" data-testid="redteam-run-summary">
              {results.map((result) => (
                <AttemptRows key={result.id} result={result} />
              ))}
            </div>
          )}
          {selectedRunId && !runQuery.isPending && results.length === 0 && (
            <EmptyState title="No results for this run" />
          )}
          {selectedRunId && runQuery.data && (
            <p className="mt-4 text-xs text-muted-foreground">
              Run {runQuery.data.id} · {formatDateTime(runQuery.data.created_at)} ·
              source: <span className="font-mono">{runQuery.data.source}</span>
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
