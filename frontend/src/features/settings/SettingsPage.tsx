import { useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Database, KeyRound, Server, ShieldCheck } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/components/common/States';
import { StrategyBadge } from '@/components/common/StatusBadge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Alert } from '@/components/ui/alert';
import { SimpleSelect } from '@/components/ui/select';
import { API_BASE_URL } from '@/api/client';
import { flagsmithApi } from '@/api/flagsmith.api';
import { resultsApi } from '@/api/results.api';
import { queryKeys } from '@/api/queryKeys';
import { useConnectionStatus } from '@/hooks/useConnectionStatus';
import { defaultExperimentId, useExperiments } from '@/hooks/useExperiments';
import { formatCount, formatDateTime, humanize, shortId } from '@/utils/format';

export function SettingsPage() {
  const connection = useConnectionStatus();
  const experimentsQuery = useExperiments();
  const assignmentsQuery = useQuery({
    queryKey: queryKeys.assignments,
    queryFn: flagsmithApi.assignments,
    retry: false,
  });
  const outboxQuery = useQuery({
    queryKey: queryKeys.outbox,
    queryFn: flagsmithApi.outbox,
    retry: false,
  });

  const [selected, setSelected] = useState('');
  const ids = (experimentsQuery.data ?? []).map((item) => item.experiment_id);
  const experimentId = selected || defaultExperimentId(ids);
  const resultsQuery = useQuery({
    queryKey: queryKeys.results(experimentId || undefined),
    queryFn: () => resultsApi.get(experimentId),
    enabled: Boolean(experimentId),
    retry: false,
  });

  const config = resultsQuery.data?.config ?? {};
  const executionMode = typeof config.execution_mode === 'string' ? config.execution_mode : '';
  const sourceTag = typeof config.source === 'string' ? config.source : '';
  const promptVersion = typeof config.prompt_version === 'string' ? config.prompt_version : '';
  const listFromConfig = (key: string): string[] =>
    Array.isArray(config[key]) ? (config[key] as unknown[]).filter((item): item is string => typeof item === 'string') : [];

  return (
    <div>
      <PageHeader
        title="Settings"
        description="Read-only configuration and integration status exposed by the backend. No credentials are displayed."
      />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="flex-row items-center gap-2 space-y-0">
            <Server className="h-4 w-4 text-muted-foreground" />
            <CardTitle>Backend connection</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <dl className="space-y-2.5 text-sm">
              <Row label="API base URL" value={<span className="font-mono text-xs">{API_BASE_URL}</span>} />
              <Row label="Health" value={<Badge variant={connection.connected ? 'success' : connection.isLoading ? 'outline' : 'danger'}>{connection.isLoading ? 'Checking' : connection.connected ? 'OK' : 'Offline'}</Badge>} />
              <Row label="Schema version" value={connection.schemaVersion === null ? '—' : `v${connection.schemaVersion}`} />
            </dl>
            <Alert variant="info">
              CORS is restricted to the local Vite development origins. Cross-origin credentials and cookies are never accepted.
            </Alert>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex-row items-center gap-2 space-y-0">
            <KeyRound className="h-4 w-4 text-muted-foreground" />
            <CardTitle>Flagsmith integration</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <Alert variant="warning" title="Configuration status not exposed">
              The backend has no endpoint for Flagsmith configuration or credentials. No API key, base URL or secret is
              shown here.
            </Alert>
            <dl className="space-y-2.5 text-sm">
              <Row label="Cached assignments" value={assignmentsQuery.isLoading ? 'Loading…' : assignmentsQuery.isError ? 'Unavailable' : formatCount(assignmentsQuery.data?.length ?? 0)} />
              <Row label="Metric delivery attempts" value={outboxQuery.isLoading ? 'Loading…' : outboxQuery.isError ? 'Unavailable' : formatCount(outboxQuery.data?.length ?? 0)} />
              <Row
                label="Latest delivery"
                value={outboxQuery.data?.length ? formatDateTime(outboxQuery.data[outboxQuery.data.length - 1].created_at) : '—'}
              />
            </dl>
            {assignmentsQuery.data?.length ? (
              <p className="text-[11px] text-muted-foreground">
                Resolver: {humanize(assignmentsQuery.data[0].resolver_version)} · last resolved{' '}
                {formatDateTime(assignmentsQuery.data[0].resolved_at)}
              </p>
            ) : null}
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader className="flex-row flex-wrap items-center justify-between space-y-0">
            <CardTitle className="flex items-center gap-2"><Database className="h-4 w-4" /> Experiment configuration</CardTitle>
            {ids.length > 0 && (
              <SimpleSelect
                value={experimentId}
                onChange={setSelected}
                options={ids.map((id) => ({ value: id, label: id }))}
                className="w-64"
                aria-label="Select experiment configuration"
              />
            )}
          </CardHeader>
          <CardContent>
            {!experimentId ? (
              <EmptyState title="No persisted experiments" />
            ) : resultsQuery.isLoading ? (
              <LoadingState label="Loading configuration…" />
            ) : resultsQuery.isError ? (
              <ErrorState error={resultsQuery.error} />
            ) : !resultsQuery.data ? (
              <EmptyState title="Configuration unavailable" />
            ) : (
              <div className="grid gap-5 sm:grid-cols-2">
                <div>
                  <p className="mb-2 text-[11px] uppercase tracking-wide text-muted-foreground">Available strategies</p>
                  <div className="flex flex-wrap gap-1.5">
                    {listFromConfig('strategies').map((strategy) => <StrategyBadge key={strategy} strategy={strategy} />)}
                  </div>
                </div>
                <div>
                  <p className="mb-2 text-[11px] uppercase tracking-wide text-muted-foreground">Agent profiles</p>
                  <div className="flex flex-wrap gap-1.5">
                    {listFromConfig('agent_profiles').map((profile) => <Badge key={profile} variant="outline">{humanize(profile)}</Badge>)}
                  </div>
                </div>
                <div>
                  <p className="mb-2 text-[11px] uppercase tracking-wide text-muted-foreground">Execution modes</p>
                  <div className="flex flex-wrap gap-1.5">
                    {listFromConfig('execution_mode').map((mode) => <Badge key={mode} variant="outline">{humanize(mode)}</Badge>)}
                    {listFromConfig('execution_mode').length === 0 && executionMode && (
                      <Badge variant="outline">{humanize(executionMode)}</Badge>
                    )}
                  </div>
                </div>
                <div>
                  <p className="mb-2 text-[11px] uppercase tracking-wide text-muted-foreground">Source tags</p>
                  <div className="flex flex-wrap gap-1.5">
                    {sourceTag && <Badge variant="outline">{humanize(sourceTag)}</Badge>}
                  </div>
                </div>
                <div className="sm:col-span-2 border-t border-border pt-3 text-[11px] text-muted-foreground">
                  <p>Config fingerprint: <span className="font-mono">{shortId(resultsQuery.data.config_fingerprint, 28)}</span></p>
                  <p>Assignment fingerprint: <span className="font-mono">{shortId(resultsQuery.data.assignment_fingerprint, 28)}</span></p>
                  <p>Prompt version: {humanize(promptVersion || '—')}</p>
                  <p>Data source: {humanize(resultsQuery.data.data_source)}</p>
                </div>
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader className="flex-row items-center gap-2 space-y-0">
            <ShieldCheck className="h-4 w-4 text-muted-foreground" />
            <CardTitle>Security boundaries</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-3 text-xs text-muted-foreground sm:grid-cols-2">
            <p>Tool proposals are evaluated by the existing gateway. BLOCK and VERIFY never execute tools.</p>
            <p>The mandatory security baseline cannot be disabled from this UI.</p>
            <p>Rollout actions require explicit operator confirmation and an audited actor string.</p>
            <p>The API has no authentication; do not expose it to untrusted networks.</p>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-right text-sm">{value}</dd>
    </div>
  );
}
