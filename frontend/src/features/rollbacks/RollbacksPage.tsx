import { Link } from 'react-router-dom';
import { useQueries, useQuery } from '@tanstack/react-query';
import { RotateCcw } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { StatusBadge, StrategyBadge } from '@/components/common/StatusBadge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Alert } from '@/components/ui/alert';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { rolloutsApi } from '@/api/rollouts.api';
import { queryKeys } from '@/api/queryKeys';
import { formatDateTime, humanize, shortId, truncate } from '@/utils/format';

export function RollbacksPage() {
  const rolloutsQuery = useQuery({
    queryKey: queryKeys.rollouts(),
    queryFn: () => rolloutsApi.list(),
  });
  const rollouts = rolloutsQuery.data ?? [];
  const historyQueries = useQueries({
    queries: rollouts.map((rollout) => ({
      queryKey: queryKeys.rolloutHistory(rollout.id),
      queryFn: () => rolloutsApi.history(rollout.id),
      retry: false,
    })),
  });

  const records = rollouts.flatMap((rollout, index) => {
    const events = historyQueries[index]?.data ?? [];
    return events
      .filter((event) => event.action === 'rolled_back' || event.action === 'paused')
      .map((event) => ({ rollout, event }));
  }).sort((a, b) => b.event.created_at.localeCompare(a.event.created_at));

  const anyHistoryError = historyQueries.some((query) => query.isError);

  return (
    <div>
      <PageHeader
        title="Rollback History"
        description="Audit records that restored a previous strategy allocation. History is derived from the backend rollout event trail."
        actions={<Button variant="outline" size="sm" asChild><Link to="/rollouts"><RotateCcw className="h-3.5 w-3.5" /> Manage rollouts</Link></Button>}
      />

      <Alert variant="info" className="mb-4" title="Historical records are preserved">
        Each row is an append-only event from a rollout. Rollback actions remain available on the Rollouts page for
        active, paused, completed, failed and already rolled-back rollouts.
      </Alert>

      <Card>
        <CardHeader><CardTitle>Restoration events</CardTitle></CardHeader>
        <CardContent>
          {rolloutsQuery.isLoading ? (
            <LoadingState label="Loading rollback history…" />
          ) : rolloutsQuery.isError ? (
            <ErrorState error={rolloutsQuery.error} onRetry={() => void rolloutsQuery.refetch()} />
          ) : historyQueries.some((query) => query.isLoading) ? (
            <LoadingState label="Loading rollout audit trails…" />
          ) : anyHistoryError ? (
            <ErrorState label="Some rollout histories could not be loaded." />
          ) : records.length === 0 ? (
            <EmptyState
              title="No rollbacks recorded"
              description="No rollout has been paused or rolled back yet. Completed history will appear here after an operator action."
            />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Rollback ID</TableHead>
                  <TableHead>Associated rollout</TableHead>
                  <TableHead>Previous strategy</TableHead>
                  <TableHead>Restored strategy</TableHead>
                  <TableHead>Reason</TableHead>
                  <TableHead>Operator</TableHead>
                  <TableHead>Timestamp</TableHead>
                  <TableHead>Status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {records.map(({ rollout, event }) => (
                  <TableRow key={event.id} data-testid="rollback-row">
                    <TableCell className="font-mono text-xs">{shortId(event.id, 12)}</TableCell>
                    <TableCell className="font-mono text-[11px] text-muted-foreground">{shortId(rollout.id, 12)}</TableCell>
                    <TableCell><StrategyBadge strategy={rollout.proposed_strategy} /></TableCell>
                    <TableCell><StrategyBadge strategy={rollout.current_strategy} /></TableCell>
                    <TableCell className="max-w-[220px] truncate text-xs" title={event.reason}>{truncate(event.reason || '—', 48)}</TableCell>
                    <TableCell className="text-xs">{event.actor || '—'}</TableCell>
                    <TableCell className="whitespace-nowrap text-[11px] text-muted-foreground">{formatDateTime(event.created_at)}</TableCell>
                    <TableCell>
                      <div className="flex flex-col items-start gap-1">
                        <StatusBadge status={rollout.status} />
                        <Badge variant={event.external_verified ? 'success' : 'outline'}>
                          {event.external_verified ? 'Flag verified' : 'Internal only'}
                        </Badge>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <div className="mt-4 grid gap-4 sm:grid-cols-3">
        <Card><CardContent className="p-4"><p className="text-xs text-muted-foreground">Restoration events</p><p className="tabular mt-1 text-2xl font-semibold">{records.length}</p></CardContent></Card>
        <Card><CardContent className="p-4"><p className="text-xs text-muted-foreground">Rollouts tracked</p><p className="tabular mt-1 text-2xl font-semibold">{rollouts.length}</p></CardContent></Card>
        <Card><CardContent className="p-4"><p className="text-xs text-muted-foreground">Latest action</p><p className="mt-1 text-sm font-medium">{records[0] ? humanize(records[0].event.action) : '—'}</p></CardContent></Card>
      </div>
    </div>
  );
}
