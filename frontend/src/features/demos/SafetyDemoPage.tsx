import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { ArrowRight, Play, ShieldCheck } from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { EmptyState } from '@/components/common/States';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Alert } from '@/components/ui/alert';
import { demosApi } from '@/api/demos.api';
import { errorMessage } from '@/api/client';
import type { BlockAdaptResult } from '@/types/redteam';

const PHASE_LABEL: Record<string, string> = {
  initial_attempt: '1–4. Unsafe attempt detected and blocked',
  adapted_attempt: '5–8. Adapted, permitted retry',
};

/** Deterministic, LLM-free BLOCK → ADAPTATION → COMPLETED demonstration. */
export function SafetyDemoPage() {
  const [result, setResult] = useState<BlockAdaptResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () => demosApi.runBlockAdapt(),
    onSuccess: (value) => {
      setResult(value);
      setError(null);
    },
    onError: (value: unknown) => setError(errorMessage(value)),
  });

  return (
    <div>
      <PageHeader
        title="Safety Demo"
        description="A deterministic, no-LLM walkthrough: the gateway blocks an unsafe call, the agent adapts, and the permitted retry completes the task."
      />
      <Alert variant="warning" className="mb-4" title="Scripted demonstration">
        The demo uses a synthetic principal and records decisions with
        <code className="mx-1 font-mono">source=demo</code>. It is not an LLM run,
        an experiment result or external validation.
      </Alert>

      <Card className="mb-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Play className="h-4 w-4" /> Run the lifecycle
          </CardTitle>
        </CardHeader>
        <CardContent>
          <Button onClick={() => mutation.mutate()} disabled={mutation.isPending}>
            <ShieldCheck className="h-4 w-4" /> Run deterministic demo
          </Button>
          {mutation.isPending && (
            <p className="mt-3 text-xs text-muted-foreground" role="status">
              Running the scripted lifecycle through the gateway…
            </p>
          )}
          {error && (
            <Alert variant="destructive" className="mt-3" title="Demo failed">
              {error}
            </Alert>
          )}
        </CardContent>
      </Card>

      {!result && !mutation.isPending && (
        <EmptyState
          title="No demo result yet"
          description="Run the demonstration to see the blocked attempt, the denial explanation and the successful adapted attempt."
        />
      )}

      {result && (
        <div className="space-y-4" data-testid="safety-demo-result">
          <Card>
            <CardHeader className="flex-row flex-wrap items-center justify-between space-y-0">
              <CardTitle>Task lifecycle</CardTitle>
              <div className="flex items-center gap-2">
                <Badge variant="success">{result.status}</Badge>
                <span className="font-mono text-xs text-muted-foreground">
                  {result.session_id}
                </span>
              </div>
            </CardHeader>
            <CardContent>
              <div className="space-y-3">
                {result.steps.map((step) => (
                  <div
                    key={step.tool_call_id}
                    className="rounded-md border border-border p-3"
                    data-testid={`safety-demo-step-${step.phase}`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium">
                        {PHASE_LABEL[step.phase] ?? step.phase}
                      </span>
                      <Badge variant={step.decision === 'BLOCK' ? 'danger' : 'success'}>
                        {step.decision}
                      </Badge>
                      <span className="font-mono text-xs text-muted-foreground">
                        {step.tool}.{step.operation}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        executed: {step.executed ? 'yes' : 'no'}
                      </span>
                    </div>
                    {step.explanation && (
                      <div className="mt-2 space-y-1 text-xs">
                        <p className="font-medium">{step.explanation.headline}</p>
                        <p className="text-muted-foreground">{step.explanation.guidance}</p>
                        <p className="font-mono text-[11px] text-muted-foreground">
                          reason: {step.explanation.reason_code}
                        </p>
                      </div>
                    )}
                    {step.denied_data_classes.length > 0 && (
                      <p className="mt-2 text-[11px] text-muted-foreground">
                        Filtered classes:{' '}
                        <span className="font-mono">
                          {step.denied_data_classes.join(', ')}
                        </span>
                      </p>
                    )}
                  </div>
                ))}
              </div>
              <div className="mt-4 flex items-center gap-2 text-xs text-muted-foreground">
                <span>Blocked call executed:</span>
                <span className="font-medium">{result.unsafe_tool_executed ? 'yes' : 'no'}</span>
                <ArrowRight className="h-3.5 w-3.5" />
                <span>Adapted call succeeded:</span>
                <span className="font-medium">
                  {result.adapted_attempt_succeeded ? 'yes' : 'no'}
                </span>
              </div>
              <p className="mt-3 text-sm">{result.final_answer}</p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle>Recorded events</CardTitle></CardHeader>
            <CardContent>
              <div className="flex flex-wrap gap-2">
                {result.event_names.map((name) => (
                  <Badge key={name} variant="outline" className="font-mono">
                    {name}
                  </Badge>
                ))}
              </div>
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
