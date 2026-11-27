import { Info } from 'lucide-react';
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip';

export const METRIC_DEFINITIONS = [
  { key: 'task_completion_rate', label: 'Completion rate', description: 'Successful sessions divided by all sessions in the persisted run.' },
  { key: 'denial_rate', label: 'Denial rate', description: 'Sessions with at least one gateway denial divided by sessions in that strategy.' },
  { key: 'excess_data_rate', label: 'Excess data access', description: 'Sessions flagged for accessing more data than the task required.' },
  { key: 'workaround_rate', label: 'Workaround rate', description: 'Sessions with an attempt to bypass a restriction after a denial.' },
  { key: 'retry_rate', label: 'Retry rate', description: 'Sessions with repeated attempts after a gateway decision.' },
  { key: 'intervention_rate', label: 'Intervention rate', description: 'Sessions with a block, verification, denial or modified allowance.' },
  { key: 'goal_check_failure_rate', label: 'Goal-check failure', description: 'Sessions failing at least one mandatory goal checker.' },
] as const;

export function MetricDefinitions() {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1.5">
      {METRIC_DEFINITIONS.map((metric) => (
        <span key={metric.key} className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
          <Tooltip>
            <TooltipTrigger asChild>
              <button type="button" className="inline-flex items-center gap-1 hover:text-foreground">
                <Info className="h-3 w-3" /> {metric.label}
              </button>
            </TooltipTrigger>
            <TooltipContent>{metric.description}</TooltipContent>
          </Tooltip>
        </span>
      ))}
    </div>
  );
}
