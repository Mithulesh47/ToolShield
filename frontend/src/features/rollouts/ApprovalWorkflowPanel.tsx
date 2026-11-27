/**
 * P3-18 — approval-controlled rollout panel.
 *
 * This extends the existing rollout page; the legacy register and its actions
 * remain untouched. Approval and application are separate confirmations, and
 * the exact provider-verified diff is shown before either decision.
 */
import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ShieldCheck } from 'lucide-react';
import { ConfirmDialog } from '@/components/common/ConfirmDialog';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { SimpleSelect } from '@/components/ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Alert } from '@/components/ui/alert';
import { rolloutProposalsApi } from '@/api/rolloutProposals.api';
import { errorMessage } from '@/api/client';
import { formatDateTime, humanize, shortId } from '@/utils/format';
import type {
  ConfigurationDiff,
  EnforcementStrategy,
  FlagConfiguration,
  RolloutProposalActionRequest,
} from '@/types/api';

const STRATEGY_OPTIONS = ['permission_only', 'task_contract', 'adaptive_guard'].map((value) => ({
  value,
  label: humanize(value),
}));

type WorkflowAction = 'approve' | 'apply' | 'rollback';

interface Props {
  experiments: Array<{ id: string; name: string }>;
}

function variantRows(config: FlagConfiguration | null | undefined) {
  if (!config?.variants) return [];
  return Object.keys(config.variants).sort().map((key) => ({
    key,
    value: config.variants[key].value,
    percentage: config.variants[key].percentage,
  }));
}

function ConfigBlock({
  title,
  config,
  testId,
}: {
  title: string;
  config: FlagConfiguration | null | undefined;
  testId: string;
}) {
  return (
    <div data-testid={testId} className="rounded-md border border-border bg-muted/30 p-3">
      <p className="mb-2 text-xs font-medium">{title}</p>
      {config?.flag_name && (
        <p data-testid={`${testId}-flag`} className="mb-1 font-mono text-[11px] text-muted-foreground">
          {config.flag_name} · enabled={String(config.enabled)}
        </p>
      )}
      {variantRows(config).length === 0 ? (
        <p className="text-xs text-muted-foreground">No provider configuration recorded.</p>
      ) : (
        <ul className="space-y-0.5 text-[11px]">
          {variantRows(config).map((row) => (
            <li key={row.key} className="flex justify-between gap-2">
              <span className="font-mono">{row.key}</span>
              <span className="tabular">{row.value} · {row.percentage}%</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function DiffBlock({ diff, testId }: { diff: ConfigurationDiff | null | undefined; testId: string }) {
  return (
    <div data-testid={testId} className="rounded-md border border-border bg-muted/30 p-3">
      <p className="mb-2 text-xs font-medium">Exact configuration diff</p>
      {!diff?.changes?.length ? (
        <p className="text-xs text-muted-foreground">No changes recorded.</p>
      ) : (
        <ul className="space-y-0.5 text-[11px]">
          {diff.changes.map((change) => (
            <li key={change.path} data-testid="config-diff-row" className="flex justify-between gap-2">
              <span className="font-mono">{change.path}</span>
              <span className="tabular">{String(change.before)} → {String(change.after)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function ApprovalWorkflowPanel({ experiments }: Props) {
  const queryClient = useQueryClient();
  const proposalsQuery = useQuery({
    queryKey: ['rollout-proposals'],
    queryFn: () => rolloutProposalsApi.list(),
    retry: false,
  });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [form, setForm] = useState({
    experiment_id: '',
    proposed_strategy: 'adaptive_guard' as EnforcementStrategy,
    target_percentage: 100,
    actor: '',
    rationale: '',
  });
  const [action, setAction] = useState<WorkflowAction | null>(null);
  const [actor, setActor] = useState('');
  const [reason, setReason] = useState('');
  const [feedback, setFeedback] = useState<{ variant: 'success' | 'destructive'; text: string } | null>(null);

  useEffect(() => {
    if (!form.experiment_id && experiments.length > 0) {
      setForm((current) => ({ ...current, experiment_id: experiments[0].id }));
    }
  }, [experiments, form.experiment_id]);

  const selected = (proposalsQuery.data ?? []).find((item) => item.id === selectedId) ?? null;
  const historyQuery = useQuery({
    queryKey: ['rollout-proposals', selectedId, 'history'],
    queryFn: () => rolloutProposalsApi.history(selectedId!),
    enabled: Boolean(selectedId),
    retry: false,
  });

  async function refresh() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['rollout-proposals'] }),
      queryClient.invalidateQueries({ queryKey: ['rollout-proposals', selectedId, 'history'] }),
    ]);
  }

  const createMutation = useMutation({
    mutationFn: () =>
      rolloutProposalsApi.create({
        experiment_id: form.experiment_id,
        proposed_strategy: form.proposed_strategy,
        target_percentage: form.target_percentage,
        actor: form.actor,
        rationale: form.rationale,
      }),
    onSuccess: async (proposal) => {
      setReviewOpen(false);
      setCreateOpen(false);
      setSelectedId(proposal.id);
      setFeedback({
        variant: 'success',
        text: `Proposal ${proposal.id} recorded with an exact diff. No flag change was applied.`,
      });
      await refresh();
    },
    onError: (error) => setFeedback({ variant: 'destructive', text: `Proposal rejected: ${errorMessage(error)}` }),
  });

  const actionMutation = useMutation({
    mutationFn: ({ name, payload }: { name: WorkflowAction; payload: RolloutProposalActionRequest }) => {
      if (!selected) throw new Error('No proposal selected.');
      switch (name) {
        case 'approve': return rolloutProposalsApi.approve(selected.id, payload);
        case 'apply': return rolloutProposalsApi.apply(selected.id, payload);
        case 'rollback': return rolloutProposalsApi.rollback(selected.id, payload);
      }
    },
    onSuccess: async (proposal, variables) => {
      setAction(null);
      setFeedback({
        variant: 'success',
        text: variables.name === 'approve'
          ? `Proposal ${proposal.id} approved. The flag was not modified.`
          : variables.name === 'apply'
            ? `Proposal ${proposal.id} applied and verified by the provider.`
            : `Rollout ${proposal.id} rolled back and verified by the provider.`,
      });
      await refresh();
    },
    onError: (error) => setFeedback({ variant: 'destructive', text: `Provider operation failed: ${errorMessage(error)}` }),
  });

  const availableActions: WorkflowAction[] = [];
  if (selected?.workflow_state === 'proposed') availableActions.push('approve');
  if (selected?.workflow_state === 'approved') availableActions.push('apply');
  if (selected?.workflow_state === 'applied') availableActions.push('rollback');

  const confirmationText = action === 'approve' ? 'APPROVE' : action === 'apply' ? 'APPLY' : 'ROLLBACK';
  const actionDescription = action === 'approve'
    ? 'Approval records an audited decision only. It does not mutate the feature flag. The exact changes are shown below.'
    : action === 'apply'
      ? 'This writes the exact proposed allocation to Flagsmith and verifies the result by reading it back.'
      : 'This restores the saved original configuration and verifies the result by reading it back.';

  function openAction(name: WorkflowAction) {
    setFeedback(null);
    setActor('');
    setReason('');
    setAction(name);
  }

  return (
    <Card data-testid="approval-workflow" className="mt-4">
      <CardHeader className="flex-row items-center gap-2 space-y-0">
        <ShieldCheck className="h-4 w-4 text-muted-foreground" />
        <CardTitle>Rollout approval workflow</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-xs text-muted-foreground">
          PROPOSED → APPROVED → APPLIED → ROLLED_BACK. Only the explicit apply step writes the
          single flag <span className="font-mono">toolshield_enforcement_strategy</span>. Approval
          alone never mutates a flag.
        </p>
        <Button
          data-testid="create-proposal"
          onClick={() => { setFeedback(null); setCreateOpen(true); }}
          disabled={experiments.length === 0}
        >
          Create proposal
        </Button>
        {feedback && (
          <div data-testid="workflow-feedback">
            <Alert variant={feedback.variant}>{feedback.text}</Alert>
          </div>
        )}
        {selected && ['failed', 'uncertain', 'rejected'].includes(selected.provider_status) && (
          <div data-testid="provider-status-alert">
            <Alert variant="destructive">
              Provider status: {selected.provider_status}
              {selected.provider_detail ? ` — ${selected.provider_detail}` : ''}. No success is claimed.
            </Alert>
          </div>
        )}

        {proposalsQuery.isLoading ? (
          <LoadingState label="Loading proposals…" />
        ) : proposalsQuery.isError ? (
          <ErrorState error={proposalsQuery.error} onRetry={() => void proposalsQuery.refetch()} />
        ) : (proposalsQuery.data ?? []).length === 0 ? (
          <EmptyState title="No proposals" description="Create a proposal to review an exact flag configuration diff." />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Proposal</TableHead>
                <TableHead>Flag</TableHead>
                <TableHead>Creator</TableHead>
                <TableHead>State</TableHead>
                <TableHead>Approval</TableHead>
                <TableHead>Application</TableHead>
                <TableHead>Rollback</TableHead>
                <TableHead>Provider</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {(proposalsQuery.data ?? []).map((proposal) => (
                <TableRow key={proposal.id} data-testid="proposal-row">
                  <TableCell className="font-mono text-xs">{shortId(proposal.id, 12)}</TableCell>
                  <TableCell className="font-mono text-[11px]">{proposal.flag_name}</TableCell>
                  <TableCell className="text-xs">{proposal.creator ?? '—'}</TableCell>
                  <TableCell><Badge variant="outline">{humanize(proposal.workflow_state)}</Badge></TableCell>
                  <TableCell className="text-xs">
                    {humanize(proposal.approval_status)}
                    {proposal.approved_by ? ` · ${proposal.approved_by}` : ''}
                  </TableCell>
                  <TableCell className="text-xs">{humanize(proposal.application_status)}</TableCell>
                  <TableCell className="text-xs">{humanize(proposal.rollback_status)}</TableCell>
                  <TableCell className="text-xs">{humanize(proposal.provider_status)}</TableCell>
                  <TableCell>
                    <Button size="sm" variant="outline" onClick={() => { setSelectedId(proposal.id); setFeedback(null); }}>
                      Review
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        {selected && (
          <div data-testid="proposal-detail" className="space-y-3 rounded-md border border-border p-3">
            <div className="flex flex-wrap items-center gap-2">
              <p data-testid="detail-flag-name" className="font-mono text-sm font-medium">{selected.flag_name}</p>
              <Badge variant="outline">{humanize(selected.workflow_state)}</Badge>
              <span className="text-xs text-muted-foreground">Creator: {selected.creator ?? '—'}</span>
              <span className="text-xs text-muted-foreground">
                Approval: {humanize(selected.approval_status)} · {selected.approved_by ?? '—'}
              </span>
              <span className="text-xs text-muted-foreground">
                Application: {humanize(selected.application_status)} · {selected.applied_by ?? '—'}
              </span>
              <span className="text-xs text-muted-foreground">
                Rollback: {humanize(selected.rollback_status)} · {selected.rolled_back_by ?? '—'}
              </span>
              <span data-testid="detail-provider-status" className="text-xs text-muted-foreground">
                Provider: {humanize(selected.provider_status)}
              </span>
            </div>
            <div className="grid gap-3 md:grid-cols-3">
              <ConfigBlock title="Current configuration" config={selected.current_configuration} testId="current-config" />
              <ConfigBlock title="Proposed configuration" config={selected.proposed_configuration} testId="proposed-config" />
              <DiffBlock diff={selected.configuration_diff} testId="configuration-diff" />
            </div>
            <p className="text-[11px] text-muted-foreground">
              Approval alone does not mutate the flag. Only apply writes the proposed allocation.
            </p>
            <div className="flex flex-wrap gap-2">
              {availableActions.map((name) => (
                <Button key={name} data-testid={`workflow-${name}`} onClick={() => openAction(name)}>
                  {name === 'approve' ? 'Approve proposal' : name === 'apply' ? 'Apply approved proposal' : 'Roll back applied rollout'}
                </Button>
              ))}
              {availableActions.length === 0 && (
                <span className="text-xs text-muted-foreground">No action is available in this state.</span>
              )}
            </div>
          </div>
        )}

        {selected && (
          <div className="space-y-2">
            <p className="text-sm font-medium">Audit history</p>
            {historyQuery.isLoading ? (
              <LoadingState label="Loading audit history…" />
            ) : historyQuery.isError ? (
              <ErrorState error={historyQuery.error} />
            ) : (historyQuery.data ?? []).length === 0 ? (
              <EmptyState title="No audit events" />
            ) : (
              <Table data-testid="workflow-history">
                <TableHeader>
                  <TableRow>
                    <TableHead>Action</TableHead>
                    <TableHead>Actor</TableHead>
                    <TableHead>Transition</TableHead>
                    <TableHead>Reason</TableHead>
                    <TableHead>Verified</TableHead>
                    <TableHead>Timestamp</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(historyQuery.data ?? []).map((event) => (
                    <TableRow key={event.id} data-testid="workflow-history-row">
                      <TableCell className="text-xs font-medium">{humanize(event.action)}</TableCell>
                      <TableCell className="text-xs">{event.actor || '—'}</TableCell>
                      <TableCell className="text-[11px] text-muted-foreground">
                        {humanize(event.from_state ?? '—')} → {humanize(event.to_state ?? '—')}
                      </TableCell>
                      <TableCell className="text-xs">{event.reason || '—'}</TableCell>
                      <TableCell><Badge variant={event.external_verified ? 'success' : 'outline'}>{event.external_verified ? 'Verified' : 'Internal'}</Badge></TableCell>
                      <TableCell className="text-[11px] text-muted-foreground">{formatDateTime(event.created_at)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
        )}
      </CardContent>

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Create rollout proposal</DialogTitle>
            <DialogDescription>
              Records a proposal and exact diff from the live flag. No flag change is applied.
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              if (!form.experiment_id || !form.actor.trim()) return;
              setReviewOpen(true);
            }}
          >
            <div className="space-y-1.5">
              <Label htmlFor="proposal-experiment">Experiment</Label>
              <SimpleSelect
                value={form.experiment_id}
                onChange={(value) => setForm({ ...form, experiment_id: value })}
                options={experiments.map((item) => ({ value: item.id, label: item.name }))}
                aria-label="Proposal experiment"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="proposal-actor">Proposal creator</Label>
              <Input
                id="proposal-actor"
                required
                value={form.actor}
                onChange={(event) => setForm({ ...form, actor: event.target.value })}
                placeholder="e.g. security-operator"
              />
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label>Proposed strategy</Label>
                <SimpleSelect
                  value={form.proposed_strategy}
                  onChange={(value) => setForm({ ...form, proposed_strategy: value as EnforcementStrategy })}
                  options={STRATEGY_OPTIONS}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="proposal-target">Target percentage</Label>
                <Input
                  id="proposal-target"
                  type="number" min={0} max={100} step={0.01} required
                  value={form.target_percentage}
                  onChange={(event) => setForm({ ...form, target_percentage: Number(event.target.value) })}
                />
              </div>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="proposal-rationale">Rationale</Label>
              <Input
                id="proposal-rationale"
                value={form.rationale}
                onChange={(event) => setForm({ ...form, rationale: event.target.value })}
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setCreateOpen(false)}>Cancel</Button>
              <Button type="submit" data-testid="review-proposal">Review proposal</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={reviewOpen}
        onOpenChange={setReviewOpen}
        title="Confirm proposal"
        description="This records the proposal and exact diff only. No feature flag is changed."
        confirmLabel="Create proposal"
        confirmationText="PROPOSE"
        pending={createMutation.isPending}
        error={createMutation.isError ? errorMessage(createMutation.error) : null}
        onConfirm={() => createMutation.mutate()}
      />

      <ConfirmDialog
        open={Boolean(action)}
        onOpenChange={(open) => { if (!open) setAction(null); }}
        title={`${action ? humanize(action) : ''} rollout`}
        description={actionDescription}
        confirmLabel={action === 'approve' ? 'Approve only' : action === 'apply' ? 'Apply now' : 'Roll back now'}
        destructive={action === 'rollback'}
        confirmationText={confirmationText}
        actor={actor}
        onActorChange={setActor}
        reason={reason}
        pending={actionMutation.isPending}
        error={actionMutation.isError && action ? errorMessage(actionMutation.error) : null}
        onConfirm={() => {
          if (!action) return;
          actionMutation.mutate({
            name: action,
            payload: { actor, reason, confirm: true, expected_target_percentage: selected?.target_percentage },
          });
        }}
      >
        {selected && (
          <div className="space-y-2">
            <p data-testid="confirm-flag-name" className="text-xs"><span className="text-muted-foreground">Flag:</span> <span className="font-mono">{selected.flag_name}</span></p>
            <p className="text-xs"><span className="text-muted-foreground">Creator:</span> {selected.creator ?? '—'} · <span className="text-muted-foreground">Approver:</span> {selected.approved_by ?? '—'}</p>
            <p className="text-xs"><span className="text-muted-foreground">Status:</span> {humanize(selected.approval_status)} · {humanize(selected.application_status)} · {humanize(selected.rollback_status)}</p>
            <DiffBlock diff={selected.configuration_diff} testId="confirm-diff" />
            {action === 'approve' && (
              <p data-testid="approval-no-mutation" className="text-xs font-medium">
                Approval alone does not mutate the flag. Apply is a separate action.
              </p>
            )}
          </div>
        )}
      </ConfirmDialog>
    </Card>
  );
}
