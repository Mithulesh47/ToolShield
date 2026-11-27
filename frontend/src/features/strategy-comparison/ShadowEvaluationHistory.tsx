import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { StatusBadge } from '@/components/common/StatusBadge';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatDateTime } from '@/utils/format';
import type { ShadowEvaluation } from '@/types/api';
import { SHADOW_LABEL } from './ShadowEvaluationResult';

export function ShadowEvaluationHistory({
  evaluations,
  selectedId,
  loading = false,
  error,
  onSelect,
  onRetry,
}: {
  evaluations: ShadowEvaluation[] | undefined;
  selectedId: string | null;
  loading?: boolean;
  error?: unknown;
  onSelect: (id: string) => void;
  onRetry?: () => void;
}) {
  return (
    <Card data-testid="shadow-evaluation-history-card">
      <CardHeader className="flex-row flex-wrap items-center justify-between space-y-0">
        <CardTitle>Previous shadow evaluations</CardTitle>
        <Badge variant="warning">{SHADOW_LABEL}</Badge>
      </CardHeader>
      <CardContent>
        {loading ? (
          <LoadingState label="Loading shadow evaluation history…" />
        ) : error ? (
          <ErrorState error={error} onRetry={onRetry} label="Shadow evaluation history unavailable" />
        ) : !evaluations || evaluations.length === 0 ? (
          <EmptyState
            title="No previous shadow evaluations"
            description="Submitted evaluations appear here only after they are persisted in the dedicated shadow store."
          />
        ) : (
          <Table data-testid="shadow-evaluation-history">
            <TableHeader>
              <TableRow>
                <TableHead>Evaluation</TableHead>
                <TableHead>Submitted</TableHead>
                <TableHead>Proposal</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Decision</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {evaluations.map((item) => (
                <TableRow key={item.id} data-testid="shadow-history-row">
                  <TableCell className="font-mono text-[11px]">
                    {item.id === selectedId ? (
                      <Badge variant="info" className="font-mono">{item.id}</Badge>
                    ) : (
                      item.id
                    )}
                  </TableCell>
                  <TableCell className="text-xs">{formatDateTime(item.created_at)}</TableCell>
                  <TableCell className="font-mono text-[11px]">{item.tool}.{item.operation}</TableCell>
                  <TableCell><StatusBadge status={item.status} /></TableCell>
                  <TableCell className="text-right">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => onSelect(item.id)}
                      data-testid={`shadow-history-view-${item.id}`}
                    >
                      View
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}
