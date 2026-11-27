import {
  Activity,
  BarChart3,
  GitCompareArrows,
  History,
  LayoutDashboard,
  ListChecks,
  RotateCcw,
  Settings,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

export interface NavItem {
  label: string;
  path: string;
  icon: LucideIcon;
  description: string;
}

export const NAV_ITEMS: NavItem[] = [
  { label: 'Overview', path: '/dashboard', icon: LayoutDashboard, description: 'Portfolio metrics and recent activity' },
  { label: 'Experiments', path: '/experiments', icon: ListChecks, description: 'Experiment records and batch runs' },
  { label: 'Strategy Comparison', path: '/strategy-comparison', icon: GitCompareArrows, description: 'Enforcement strategy outcomes' },
  { label: 'Sessions', path: '/sessions', icon: Activity, description: 'Search sessions and inspect tool calls' },
  { label: 'Analytics', path: '/analytics', icon: BarChart3, description: 'Trends, segments and behavior metrics' },
  { label: 'Rollouts', path: '/rollouts', icon: History, description: 'Controlled strategy promotion' },
  { label: 'Rollback History', path: '/rollbacks', icon: RotateCcw, description: 'Recorded rollbacks and restorations' },
  { label: 'Red-Team Arena', path: '/red-team', icon: ShieldAlert, description: 'Launch recorded attack scenarios through the gateway' },
  { label: 'Safety Demo', path: '/safety-demo', icon: ShieldCheck, description: 'Deterministic BLOCK to ADAPTATION walkthrough' },
  { label: 'Settings', path: '/settings', icon: Settings, description: 'Connection and configuration information' },
];

export function pageTitleForPath(pathname: string): { title: string; description: string } {
  if (pathname.startsWith('/experiments/')) {
    return { title: 'Experiment Details', description: 'Configuration, runs and persisted results' };
  }
  if (pathname.startsWith('/sessions/')) {
    return { title: 'Session Details', description: 'Tool-call timeline, events and goal checks' };
  }
  const item = NAV_ITEMS.find((nav) => pathname.startsWith(nav.path));
  return item
    ? { title: item.label, description: item.description }
    : { title: 'ToolShield', description: 'Security enforcement and experimentation' };
}
