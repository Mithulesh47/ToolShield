import { useLocation } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { ChevronRight, Menu, RefreshCw, ShieldAlert } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { pageTitleForPath } from './navigation';
import { API_BASE_URL } from '@/api/client';

export function Header({ onOpenMobile }: { onOpenMobile: () => void }) {
  const location = useLocation();
  const queryClient = useQueryClient();
  const { title, description } = pageTitleForPath(location.pathname);
  const segments = location.pathname.split('/').filter(Boolean);

  return (
    <header className="sticky top-0 z-30 flex h-16 items-center gap-3 border-b border-border bg-card/95 px-4 backdrop-blur sm:px-6">
      <Button
        variant="ghost"
        size="icon"
        className="lg:hidden"
        onClick={onOpenMobile}
        aria-label="Open navigation menu"
      >
        <Menu className="h-5 w-5" />
      </Button>

      <div className="min-w-0 flex-1">
        <nav aria-label="Breadcrumb" className="flex items-center gap-1 text-[11px] text-muted-foreground">
          <span>ToolShield</span>
          {segments.map((segment, index) => (
            <span key={`${segment}-${index}`} className="flex items-center gap-1 truncate">
              <ChevronRight className="h-3 w-3 shrink-0" />
              <span className={index === segments.length - 1 ? 'font-medium text-foreground' : ''}>
                {segment.replace(/-/g, ' ')}
              </span>
            </span>
          ))}
        </nav>
        <div className="mt-0.5 flex items-baseline gap-2">
          <h2 className="truncate text-sm font-semibold">{title}</h2>
          <span className="hidden truncate text-xs text-muted-foreground md:inline">{description}</span>
        </div>
      </div>

      <div className="hidden items-center gap-2 xl:flex">
        <span className="rounded-md border border-border bg-muted/50 px-2 py-1 font-mono text-[10px] text-muted-foreground">
          {API_BASE_URL}
        </span>
      </div>
      <Button
        variant="outline"
        size="sm"
        onClick={() => void queryClient.invalidateQueries()}
        aria-label="Refresh all data"
        title="Refresh all data from the backend"
      >
        <RefreshCw className="h-3.5 w-3.5" />
        <span className="hidden sm:inline">Refresh</span>
      </Button>
      <div
        className="flex items-center gap-2 rounded-md border border-border bg-muted/40 px-2.5 py-1.5"
        title="Backend has no authentication; actions are audited by operator string."
      >
        <ShieldAlert className="h-3.5 w-3.5 text-muted-foreground" />
        <span className="hidden text-[11px] text-muted-foreground sm:inline">Operator console</span>
        <span className="text-[11px] font-medium">Unauthenticated</span>
      </div>
    </header>
  );
}
