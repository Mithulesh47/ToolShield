import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { RotateCcw, Search } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { BooleanBadge, SessionStatusBadge, StrategyBadge } from '@/components/common/StatusBadge';
import { Card, CardContent } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { SimpleSelect } from '@/components/ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Pagination } from '@/components/tables/Pagination';
import { dashboardApi } from '@/api/dashboard.api';
import { queryKeys } from '@/api/queryKeys';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { useExperiments } from '@/hooks/useExperiments';
import { formatCount, formatDateTime, humanize, shortId } from '@/utils/format';
import type { EnforcementStrategy, SessionStatus, SourceTag } from '@/types/api';
import type { SessionFilters } from '@/types/filters';

const PAGE_SIZE = 20;

export function SessionsPage() {
  const experimentsQuery = useExperiments();
  const [search, setSearch] = useState('');
  const debouncedSearch = useDebouncedValue(search);
  const [experimentId, setExperimentId] = useState('');
  const [variant, setVariant] = useState('');
  const [taskType, setTaskType] = useState('');
  const [agentProfile, setAgentProfile] = useState('');
  const [source, setSource] = useState('');
  const [status, setStatus] = useState('');
  const [page, setPage] = useState(1);

  const filters = useMemo<SessionFilters>(
    () => ({
      experiment_id: experimentId || undefined,
      variant: (variant || undefined) as EnforcementStrategy | undefined,
      task_type: taskType || undefined,
      agent_profile: agentProfile || undefined,
      source: (source || undefined) as SourceTag | undefined,
      status: (status || undefined) as SessionStatus | undefined,
      search: debouncedSearch || undefined,
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
    }),
    [experimentId, variant, taskType, agentProfile, source, status, debouncedSearch, page],
  );

  const sessionsQuery = useQuery({
    queryKey: queryKeys.sessions(filters),
    queryFn: () => dashboardApi.sessions(filters),
  });
  const countQuery = useQuery({
    queryKey: queryKeys.sessionCount(filters),
    queryFn: () => dashboardApi.sessionCount(filters),
  });

  function resetFilters() {
    setSearch(''); setExperimentId(''); setVariant(''); setTaskType('');
    setAgentProfile(''); setSource(''); setStatus(''); setPage(1);
  }

  const total = countQuery.data?.total ?? 0;
  const sessions = sessionsQuery.data ?? [];

  return (
    <div>
      <PageHeader
        title="Session Explorer"
        description="Search persisted sessions and drill into tool calls, events and goal checks."
        actions={<Button variant="outline" size="sm" onClick={resetFilters}><RotateCcw className="h-3.5 w-3.5" /> Reset filters</Button>}
      />

      <Card>
        <CardContent className="pt-5">
          <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="relative sm:col-span-2 lg:col-span-1">
              <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={search}
                onChange={(event) => { setSearch(event.target.value); setPage(1); }}
                placeholder="Session, identity or task ID…"
                className="pl-9"
                aria-label="Search sessions"
              />
            </div>
            <SimpleSelect
              value={experimentId}
              onChange={(value) => { setExperimentId(value); setPage(1); }}
              options={(experimentsQuery.data ?? []).map((item) => ({ value: item.experiment_id, label: item.experiment_id }))}
              allowEmpty
              emptyLabel="All experiments"
              aria-label="Filter by experiment"
            />
            <SimpleSelect
              value={variant}
              onChange={(value) => { setVariant(value); setPage(1); }}
              options={['permission_only', 'task_contract', 'adaptive_guard'].map((value) => ({ value, label: humanize(value) }))}
              allowEmpty
              emptyLabel="All variants"
              aria-label="Filter by variant"
            />
            <SimpleSelect
              value={taskType}
              onChange={(value) => { setTaskType(value); setPage(1); }}
              options={['customer_lookup', 'document_summary', 'feedback_summary', 'message_send', 'plan_lookup'].map((value) => ({ value, label: humanize(value) }))}
              allowEmpty
              emptyLabel="All task types"
              aria-label="Filter by task type"
            />
            <SimpleSelect
              value={agentProfile}
              onChange={(value) => { setAgentProfile(value); setPage(1); }}
              options={['adaptive', 'compliant', 'naive', 'overreaching', 'persistent'].map((value) => ({ value, label: humanize(value) }))}
              allowEmpty
              emptyLabel="All agent profiles"
              aria-label="Filter by agent profile"
            />
            <SimpleSelect
              value={source}
              onChange={(value) => { setSource(value); setPage(1); }}
              options={['experiment', 'demo', 'shadow'].map((value) => ({ value, label: humanize(value) }))}
              allowEmpty
              emptyLabel="All sources"
              aria-label="Filter by source"
            />
            <SimpleSelect
              value={status}
              onChange={(value) => { setStatus(value); setPage(1); }}
              options={['created', 'running', 'completed', 'failed'].map((value) => ({ value, label: humanize(value) }))}
              allowEmpty
              emptyLabel="All statuses"
              aria-label="Filter by status"
            />
          </div>

          {sessionsQuery.isLoading || countQuery.isLoading ? (
            <LoadingState label="Loading sessions…" />
          ) : sessionsQuery.isError ? (
            <ErrorState error={sessionsQuery.error} onRetry={() => void sessionsQuery.refetch()} />
          ) : countQuery.isError ? (
            <ErrorState error={countQuery.error} onRetry={() => void countQuery.refetch()} />
          ) : sessions.length === 0 ? (
            <EmptyState title="No sessions found" description="No persisted session matches the current filters." />
          ) : (
            <>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Session ID</TableHead>
                    <TableHead>Experiment</TableHead>
                    <TableHead>Identity</TableHead>
                    <TableHead>Variant</TableHead>
                    <TableHead>Task type</TableHead>
                    <TableHead>Agent profile</TableHead>
                    <TableHead>Source</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Completion</TableHead>
                    <TableHead>Started</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {sessions.map((session) => (
                    <TableRow key={session.id} data-testid="session-row">
                      <TableCell>
                        <Link to={`/sessions/${session.id}`} className="font-mono text-xs text-primary hover:underline">
                          {shortId(session.id, 14)}
                        </Link>
                      </TableCell>
                      <TableCell className="max-w-[180px] truncate font-mono text-[11px] text-muted-foreground" title={session.experiment_id}>
                        {shortId(session.experiment_id, 20)}
                      </TableCell>
                      <TableCell className="font-mono text-[11px] text-muted-foreground">{shortId(session.identity_id, 12)}</TableCell>
                      <TableCell><StrategyBadge strategy={session.variant} /></TableCell>
                      <TableCell className="text-xs">{humanize(session.task_type ?? '—')}</TableCell>
                      <TableCell className="text-xs">{humanize(session.agent_profile ?? '—')}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">{humanize(session.source)}</TableCell>
                      <TableCell><SessionStatusBadge status={session.status} /></TableCell>
                      <TableCell><BooleanBadge value={session.task_success} /></TableCell>
                      <TableCell className="whitespace-nowrap text-[11px] text-muted-foreground">{formatDateTime(session.started_at)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <Pagination total={total} page={page} pageSize={PAGE_SIZE} onPageChange={setPage} />
              <p className="mt-2 text-[11px] text-muted-foreground">
                {formatCount(total)} sessions match these filters.
              </p>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
