import { AlertTriangle, Check, CircleDot, HelpCircle, X } from "lucide-react";
import { confidenceKey, recommendationKey, verdictKey, type TFunc } from "../i18n";

type Tone = "supported" | "partial" | "not" | "cannot" | "major";

/** Maps a verdict string to its semantic tone (also used by stacked bars). */
export function statusKind(label: string): "supported" | "partial" | "not" | "cannot" {
  const s = (label || "").toLowerCase();
  if (s.includes("partially")) return "partial";
  if (s.includes("not supported")) return "not";
  if (s.includes("cannot")) return "cannot";
  return "supported";
}

function recommendationKind(label: string): Tone {
  const s = (label || "").toLowerCase();
  if (s.includes("reject")) return "not";
  if (s.includes("major")) return "major";
  if (s.includes("minor")) return "partial";
  return "supported";
}

const TONE_STYLES: Record<Tone, string> = {
  supported: "bg-emerald-500/12 text-emerald-700 border-emerald-500/30 dark:text-emerald-300",
  partial: "bg-amber-500/12 text-amber-700 border-amber-500/30 dark:text-amber-300",
  not: "bg-rose-500/12 text-rose-700 border-rose-500/30 dark:text-rose-300",
  cannot: "bg-slate-500/12 text-slate-700 border-slate-500/30 dark:text-slate-300",
  major: "bg-orange-500/12 text-orange-700 border-orange-500/30 dark:text-orange-300",
};

const TONE_ICONS: Record<Tone, typeof Check> = {
  supported: Check,
  partial: CircleDot,
  not: X,
  cannot: HelpCircle,
  major: AlertTriangle,
};

export function StatusBadge({ label, t, kind = "auto" }: { label?: string | null; t?: TFunc; kind?: "verdict" | "recommendation" | "auto" }) {
  const raw = label || "";
  let tone: Tone;
  let display = raw;
  if (kind === "recommendation" || (kind === "auto" && recommendationKind(raw) !== "supported")) {
    tone = recommendationKind(raw);
    display = t ? t(recommendationKey(raw)) : raw;
  } else if (kind === "verdict" || (kind === "auto" && statusKind(raw) !== "supported")) {
    tone = statusKind(raw);
    display = t ? t(verdictKey(raw)) : raw;
  } else {
    tone = "supported";
    display = t ? t(verdictKey(raw)) : raw;
  }
  const Icon = TONE_ICONS[tone];

  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap ${TONE_STYLES[tone]}`}>
      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>{display || "N/A"}</span>
    </span>
  );
}

const CONFIDENCE_DOTS: Record<string, number> = { Low: 1, Medium: 2, High: 3 };

export function ConfidenceBadge({ value, t }: { value?: string | null; t?: TFunc }) {
  const raw = value || "";
  const filled = CONFIDENCE_DOTS[raw] ?? 0;
  const label = t ? t(confidenceKey(raw)) : raw;
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs font-medium text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
      <span className="flex items-end gap-0.5" aria-hidden="true">
        {[1, 2, 3].map((n) => (
          <span
            key={n}
            className={`w-1 rounded-sm ${n <= filled ? "bg-slate-600 dark:bg-slate-300" : "bg-slate-300 dark:bg-slate-600"}`}
            style={{ height: `${3 + n * 2}px` }}
          />
        ))}
      </span>
      <span>{label || "N/A"}</span>
    </span>
  );
}
