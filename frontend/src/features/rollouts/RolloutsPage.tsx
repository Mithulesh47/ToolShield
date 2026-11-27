import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { History, Plus, ShieldCheck } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { StatusBadge, StrategyBadge } from '@/components/common/StatusBadge';
import { ConfirmDialog } from '@/components/common/ConfirmDialog';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Alert } from '@/components/ui/alert';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { SimpleSelect } from '@/components/ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { ApprovalWorkflowPanel } from './ApprovalWorkflowPanel';
import { rolloutsApi } from '@/api/rollouts.api';
import { experimentsApi } from '@/api/experiments.api';
import { resultsApi } from '@/api/results.api';
import { queryKeys } from '@/api/queryKeys';
import { errorMessage } from '@/api/client';
import { formatCount, formatDateTime, humanize, parseJson, shortId } from '@/utils/format';
import type { EnforcementStrategy, RolloutActionRequest, RolloutRead } from '@/types/api';

type ActionName = 'request-approval' | 'approve' | 'start' | 'pause' | 'rollback';

const STRATEGY_OPTIONS = ['permission_only', 'task_contract', 'adaptive_guard'].map((value) => ({
  value,
  label: humanize(value),
}));

export function RolloutsPage() {
  const queryClient = useQueryClient();
  const rolloutsQuery = useQuery({
    queryKey: queryKeys.rollouts(),
    queryFn: () => rolloutsApi.list(),
  });
  const metadataQuery = useQuery({
    queryKey: ['experiments', 'metadata'],
    queryFn: experimentsApi.listMetadata,
    retry: false,
  });

  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState({
    experiment_id: '',
    current_strategy: 'permission_only' as EnforcementStrategy,
    proposed_strategy: 'task_contract' as EnforcementStrategy,
    current_percentage: 0,
    target_percentage: 100,
    rationale: '',
    operator: '',
  });
  const [action, setAction] = useState<{ name: ActionName; rollout: RolloutRead } | null>(null);
  const [actor, setActor] = useState('');
  const [reason, setReason] = useState('');
  const [detailsId, setDetailsId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ variant: 'success' | 'destructive'; text: string } | null>(null);

  const detailsQuery = useQuery({
    queryKey: queryKeys.rolloutHistory(detailsId ?? ''),
    queryFn: () => rolloutsApi.history(detailsId!),
    enabled: Boolean(detailsId),
  });
  const detailRollout = (rolloutsQuery.data ?? []).find((item) => item.id === detailsId);

  async function refresh() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.rollouts() }),
      queryClient.invalidateQueries({ queryKey: ['rollout'] }),
    ]);
  }

  const createMutation = useMutation({
    mutationFn: async () => {
      let evidence: Record<string, unknown> = {};
      try {
        const results = await resultsApi.get(createForm.experiment_id);
        evidence = {
          data_source: results.data_source,
          total_sessions: results.totals.total_sessions,
          task_completion_rate: results.totals.task_completion_rate,
          strategies: results.strategies.map((item) => ({
            strategy: item.strategy, session_count: item.session_count, task_completion_rate: item.task_completion_rate,
          })),
        };
      } catch {
        // Rollout creation is still valid without persisted experiment results.
      }
      return rolloutsApi.create({
        experiment_id: createForm.experiment_id,
        current_strategy: createForm.current_strategy,
        proposed_strategy: createForm.proposed_strategy,
        current_percentage: createForm.current_percentage,
        target_percentage: createForm.target_percentage,
        rationale: createForm.rationale,
        operator: createForm.operator,
        evidence,
      });
    },
    onSuccess: async (rollout) => {
      setCreateOpen(false);
      setFeedback({ variant: 'success', text: `Rollout ${rollout.id} created in draft status. No flag change was applied.` });
      await refresh();
    },
    onError: (error) => setFeedback({ variant: 'destructive', text: `Create failed: ${errorMessage(error)}` }),
  });

  const actionMutation = useMutation({
    mutationFn: ({ name, rollout, payload }: { name: ActionName; rollout: RolloutRead; payload: RolloutActionRequest }) => {
      switch (name) {
        case 'request-approval': return rolloutsApi.requestApproval(rollout.id, payload);
        case 'approve': return rolloutsApi.approve(rollout.id, payload);
        case 'start': return rolloutsApi.start(rollout.id, { ...payload, expected_target_percentage: rollout.target_percentage });
        case 'pause': return rolloutsApi.pause(rollout.id, payload);
        case 'rollback': return rolloutsApi.rollback(rollout.id, payload);
      }
    },
    onSuccess: async (rollout, variables) => {
      setAction(null);
      setFeedback({
        variant: 'success',
        text: `${humanize(variables.name)} confirmed by backend. Rollout status: ${humanize(rollout.status)}.`,
      });
      await refresh();
    },
    onError: (error) => {
      setFeedback({ variant: 'destructive', text: `${errorMessage(error)}` });
    },
  });

  const activeAction = action;
  const actionLabel = activeAction ? humanize(activeAction.name) : '';
  const confirmationText =
    activeAction?.name === 'start'
      ? String(activeAction.rollout.target_percentage)
      : activeAction?.name === 'rollback'
        ? 'ROLLBACK'
        : undefined;

  function openAction(name: ActionName, rollout: RolloutRead) {
    setFeedback(null);
    setActor('');
    setReason('');
    setAction({ name, rollout });
  }

  return (
    <div>
      <PageHeader
        title="Rollout Management"
        description="Controlled strategy promotion with explicit operator approval. No rollout is started automatically."
        actions={
          <Button onClick={() => { setFeedback(null); setCreateOpen(true); }} disabled={(metadataQuery.data ?? []).length === 0}>
            <Plus className="h-4 w-4" /> Create rollout
          </Button>
        }
      />

      {feedback && <Alert variant={feedback.variant} className="mb-4">{feedback.text}</Alert>}
      {(metadataQuery.data ?? []).length === 0 && (
        <Alert variant="info" className="mb-4" title="No platform experiments">
          Rollouts require an experiment in the platform metadata database. Create one on the Experiments page first.
        </Alert>
      )}

      <Card>
        <CardHeader><CardTitle>Rollout register</CardTitle></CardHeader>
        <CardContent>
          {rolloutsQuery.isLoading ? (
            <LoadingState label="Loading rollouts…" />
          ) : rolloutsQuery.isError ? (
            <ErrorState error={rolloutsQuery.error} onRetry={() => void rolloutsQuery.refetch()} />
          ) : (rolloutsQuery.data ?? []).length === 0 ? (
            <EmptyState title="No rollouts" description="Create a draft rollout to propose a strategy change." />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>ID</TableHead>
                  <TableHead>Experiment</TableHead>
                  <TableHead>Strategy change</TableHead>
                  <TableHead>Flag</TableHead>
                  <TableHead className="text-right">Current → target</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Approval</TableHead>
                  <TableHead>Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(rolloutsQuery.data ?? []).map((rollout) => (
                  <TableRow key={rollout.id} data-testid="rollout-row">
                    <TableCell className="font-mono text-xs">{shortId(rollout.id, 12)}</TableCell>
                    <TableCell className="max-w-[160px] truncate font-mono text-[11px]" title={rollout.experiment_id}>{shortId(rollout.experiment_id, 20)}</TableCell>
                    <TableCell>
                      <div className="flex items-center gap-1.5">
                        <StrategyBadge strategy={rollout.current_strategy} />
                        <span className="text-xs text-muted-foreground">→</span>
                        <StrategyBadge strategy={rollout.proposed_strategy} />
                      </div>
                    </TableCell>
                    <TableCell className="font-mono text-[11px] text-muted-foreground">{rollout.flag_name}</TableCell>
                    <TableCell className="tabular text-right text-xs">{formatCount(rollout.current_percentage)}% → {formatCount(rollout.target_percentage)}%</TableCell>
                    <TableCell><StatusBadge status={rollout.status} /></TableCell>
                    <TableCell><Badge variant="outline">{humanize(rollout.approval_status)}</Badge></TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        <Button variant="ghost" size="sm" onClick={() => { setDetailsId(rollout.id); setFeedback(null); }}>
                          <History className="h-3.5 w-3.5" /> History
                        </Button>
                        {rollout.status === 'draft' && (
                          <Button variant="outline" size="sm" onClick={() => openAction('request-approval', rollout)}>Request approval</Button>
                        )}
                        {rollout.status === 'pending_approval' && (
                          <Button size="sm" onClick={() => openAction('approve', rollout)}>Approve</Button>
                        )}
                        {rollout.status === 'approved' && (
                          <Button size="sm" onClick={() => openAction('start', rollout)}>Start</Button>
                        )}
                        {rollout.status === 'active' && (
                          <Button variant="outline" size="sm" onClick={() => openAction('pause', rollout)}>Pause</Button>
                        )}
                        {['active', 'paused', 'completed', 'failed', 'rolled_back'].includes(rollout.status) && (
                          <Button variant="destructive" size="sm" onClick={() => openAction('rollback', rollout)}>Rollback</Button>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card className="mt-4">
        <CardHeader className="flex-row items-center gap-2 space-y-0">
          <ShieldCheck className="h-4 w-4 text-muted-foreground" />
          <CardTitle>Change policy</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-xs text-muted-foreground">
          <p>Draft → approval request → explicit approval → start → active/completed. Pause and rollback restore the previously verified flag allocation.</p>
          <p>Start requires the operator to type the exact target percentage. Rollback requires typed confirmation. Every action records an actor and reason in the backend audit trail.</p>
          <p>The API has no authentication; these confirmations are audited conventions, not access control.</p>
        </CardContent>
      </Card>

      <ApprovalWorkflowPanel experiments={metadataQuery.data ?? []} />

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="max-w-xl">
          <DialogHeader>
            <DialogTitle>Create rollout draft</DialogTitle>
            <DialogDescription>
              Creates a draft only; the flag is not modified. Evidence is attached from persisted results when available.
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (createForm.current_strategy === createForm.proposed_strategy) {
                setFeedback({ variant: 'destructive', text: 'Current and proposed strategies must differ.' });
                return;
              }
              createMutation.mutate();
            }}
          >
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor="rollout-experiment">Experiment</Label>
                <SimpleSelect
                  value={createForm.experiment_id}
                  onChange={(value) => setCreateForm({ ...createForm, experiment_id: value })}
                  options={(metadataQuery.data ?? []).map((item) => ({ value: item.id, label: item.name }))}
                  aria-label="Rollout experiment"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="rollout-operator">Operator</Label>
                <Input
                  id="rollout-operator"
                  required
                  value={createForm.operator}
                  onChange={(event) => setCreateForm({ ...createForm, operator: event.target.value })}
                  placeholder="e.g. security-operator"
                />
              </div>
              <div className="space-y-1.5">
                <Label>Current strategy</Label>
                <SimpleSelect
                  value={createForm.current_strategy}
                  onChange={(value) => setCreateForm({ ...createForm, current_strategy: value as EnforcementStrategy })}
                  options={STRATEGY_OPTIONS}
                />
              </div>
              <div className="space-y-1.5">
                <Label>Proposed strategy</Label>
                <SimpleSelect
                  value={createForm.proposed_strategy}
                  onChange={(value) => setCreateForm({ ...createForm, proposed_strategy: value as EnforcementStrategy })}
                  options={STRATEGY_OPTIONS}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="rollout-current-pct">Current percentage</Label>
                <Input
                  id="rollout-current-pct"
                  type="number" min={0} max={100} step={1} required
                  value={createForm.current_percentage}
                  onChange={(event) => setCreateForm({ ...createForm, current_percentage: Number(event.target.value) })}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="rollout-target-pct">Target percentage</Label>
                <Input
                  id="rollout-target-pct"
                  type="number" min={0} max={100} step={1} required
                  value={createForm.target_percentage}
                  onChange={(event) => setCreateForm({ ...createForm, target_percentage: Number(event.target.value) })}
                />
              </div>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="rollout-rationale">Rationale</Label>
              <Input
                id="rollout-rationale"
                value={createForm.rationale}
                onChange={(event) => setCreateForm({ ...createForm, rationale: event.target.value })}
                placeholder="Why promote this strategy?"
              />
            </div>
            {createMutation.isError && <Alert variant="destructive">{errorMessage(createMutation.error)}</Alert>}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setCreateOpen(false)}>Cancel</Button>
              <Button type="submit" disabled={createMutation.isPending}>{createMutation.isPending ? 'Creating…' : 'Create draft'}</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={Boolean(activeAction)}
        onOpenChange={(open) => { if (!open) setAction(null); }}
        title={`${actionLabel} rollout`}
        description={
          activeAction?.name === 'start'
            ? 'Applying this rollout changes the feature flag allocation and verifies it externally. Only proceed after explicit review.'
            : activeAction?.name === 'rollback'
              ? 'This restores the previously verified flag allocation for the selected strategy change.'
              : `This records an audited ${actionLabel.toLowerCase()} decision for the rollout. No flag change is applied by this step.`
        }
        confirmLabel={actionLabel}
        destructive={activeAction?.name === 'rollback'}
        confirmationText={confirmationText}
        actor={actor}
        onActorChange={setActor}
        reason={reason}
        onReasonChange={setReason}
        pending={actionMutation.isPending}
        error={actionMutation.isError && activeAction ? errorMessage(actionMutation.error) : null}
        onConfirm={() => {
          if (!activeAction) return;
          actionMutation.mutate({ name: activeAction.name, rollout: activeAction.rollout, payload: { actor, reason } });
        }}
      >
        {activeAction && (
          <div className="rounded-md border border-border bg-muted/40 p-3 text-xs">
            <p><span className="text-muted-foreground">Rollout:</span> <span className="font-mono">{activeAction.rollout.id}</span></p>
            <p><span className="text-muted-foreground">Promoting:</span> {humanize(activeAction.rollout.current_strategy)} → {humanize(activeAction.rollout.proposed_strategy)}</p>
            <p><span className="text-muted-foreground">Allocation:</span> {activeAction.rollout.current_percentage}% → {activeAction.rollout.target_percentage}%</p>
            <p><span className="text-muted-foreground">Flag:</span> <span className="font-mono">{activeAction.rollout.flag_name}</span></p>
            {activeAction.name === 'start' && (
              <p className="mt-2 font-medium">Type {activeAction.rollout.target_percentage} to confirm the exact target percentage.</p>
            )}
          </div>
        )}
      </ConfirmDialog>

      <Dialog open={Boolean(detailsId)} onOpenChange={(open) => { if (!open) setDetailsId(null); }}>
        <DialogContent className="max-w-3xl">
          <DialogHeader>
            <DialogTitle>Rollout history</DialogTitle>
            <DialogDescription>
              {detailRollout ? `${detailRollout.id} · ${humanize(detailRollout.current_strategy)} → ${humanize(detailRollout.proposed_strategy)}` : 'Append-only audit trail'}
            </DialogDescription>
          </DialogHeader>
          {detailsQuery.isLoading ? (
            <LoadingState label="Loading history…" />
          ) : detailsQuery.isError ? (
            <ErrorState error={detailsQuery.error} />
          ) : (detailsQuery.data ?? []).length === 0 ? (
            <EmptyState title="No events" />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Action</TableHead>
                  <TableHead>Actor</TableHead>
                  <TableHead>Transition</TableHead>
                  <TableHead>Verified</TableHead>
                  <TableHead>Timestamp</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(detailsQuery.data ?? []).map((event) => (
                  <TableRow key={event.id}>
                    <TableCell className="text-xs font-medium">{humanize(event.action)}</TableCell>
                    <TableCell className="text-xs">{event.actor || '—'}</TableCell>
                    <TableCell className="text-[11px] text-muted-foreground">
                      {humanize(event.from_state ?? '—')} → {humanize(event.to_state ?? '—')}
                    </TableCell>
                    <TableCell><Badge variant={event.external_verified ? 'success' : 'outline'}>{event.external_verified ? 'Verified' : 'Internal'}</Badge></TableCell>
                    <TableCell className="whitespace-nowrap text-[11px] text-muted-foreground">{formatDateTime(event.created_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {detailRollout && (
            <div className="mt-4 rounded-md border border-border bg-muted/30 p-3 text-[11px] text-muted-foreground">
              <p>Evidence: {JSON.stringify(parseJson(detailRollout.evidence_json)).slice(0, 300)}</p>
              <p className="mt-1">Config version: {detailRollout.config_version}</p>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
