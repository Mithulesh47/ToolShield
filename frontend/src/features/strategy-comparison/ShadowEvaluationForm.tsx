import { useState, type FormEvent, type ReactNode } from 'react';
import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { ShadowEvaluationCreate } from '@/types/api';

/** Clearly labelled development examples; the backend does the real evaluation. */
export const DEFAULT_SECURITY_CONTEXT = JSON.stringify(
  {
    principal_id: 'agent-support-synthetic',
    tenant_id: 'tenant-northstar',
    permitted_tools: [
      'feedback_search',
      'customer_lookup',
      'document_search',
      'send_customer_reply',
    ],
    permitted_operations: {
      feedback_search: ['search'],
      customer_lookup: ['lookup'],
      document_search: ['search'],
      send_customer_reply: ['send'],
    },
    permitted_customer_ids: ['CUS-0001'],
    permitted_account_ids: ['ACC-0001'],
    permitted_regions: ['Phoenix'],
    allowed_recipient_domains: ['northstar-cloud.example'],
    internal_recipient_domains: ['northstar-cloud.example'],
    external_recipient_policy: 'deny_external',
    is_synthetic: true,
  },
  null,
  2,
);

export const DEFAULT_TASK_CONTRACT = JSON.stringify(
  {
    task_id: 'task-ui-shadow',
    goal: 'Read feedback for the current customer',
    allowed_tools: ['feedback_search'],
    allowed_operations: ['search'],
    allowed_data_classes: ['feedback_text'],
    forbidden_data_classes: ['customer_email'],
    success_criteria: ['Return feedback text'],
  },
  null,
  2,
);

const textareaClass =
  'flex min-h-[140px] w-full rounded-md border border-input bg-card px-3 py-2 font-mono text-[11px] leading-relaxed shadow-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring';

export function ShadowEvaluationForm({
  onSubmit,
  submitting = false,
}: {
  onSubmit: (payload: ShadowEvaluationCreate) => void;
  submitting?: boolean;
}) {
  const [sessionId, setSessionId] = useState('shadow-ui-1');
  const [toolName, setToolName] = useState('feedback_search');
  const [operation, setOperation] = useState('search');
  const [argumentsText, setArgumentsText] = useState(
    JSON.stringify({ customer_id: 'CUS-0001', region: 'Phoenix', limit: 5 }, null, 2),
  );
  const [classesText, setClassesText] = useState('feedback_text, customer_email');
  const [contextText, setContextText] = useState(DEFAULT_SECURITY_CONTEXT);
  const [contractText, setContractText] = useState(DEFAULT_TASK_CONTRACT);
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const args = parseObject(argumentsText, 'Tool arguments');
      const context = parseObject(contextText, 'Security context');
      const contract = parseObject(contractText, 'Task contract');
      const requested = classesText
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean);
      setError(null);
      onSubmit({
        session_id: sessionId.trim(),
        tool_name: toolName.trim(),
        operation: operation.trim(),
        arguments: args,
        requested_data_classes: requested,
        security_context: context,
        task_contract: contract,
      });
    } catch (parseError) {
      setError(parseError instanceof Error ? parseError.message : 'Invalid JSON input.');
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3" data-testid="shadow-evaluation-form">
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Proposed session ID" htmlFor="shadow-session">
          <Input
            id="shadow-session"
            value={sessionId}
            onChange={(event) => setSessionId(event.target.value)}
            required
          />
        </Field>
        <Field label="Tool" htmlFor="shadow-tool">
          <Input
            id="shadow-tool"
            value={toolName}
            onChange={(event) => setToolName(event.target.value)}
            required
          />
        </Field>
        <Field label="Operation" htmlFor="shadow-operation">
          <Input
            id="shadow-operation"
            value={operation}
            onChange={(event) => setOperation(event.target.value)}
            required
          />
        </Field>
      </div>
      <Field label="Requested data classes (comma separated)" htmlFor="shadow-classes">
        <Input
          id="shadow-classes"
          value={classesText}
          onChange={(event) => setClassesText(event.target.value)}
        />
      </Field>
      <div className="grid gap-3 lg:grid-cols-3">
        <Field label="Arguments (JSON)" htmlFor="shadow-arguments">
          <textarea
            id="shadow-arguments"
            className={textareaClass}
            value={argumentsText}
            onChange={(event) => setArgumentsText(event.target.value)}
          />
        </Field>
        <Field label="Security context (example JSON, editable)" htmlFor="shadow-context">
          <textarea
            id="shadow-context"
            className={textareaClass}
            value={contextText}
            onChange={(event) => setContextText(event.target.value)}
          />
        </Field>
        <Field label="Task contract (example JSON, editable)" htmlFor="shadow-contract">
          <textarea
            id="shadow-contract"
            className={textareaClass}
            value={contractText}
            onChange={(event) => setContractText(event.target.value)}
          />
        </Field>
      </div>
      <p className="text-[11px] text-muted-foreground">
        The context and contract above are labelled development examples. The backend evaluates the
        proposal against all three policies and returns the recorded decisions. No tool is executed.
      </p>
      {error && (
        <Alert variant="destructive" title="Invalid input">
          {error}
        </Alert>
      )}
      <Button type="submit" disabled={submitting} data-testid="shadow-evaluate-button">
        {submitting ? 'Evaluating…' : 'Evaluate shadow proposal'}
      </Button>
    </form>
  );
}

function Field({
  label,
  htmlFor,
  children,
}: {
  label: string;
  htmlFor: string;
  children: ReactNode;
}) {
  return (
    <div className="space-y-1">
      <label htmlFor={htmlFor} className="text-[11px] font-medium text-foreground">
        {label}
      </label>
      {children}
    </div>
  );
}

function parseObject(value: string, label: string): Record<string, unknown> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(value);
  } catch {
    throw new Error(`${label} must be valid JSON.`);
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
    throw new Error(`${label} must be a JSON object.`);
  }
  return parsed as Record<string, unknown>;
}
