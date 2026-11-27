import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowDown, ArrowUp, Filter, Plus, Search } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { StatusBadge, StrategyBadge } from '@/components/common/StatusBadge';
import { Card, CardContent } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { SimpleSelect } from '@/components/ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Pagination } from '@/components/tables/Pagination';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Alert } from '@/components/ui/alert';
import { experimentsApi } from '@/api/experiments.api';
import { resultsApi } from '@/api/results.api';
import { queryKeys } from '@/api/queryKeys';
import { errorMessage } from '@/api/client';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { useExperiments } from '@/hooks/useExperiments';
import { formatCount, formatDate, humanize } from '@/utils/format';

type SortField = 'name' | 'status' | 'total_sessions' | 'created_at';

export function ExperimentsPage() {
  const queryClient = useQueryClient();
  const experimentsQuery = useExperiments();
  const metadataQuery = useQuery({
    queryKey: ['experiments', 'metadata'],
    queryFn: experimentsApi.listMetadata,
    retry: false,
  });
  const runsQuery = useQuery({
    queryKey: queryKeys.experimentRuns,
    queryFn: experimentsApi.listRuns,
  });

  const experiments = experimentsQuery.data ?? [];
  const resultQueries = useQueries({
    queries: experiments.map((experiment) => ({
      queryKey: queryKeys.results(experiment.experiment_id),
      queryFn: () => resultsApi.get(experiment.experiment_id),
      retry: false,
    })),
  });
  const resultByExperiment = new Map(
    experiments.map((experiment, index) => [experiment.experiment_id, resultQueries[index]?.data]),
  );

  const [search, setSearch] = useState('');
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState('');
  const [sortField, setSortField] = useState<SortField>('name');
  const [sortAsc, setSortAsc] = useState(true);
  const [page, setPage] = useState(1);
  const pageSize = 10;
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState({ experiment_id: '', name: '', description: '' });
  const [mutationError, setMutationError] = useState<string | null>(null);

  const createMutation = useMutation({
    mutationFn: () =>
      experimentsApi.createMetadata({
        experiment_id: form.experiment_id.trim(),
        name: form.name.trim(),
        description: form.description.trim(),
      }),
    onSuccess: async () => {
      setCreateOpen(false);
      setForm({ experiment_id: '', name: '', description: '' });
      setMutationError(null);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.dashboardExperiments }),
        queryClient.invalidateQueries({ queryKey: ['experiments', 'metadata'] }),
      ]);
    },
    onError: (error) => setMutationError(errorMessage(error)),
  });

  const metadataById = new Map((metadataQuery.data ?? []).map((item) => [item.id, item]));
  const runsByExperiment = new Map<string, string[]>();
  (runsQuery.data ?? []).forEach((run) => {
    const list = runsByExperiment.get(run.experiment_id) ?? [];
    list.push(run.execution_mode);
    runsByExperiment.set(run.experiment_id, list);
  });

  const rows = useMemo(() => {
    const filtered = experiments.filter((experiment) => {
      const needle = debouncedSearch.toLowerCase().trim();
      const matchesSearch =
        !needle ||
        experiment.experiment_id.toLowerCase().includes(needle) ||
        experiment.name.toLowerCase().includes(needle) ||
        experiment.description.toLowerCase().includes(needle);
      const matchesStatus = !status || experiment.status.toLowerCase() === status.toLowerCase();
      return matchesSearch && matchesStatus;
    });
    const valueFor = (experiment: (typeof experiments)[number]) => {
      if (sortField === 'created_at') return metadataById.get(experiment.experiment_id)?.created_at ?? '';
      return String(experiment[sortField] ?? '').toLowerCase();
    };
    return [...filtered].sort((a, b) => {
      const left = valueFor(a);
      const right = valueFor(b);
      const comparison = sortField === 'total_sessions'
        ? Number(left) - Number(right)
        : left.localeCompare(right);
      return sortAsc ? comparison : -comparison;
    });
  }, [experiments, debouncedSearch, status, sortField, sortAsc, metadataById]);

  const pageRows = rows.slice((page - 1) * pageSize, page * pageSize);
  const statusOptions = [...new Set(experiments.map((item) => item.status))].map((value) => ({
    value,
    label: humanize(value),
  }));

  function toggleSort(field: SortField) {
    if (field === sortField) setSortAsc((value) => !value);
    else {
      setSortField(field);
      setSortAsc(true);
    }
  }

  return (
    <div>
      <PageHeader
        title="Experiments"
        description="Persisted experiment records and asynchronous batch executions."
        actions={
          <Button onClick={() => setCreateOpen(true)}>
            <Plus className="h-4 w-4" /> New experiment
          </Button>
        }
      />

      {createMutation.isSuccess && (
        <Alert variant="success" title="Experiment created" className="mb-4">
          The backend confirmed creation of {form.experiment_id || 'the experiment'}.
        </Alert>
      )}
      {createMutation.isError && mutationError && (
        <Alert variant="destructive" title="Creation failed" className="mb-4">{mutationError}</Alert>
      )}

      <Card>
        <CardContent className="pt-5">
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center">
            <div className="relative flex-1">
              <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={search}
                onChange={(event) => { setSearch(event.target.value); setPage(1); }}
                placeholder="Search by name or experiment ID…"
                className="pl-9"
                aria-label="Search experiments"
              />
            </div>
            <div className="flex items-center gap-2">
              <Filter className="h-4 w-4 text-muted-foreground" />
              <SimpleSelect
                value={status}
                onChange={(value) => { setStatus(value); setPage(1); }}
                options={statusOptions}
                allowEmpty
                emptyLabel="All statuses"
                className="w-44"
                aria-label="Filter by status"
              />
            </div>
          </div>

          {experimentsQuery.isLoading ? (
            <LoadingState label="Loading experiments…" />
          ) : experimentsQuery.isError ? (
            <ErrorState error={experimentsQuery.error} onRetry={() => void experimentsQuery.refetch()} />
          ) : experiments.length === 0 ? (
            <EmptyState title="No experiments" description="Create an experiment to begin." />
          ) : rows.length === 0 ? (
            <EmptyState title="No matching experiments" description="Adjust the search or status filter." />
          ) : (
            <>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>
                      <button type="button" onClick={() => toggleSort('name')} className="inline-flex items-center gap-1">
                        Experiment {sortField === 'name' && (sortAsc ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
                      </button>
                    </TableHead>
                    <TableHead>ID</TableHead>
                    <TableHead>
                      <button type="button" onClick={() => toggleSort('status')} className="inline-flex items-center gap-1">
                        Status {sortField === 'status' && (sortAsc ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
                      </button>
                    </TableHead>
                    <TableHead>
                      <button type="button" onClick={() => toggleSort('created_at')} className="inline-flex items-center gap-1">
                        Created {sortField === 'created_at' && (sortAsc ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleSort('total_sessions')} className="inline-flex items-center gap-1">
                        Sessions {sortField === 'total_sessions' && (sortAsc ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
                      </button>
                    </TableHead>
                    <TableHead>Execution mode</TableHead>
                    <TableHead>Variants</TableHead>
                    <TableHead />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {pageRows.map((experiment) => {
                    const result = resultByExperiment.get(experiment.experiment_id);
                    const variants = Array.isArray(result?.config?.variants) ? result.config.variants as string[] : [];
                    const modes = runsByExperiment.get(experiment.experiment_id) ?? [];
                    return (
                      <TableRow key={experiment.experiment_id} data-testid="experiment-row">
                        <TableCell>
                          <Link to={`/experiments/${experiment.experiment_id}`} className="font-medium hover:underline">
                            {experiment.name}
                          </Link>
                          {experiment.description && (
                            <p className="mt-0.5 line-clamp-1 text-[11px] text-muted-foreground">{experiment.description}</p>
                          )}
                        </TableCell>
                        <TableCell className="font-mono text-xs text-muted-foreground">{experiment.experiment_id}</TableCell>
                        <TableCell><StatusBadge status={experiment.status} /></TableCell>
                        <TableCell className="text-xs text-muted-foreground">
                          {formatDate(metadataById.get(experiment.experiment_id)?.created_at)}
                        </TableCell>
                        <TableCell className="tabular text-right">{formatCount(experiment.total_sessions)}</TableCell>
                        <TableCell className="text-xs">
                          {modes.length > 0 ? humanize([...new Set(modes)].join(', ')) : result?.execution_mode ? humanize(result.execution_mode) : '—'}
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1">
                            {variants.length > 0
                              ? variants.map((variant) => <StrategyBadge key={variant} strategy={variant} />)
                              : <span className="text-xs text-muted-foreground">—</span>}
                          </div>
                        </TableCell>
                        <TableCell>
                          <Button variant="ghost" size="sm" asChild>
                            <Link to={`/experiments/${experiment.experiment_id}`}>Details</Link>
                          </Button>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
              <Pagination total={rows.length} page={page} pageSize={pageSize} onPageChange={setPage} />
            </>
          )}
        </CardContent>
      </Card>

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Create experiment metadata</DialogTitle>
            <DialogDescription>
              Calls POST /api/experiments. Creating metadata does not execute an experiment; use the detail page to start a batch.
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(event) => { event.preventDefault(); createMutation.mutate(); }}
          >
            <div className="space-y-1.5">
              <Label htmlFor="new-experiment-id">Experiment ID</Label>
              <Input
                id="new-experiment-id"
                required
                value={form.experiment_id}
                onChange={(event) => setForm({ ...form, experiment_id: event.target.value })}
                placeholder="e.g. security-review-2026"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="new-experiment-name">Name</Label>
              <Input
                id="new-experiment-name"
                required
                value={form.name}
                onChange={(event) => setForm({ ...form, name: event.target.value })}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="new-experiment-description">Description</Label>
              <Input
                id="new-experiment-description"
                value={form.description}
                onChange={(event) => setForm({ ...form, description: event.target.value })}
              />
            </div>
            {createMutation.isError && mutationError && <Alert variant="destructive">{mutationError}</Alert>}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setCreateOpen(false)}>Cancel</Button>
              <Button type="submit" disabled={createMutation.isPending}>
                {createMutation.isPending ? 'Creating…' : 'Create experiment'}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
