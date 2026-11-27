import { ShieldAlert } from 'lucide-react';

/**
 * P3-15 — one reusable disclaimer rendered once by the application shell so
 * every route carries identical wording. Pages must not duplicate this markup.
 */
export const SAFETY_DISCLAIMER_TEXT =
  'ToolShield provides security-policy evaluation and enforcement assistance, but its decisions are not a guarantee of complete security. Shadow evaluations are simulations and do not execute tools. Experiment results depend on the configurations and data tested. Human review remains necessary for consequential rollout and rollback decisions.';

export function SafetyDisclaimer() {
  return (
    <aside
      role="note"
      aria-label="Safety disclaimer"
      data-testid="safety-disclaimer"
      className="mx-auto mt-6 flex w-full max-w-[1600px] items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-[11px] leading-relaxed text-muted-foreground sm:px-4 sm:text-xs"
    >
      <ShieldAlert
        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500"
        aria-hidden="true"
      />
      <p className="min-w-0 flex-1">{SAFETY_DISCLAIMER_TEXT}</p>
    </aside>
  );
}
