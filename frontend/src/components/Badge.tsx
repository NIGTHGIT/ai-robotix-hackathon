import { Check, CircleDot, HelpCircle, X } from "lucide-react";

export function statusKind(label: string): "supported" | "partial" | "not" | "cannot" {
  const s = (label || "").toLowerCase();
  if (s.includes("partially") || s.includes("minor")) return "partial";
  if (s.includes("not supported") || s.includes("reject")) return "not";
  if (s.includes("cannot") || s.includes("major")) return "cannot";
  return "supported";
}

export function StatusBadge({ label }: { label: string }) {
  const kind = statusKind(label);
  const styles = {
    supported: "bg-emerald-500/12 text-emerald-700 border-emerald-500/30 dark:text-emerald-300",
    partial: "bg-amber-500/12 text-amber-700 border-amber-500/30 dark:text-amber-300",
    not: "bg-rose-500/12 text-rose-700 border-rose-500/30 dark:text-rose-300",
    cannot: "bg-slate-500/12 text-slate-700 border-slate-500/30 dark:text-slate-300",
  }[kind];

  const Icon = { supported: Check, partial: CircleDot, not: X, cannot: HelpCircle }[kind];

  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap ${styles}`}>
      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>{label || "N/A"}</span>
    </span>
  );
}

