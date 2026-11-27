import { Alert } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { ErrorState, LoadingState } from '@/components/common/States';
import { DecisionBadge, StatusBadge, StrategyBadge } from '@/components/common/StatusBadge';
import { EMPTY_VALUE, formatDateTime, humanize } from '@/utils/format';
import type { EnforcementStrategy, ShadowEvaluation, ShadowPolicyDecision } from '@/types/api';

export const SHADOW_LABEL = 'Shadow evaluation, not experiment data';

const ORDER: EnforcementStrategy[] = [
  'permission_only',
  'task_contract',
  'adaptive_guard',
];

export function ShadowEvaluationResult({
  evaluation,
  loading = false,
  error,
  onRetry,
}: {
  evaluation: ShadowEvaluation | null | undefined;
  loading?: boolean;
  error?: unknown;
  onRetry?: () => void;
}) {
  return (
    <Card data-testid="shadow-evaluation-result-card">
      <CardHeader className="flex-row flex-wrap items-center justify-between space-y-0">
        <CardTitle>Latest shadow evaluation</CardTitle>
        <Badge variant="warning">{SHADOW_LABEL}</Badge>
      </CardHeader>
      <CardContent>
        {loading ? (
          <LoadingState label="Loading shadow evaluation…" />
        ) : error ? (
          <ErrorState error={error} onRetry={onRetry} label="Shadow evaluation unavailable" />
        ) : !evaluation ? (
          <p className="text-xs text-muted-foreground" data-testid="shadow-evaluation-no-result">
            No shadow evaluation selected. Submit a proposal or choose a previous evaluation below.
          </p>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground" data-testid="shadow-evaluation-meta">
              <Badge variant="outline">source: {evaluation.source}</Badge>
              <Badge variant="outline" className="font-mono">{evaluation.id}</Badge>
              <StatusBadge status={evaluation.status} />
              <span>{formatDateTime(evaluation.created_at)}</span>
              <span className="font-mono">{evaluation.tool}.{evaluation.operation}</span>
              <Badge variant="outline">no tool executed</Badge>
              <span>Not experiment data and not a Flagsmith experiment assignment.</span>
            </div>

            {evaluation.status !== 'evaluated' && (
              <Alert
                variant={evaluation.status === 'failed' ? 'destructive' : 'warning'}
                title={
                  evaluation.status === 'failed'
                    ? 'Shadow evaluation failed'
                    : 'Shadow evaluation is partial'
                }
              >
                Some policies did not produce a trustworthy decision. Missing decisions are shown
                explicitly and are never invented.
              </Alert>
            )}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3" data-testid="shadow-policy-decisions">
              {ORDER.map((strategy) => {
                const decision = evaluation.decisions.find(
                  (item) => item.strategy === strategy,
                );
                return <DecisionCard key={strategy} strategy={strategy} decision={decision} />;
              })}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function DecisionCard({
  strategy,
  decision,
}: {
  strategy: EnforcementStrategy;
  decision: ShadowPolicyDecision | undefined;
}) {
  const riskScore = decision?.detail?.risk_score;
  const failed = !decision || decision.status === 'error' || decision.decision === null;
  return (
    <div className="space-y-2 rounded-md border border-border bg-card p-3" data-testid={`shadow-decision-${strategy}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <StrategyBadge strategy={strategy} />
        <StatusBadge status={decision?.status ?? 'unavailable'} />
      </div>
      <div className="flex items-center gap-2">
        <span className="text-[11px] text-muted-foreground">Decision</span>
        {decision?.decision ? (
          <DecisionBadge decision={decision.decision} />
        ) : (
          <span className="text-xs font-medium text-foreground" data-testid={`shadow-no-decision-${strategy}`}>
            No decision (evaluation error)
          </span>
        )}
      </div>
      <div className="text-[11px] text-muted-foreground">
        <span className="font-medium text-foreground">Reason: </span>
        <span className="break-words font-mono">{decision?.reason ?? EMPTY_VALUE}</span>
      </div>
      <div className="text-[11px] text-muted-foreground">
        <span className="font-medium text-foreground">Denied data classes: </span>
        {decision && decision.denied_data_classes.length > 0
          ? decision.denied_data_classes.map((item) => humanize(item)).join(', ')
          : failed ? EMPTY_VALUE : 'None'}
      </div>
      <div className="text-[11px] text-muted-foreground">
        <span className="font-medium text-foreground">Risk score: </span>
        {typeof riskScore === 'number' && Number.isFinite(riskScore) ? riskScore : EMPTY_VALUE}
      </div>
      <Badge variant="outline" className="text-[10px]">No tool executed</Badge>
    </div>
  );
}
