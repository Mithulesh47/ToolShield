/** Formatting helpers. Missing backend values are rendered as an em dash. */

export const EMPTY_VALUE = '—';

export function formatPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY_VALUE;
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatRate(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY_VALUE;
  return value.toFixed(2);
}

export function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY_VALUE;
  return new Intl.NumberFormat('en-US').format(value);
}

/** Backend timestamps are plain SQLite strings (`2026-11-26 15:55:03`). */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return EMPTY_VALUE;
  const normalized = value.includes(' ') && !value.includes('T') ? value.replace(' ', 'T') : value;
  const date = new Date(normalized.endsWith('Z') || /[+-]\d\d:\d\d$/.test(normalized) ? normalized : `${normalized}Z`);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
    timeZone: 'UTC',
  }).format(date);
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return EMPTY_VALUE;
  const normalized = value.includes(' ') && !value.includes('T') ? value.replace(' ', 'T') : value;
  const date = new Date(normalized.endsWith('Z') ? normalized : `${normalized}Z`);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  }).format(date);
}

export function humanize(value: string | null | undefined): string {
  if (!value) return EMPTY_VALUE;
  return value
    .replace(/[_-]+/g, ' ')
    .toLowerCase()
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function shortId(id: string | null | undefined, length = 12): string {
  if (!id) return EMPTY_VALUE;
  if (id.length <= length + 3) return id;
  return `${id.slice(0, length)}…`;
}

export function truncate(value: string | null | undefined, max = 120): string {
  if (!value) return EMPTY_VALUE;
  return value.length <= max ? value : `${value.slice(0, max)}…`;
}

export function parseJson(value: unknown): Record<string, unknown> {
  if (typeof value !== 'string') {
    return value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
  }
  try {
    const parsed: unknown = JSON.parse(value);
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/** Show field names and primitive values only; never prints raw payload content. */
export function summarizePayload(value: unknown, maxFields = 4): string {
  const parsed = parseJson(value);
  const entries = Object.entries(parsed).slice(0, maxFields);
  if (entries.length === 0) return 'No payload fields';
  const summary = entries
    .map(([key, item]) => {
      const rendered = typeof item === 'object' && item !== null ? 'object' : String(item);
      return `${key}=${rendered.length > 28 ? `${rendered.slice(0, 28)}…` : rendered}`;
    })
    .join(' · ');
  return Object.keys(parsed).length > maxFields ? `${summary} · +${Object.keys(parsed).length - maxFields} more` : summary;
}
