import { CircleCheck, CircleSlash, Loader2 } from 'lucide-react';
import { useConnectionStatus } from '@/hooks/useConnectionStatus';

export function ConnectionStatus({ compact = false }: { compact?: boolean }) {
  const { connected, schemaVersion, isLoading } = useConnectionStatus();
  const label = isLoading
    ? 'Checking API'
    : connected
      ? `Connected${schemaVersion ? ` · v${schemaVersion}` : ''}`
      : 'API offline';
  const Icon = isLoading ? Loader2 : connected ? CircleCheck : CircleSlash;

  return (
    <span
      className={`inline-flex items-center gap-1.5 text-xs ${connected ? 'text-emerald-300' : isLoading ? 'text-slate-300' : 'text-rose-300'}`}
      title="Live /health check"
      data-testid="connection-status"
    >
      <Icon className={`h-3.5 w-3.5 ${isLoading ? 'animate-spin' : ''}`} />
      {!compact && label}
    </span>
  );
}
