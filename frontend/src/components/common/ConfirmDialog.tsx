import { useEffect, useState, type ReactNode } from 'react';
import { AlertTriangle } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Alert } from '@/components/ui/alert';

interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  confirmLabel?: string;
  destructive?: boolean;
  /** When set, the operator must type this exact value before confirming. */
  confirmationText?: string;
  actor?: string;
  onActorChange?: (value: string) => void;
  reason?: string;
  onReasonChange?: (value: string) => void;
  pending?: boolean;
  error?: string | null;
  children?: ReactNode;
  onConfirm: () => void;
}

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = 'Confirm',
  destructive = false,
  confirmationText,
  actor,
  onActorChange,
  reason,
  onReasonChange,
  pending = false,
  error,
  children,
  onConfirm,
}: ConfirmDialogProps) {
  const [typed, setTyped] = useState('');
  useEffect(() => {
    if (open) setTyped('');
  }, [open]);

  const actorOk = !onActorChange || Boolean(actor?.trim());
  const typedOk = !confirmationText || typed.trim() === confirmationText;
  const canConfirm = actorOk && typedOk && !pending;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby="confirm-description">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {destructive && <AlertTriangle className="h-4 w-4 text-destructive" />}
            {title}
          </DialogTitle>
          <DialogDescription id="confirm-description">{description}</DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          {children}
          {onActorChange && (
            <div className="space-y-1.5">
              <Label htmlFor="confirm-actor">Operator identity</Label>
              <Input
                id="confirm-actor"
                value={actor ?? ''}
                onChange={(event) => onActorChange(event.target.value)}
                placeholder="e.g. security-operator"
                autoComplete="off"
              />
              <p className="text-[11px] text-muted-foreground">
                Recorded in the backend audit trail. The API has no authentication.
              </p>
            </div>
          )}
          {onReasonChange && (
            <div className="space-y-1.5">
              <Label htmlFor="confirm-reason">Reason</Label>
              <Input
                id="confirm-reason"
                value={reason ?? ''}
                onChange={(event) => onReasonChange(event.target.value)}
                placeholder="Why is this change being made?"
              />
            </div>
          )}
          {confirmationText && (
            <div className="space-y-1.5">
              <Label htmlFor="confirm-typed">
                Type <span className="font-mono">{confirmationText}</span> to confirm
              </Label>
              <Input
                id="confirm-typed"
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
                autoComplete="off"
              />
            </div>
          )}
          {error && <Alert variant="destructive">{error}</Alert>}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={pending}>
            Cancel
          </Button>
          <Button
            variant={destructive ? 'destructive' : 'default'}
            onClick={onConfirm}
            disabled={!canConfirm}
          >
            {pending ? 'Applying…' : confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
