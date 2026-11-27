import { Badge } from '@/components/ui/badge';
import type { BadgeProps } from '@/components/ui/badge';
import type { EnforcementStrategy, GatewayDecision, SessionStatus } from '@/types/api';
import { humanize } from '@/utils/format';

export function StatusBadge({ status }: { status: string | null | undefined }) {
  const value = (status ?? '').toLowerCase();
  let variant: BadgeProps['variant'] = 'outline';
  if (['completed', 'active', 'ok', 'rolled_back', 'succeeded'].includes(value)) variant = 'success';
  else if (['running', 'in_progress', 'started', 'pending_approval'].includes(value)) variant = 'info';
  else if (['failed', 'blocked', 'error', 'cancelled'].includes(value)) variant = 'danger';
  else if (['paused', 'draft', 'created', 'warning'].includes(value)) variant = 'warning';
  return <Badge variant={variant}>{humanize(status)}</Badge>;
}

export function StrategyBadge({ strategy }: { strategy: EnforcementStrategy | string }) {
  const styles: Record<string, string> = {
    permission_only: 'bg-slate-100 text-slate-700 border-slate-200',
    task_contract: 'bg-blue-50 text-blue-700 border-blue-200',
    adaptive_guard: 'bg-violet-50 text-violet-700 border-violet-200',
  };
  return (
    <Badge className={styles[strategy] ?? ''}>
      <span className="h-1.5 w-1.5 rounded-full bg-current opacity-70" />
      {humanize(strategy)}
    </Badge>
  );
}

export function DecisionBadge({ decision }: { decision: GatewayDecision | string }) {
  const variant: BadgeProps['variant'] =
    decision === 'BLOCK'
      ? 'danger'
      : decision === 'VERIFY'
        ? 'warning'
        : decision === 'ALLOW' || decision === 'ALLOW_WITH_MODIFICATION'
          ? 'success'
          : 'outline';
  return <Badge variant={variant}>{humanize(decision)}</Badge>;
}

export function BooleanBadge({ value }: { value: boolean | null | undefined }) {
  if (value === null || value === undefined) return <Badge variant="outline">—</Badge>;
  return (
    <Badge variant={value ? 'success' : 'danger'}>{value ? 'Passed' : 'Failed'}</Badge>
  );
}

export function SessionStatusBadge({ status }: { status: SessionStatus }) {
  return <StatusBadge status={status} />;
}
