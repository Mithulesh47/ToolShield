import type { LucideIcon } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { EMPTY_VALUE } from '@/utils/format';

export function MetricCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = 'default',
}: {
  label: string;
  value: string | number | null | undefined;
  hint?: string;
  icon?: LucideIcon;
  tone?: 'default' | 'primary' | 'warning' | 'danger' | 'success';
}) {
  const toneStyles = {
    default: 'text-foreground',
    primary: 'text-primary',
    warning: 'text-amber-700',
    danger: 'text-red-700',
    success: 'text-emerald-700',
  } as const;

  return (
    <Card className="p-4">
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs font-medium text-muted-foreground">{label}</p>
        {Icon && <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />}
      </div>
      <p className={`tabular mt-2 text-2xl font-semibold tracking-tight ${toneStyles[tone]}`}>
        {value === null || value === undefined || value === '' ? EMPTY_VALUE : value}
      </p>
      {hint && <p className="mt-1 text-[11px] text-muted-foreground">{hint}</p>}
    </Card>
  );
}
