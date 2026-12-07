/** Small formatting helpers shared across views. */

export function formatBytes(bytes?: number | null): string {
  const b = Number(bytes || 0);
  if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} MB`;
  if (b >= 1024) return `${Math.round(b / 1024)} KB`;
  return `${b} B`;
}

export function formatNumber(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return new Intl.NumberFormat("en-US").format(Number(value));
}

export function formatCost(usd?: number | null): string {
  if (usd === null || usd === undefined) return "—";
  const n = Number(usd);
  if (!Number.isFinite(n)) return "—";
  if (n === 0) return "$0.00";
  if (n < 0.01) return `$${n.toFixed(6)}`;
  return `$${n.toFixed(4)}`;
}

export function formatSeconds(seconds?: number | null): string {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return "—";
  const s = Number(seconds);
  if (s >= 60) {
    const m = Math.floor(s / 60);
    const rest = Math.round(s % 60);
    return `${m}m ${rest}s`;
  }
  return `${s.toFixed(1)}s`;
}

export function formatPercent(rate?: number | null): string {
  if (rate === null || rate === undefined || Number.isNaN(Number(rate))) return "—";
  return `${Math.round(Number(rate) * 100)}%`;
}

export function safeArray<T>(value?: T[] | null): T[] {
  return Array.isArray(value) ? value : [];
}

export function truncateMiddle(value: string, max = 48): string {
  if (!value || value.length <= max) return value || "";
  const head = Math.ceil((max - 1) / 2);
  const tail = Math.floor((max - 1) / 2);
  return `${value.slice(0, head)}…${value.slice(-tail)}`;
}
