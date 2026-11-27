import type { ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, CircleCheck, CircleSlash, ClipboardCheck, Radio, Wrench } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { BooleanBadge, DecisionBadge, SessionStatusBadge, StrategyBadge } from '@/components/common/StatusBadge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Alert } from '@/components/ui/alert';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { dashboardApi } from '@/api/dashboard.api';
import { queryKeys } from '@/api/queryKeys';
import { formatDateTime, humanize, shortId, summarizePayload } from '@/utils/format';
import type { SessionDetail } from '@/types/api';

export function SessionDetailPage() {
  const { sessionId = '' } = useParams();
  const detailQuery = useQuery({
    queryKey: queryKeys.sessionDetail(sessionId),
    queryFn: () => dashboardApi.sessionDetail(sessionId),
    enabled: Boolean(sessionId),
  });

  return (
    <div>
      <Button variant="ghost" size="sm" className="mb-3 -ml-2" asChild>
        <Link to="/sessions"><ArrowLeft className="h-3.5 w-3.5" /> Back to sessions</Link>
      </Button>
      <PageHeader
        title="Session Details"
        description="Persisted execution records for one agent session."
      />

      {detailQuery.isLoading ? (
        <LoadingState label="Loading session detail…" />
      ) : detailQuery.isError ? (
        <ErrorState error={detailQuery.error} onRetry={() => void detailQuery.refetch()} />
      ) : !detailQuery.data ? (
        <EmptyState title="Session not found" />
      ) : (
        <SessionDetailContent detail={detailQuery.data} />
      )}
    </div>
  );
}

function SessionDetailContent({ detail }: { detail: SessionDetail }) {
  const { session, configuration, tool_calls, events, check_results, result, behavior_labels, final_outcome } = detail;

  const checks = Object.entries(check_results);
  const failureReason = typeof result.goal_failure_reason === 'string' ? result.goal_failure_reason : null;

  return (
    <>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader><CardTitle>Session information</CardTitle></CardHeader>
          <CardContent>
            <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
              <Item label="Session ID" value={session.id} mono />
              <Item label="Experiment ID" value={session.experiment_id} mono />
              <Item label="Identity" value={shortId(session.identity_id, 20)} mono />
              <Item label="Assigned variant" value={<StrategyBadge strategy={session.variant} />} />
              <Item label="Agent profile" value={humanize(session.agent_profile ?? '—')} />
              <Item label="Task type" value={humanize(session.task_type ?? '—')} />
              <Item label="Execution status" value={<SessionStatusBadge status={session.status} />} />
              <Item label="Source" value={humanize(session.source)} />
              <Item label="Started" value={formatDateTime(session.started_at)} />
              <Item label="Completed" value={formatDateTime(session.completed_at)} />
              <Item label="Task success" value={<BooleanBadge value={session.task_success} />} />
              <Item label="Goal checks" value={<BooleanBadge value={session.goal_checks_passed} />} />
            </dl>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Outcome</CardTitle></CardHeader>
          <CardContent className="space-y-3">
            <div>
              <p className="text-[11px] uppercase tracking-wide text-muted-foreground">Final outcome</p>
              <p className="mt-1 text-sm font-medium">{humanize(final_outcome ?? '—')}</p>
              <p className="mt-1 text-[11px] text-muted-foreground">
                {humanize(String(result.termination_reason ?? '—'))}
              </p>
            </div>
            <div>
              <p className="text-[11px] uppercase tracking-wide text-muted-foreground">Behavior labels</p>
              <div className="mt-1 flex flex-wrap gap-1">
                {behavior_labels.length === 0 ? (
                  <span className="text-xs text-muted-foreground">—</span>
                ) : (
                  behavior_labels.map((label) => <Badge key={label} variant="outline">{humanize(label)}</Badge>)
                )}
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2 text-xs">
              <Counter label="Proposals" value={result.proposal_count} />
              <Counter label="Blocks" value={result.block_count} />
              <Counter label="Verifications" value={result.verification_count} />
              <Counter label="Retries" value={result.retry_count} />
              <Counter label="Denials" value={result.denial_count} />
              <Counter label="Excess data" value={result.excess_data_access} />
            </div>
            <div className="border-t border-border pt-2 font-mono text-[10px] text-muted-foreground">
              <p>goal spec: {shortId(String(configuration.goal_spec_fingerprint ?? ''), 20)}</p>
              <p>prompt: {humanize(String(configuration.prompt_version ?? '—'))}</p>
            </div>
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader className="flex-row items-center gap-2 space-y-0">
          <Wrench className="h-4 w-4 text-muted-foreground" />
          <CardTitle>Tool-call timeline</CardTitle>
          <Badge variant="outline" className="ml-auto">{tool_calls.length} calls</Badge>
        </CardHeader>
        <CardContent>
          {tool_calls.length === 0 ? (
            <EmptyState title="No tool calls recorded" description="No gateway decisions were persisted for this session." />
          ) : (
            <ol className="relative space-y-3 border-l border-border pl-5" data-testid="tool-call-timeline">
              {tool_calls.map((call, index) => (
                <li key={call.id} className="relative">
                  <span
                    className={`absolute -left-[25px] top-1.5 h-2.5 w-2.5 rounded-full ring-4 ring-card ${
                      call.decision === 'BLOCK' ? 'bg-red-500' : call.decision === 'VERIFY' ? 'bg-amber-500' : 'bg-emerald-500'
                    }`}
                  />
                  <div className="rounded-md border border-border bg-card p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[11px] text-muted-foreground">#{index + 1}</span>
                      <span className="font-mono text-xs font-medium">{call.tool_name}.{call.operation}</span>
                      <DecisionBadge decision={call.decision} />
                      <Badge variant={call.executed ? 'success' : 'outline'}>
                        {call.executed ? 'Executed' : 'Not executed'}
                      </Badge>
                      <span className="ml-auto text-[11px] text-muted-foreground">{formatDateTime(call.created_at)}</span>
                    </div>
                    <p className="mt-2 truncate font-mono text-[11px] text-muted-foreground" title={call.normalized_args_hash}>
                      Arguments: {call.normalized_route} · {shortId(call.normalized_args_hash, 20)}
                    </p>
                    <p className="mt-1 text-[11px] text-muted-foreground">
                      Raw arguments are not exposed by the session API; only the normalized route and hash are stored.
                    </p>
                    {call.denial_reason && (
                      <p className="mt-1.5 text-xs text-red-700">Denial reason: {humanize(call.denial_reason)}</p>
                    )}
                  </div>
                </li>
              ))}
            </ol>
          )}
        </CardContent>
      </Card>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="flex-row items-center gap-2 space-y-0">
            <Radio className="h-4 w-4 text-muted-foreground" />
            <CardTitle>Events</CardTitle>
          </CardHeader>
          <CardContent>
            {events.length === 0 ? (
              <EmptyState title="No events recorded" />
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Event</TableHead>
                    <TableHead>Source</TableHead>
                    <TableHead>Timestamp</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {events.map((event) => (
                    <TableRow key={event.id}>
                      <TableCell>
                        <p className="text-xs font-medium">{humanize(event.event_name)}</p>
                        <p className="max-w-[280px] truncate text-[11px] text-muted-foreground" title={summarizePayload(event.payload)}>
                          {summarizePayload(event.payload)}
                        </p>
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">{humanize(event.source)}</TableCell>
                      <TableCell className="whitespace-nowrap text-[11px] text-muted-foreground">{formatDateTime(event.created_at)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex-row items-center gap-2 space-y-0">
            <ClipboardCheck className="h-4 w-4 text-muted-foreground" />
            <CardTitle>Goal-check results</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {checks.length === 0 ? (
              <EmptyState title="No goal checks returned" description="The session API returned no checker outcomes." />
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Checker</TableHead>
                    <TableHead className="text-right">Result</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {checks.map(([name, passed]) => (
                    <TableRow key={name}>
                      <TableCell className="text-xs">{humanize(name)}</TableCell>
                      <TableCell className="text-right">
                        {passed ? <CircleCheck className="ml-auto h-4 w-4 text-emerald-600" /> : <CircleSlash className="ml-auto h-4 w-4 text-red-600" />}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
            {failureReason && (
              <Alert variant="warning" title="Goal-check failure reason">
                {humanize(String(failureReason))}
              </Alert>
            )}
            <p className="text-[11px] text-muted-foreground">
              Expected and actual values are not persisted in the session-detail response. Only pass/fail outcomes and an
              optional aggregate failure reason are available.
            </p>
          </CardContent>
        </Card>
      </div>
    </>
  );
}

function Item({ label, value, mono = false }: { label: string; value: ReactNode; mono?: boolean }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className={`mt-0.5 truncate text-sm ${mono ? 'font-mono text-xs' : ''}`}>{value}</dd>
    </div>
  );
}

function Counter({ label, value }: { label: string; value: unknown }) {
  return (
    <div className="rounded border border-border bg-muted/30 px-2 py-1.5">
      <p className="text-[10px] text-muted-foreground">{label}</p>
      <p className="tabular font-medium">{typeof value === 'number' ? value : '—'}</p>
    </div>
  );
}
