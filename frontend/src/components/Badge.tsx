import { AlertTriangle, Check, CircleDot, HelpCircle, X } from "lucide-react";
import { confidenceKey, recommendationKey, verdictKey, type TFunc } from "../i18n";
import { cn } from "@/lib/utils";
import { Badge } from "./ui/badge";

type Tone = "supported" | "partial" | "not" | "cannot" | "major";

/** Maps a verdict string to its semantic tone (also used by stacked bars). */
export function statusKind(label: string): "supported" | "partial" | "not" | "cannot" {
  const s = (label || "").toLowerCase();
  if (s.includes("partially")) return "partial";
  if (s.includes("contradicted") || s.includes("not supported")) return "not";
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

const TONE_CLASSES: Record<Tone, string> = {
  supported: "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  partial: "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  not: "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300",
  cannot: "border-slate-500/30 bg-slate-500/10 text-slate-700 dark:text-slate-300",
  major: "border-orange-500/30 bg-orange-500/10 text-orange-700 dark:text-orange-300",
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
    <Badge variant="outline" className={cn("gap-1.5 rounded-full px-2.5 py-0.5 font-semibold whitespace-nowrap", TONE_CLASSES[tone])}>
      <Icon className="size-3.5 shrink-0" aria-hidden="true" />
      <span>{display || "N/A"}</span>
    </Badge>
  );
}

const CONFIDENCE_DOTS: Record<string, number> = { Low: 1, Medium: 2, High: 3 };

export function ContingencyBadge({ t, title }: { t?: TFunc; title?: string }) {
  return (
    <Badge
      variant="outline"
      title={title || (t ? t("contingency_hint") : undefined)}
      className="gap-1.5 rounded-full border-amber-500/40 bg-amber-500/10 px-2.5 py-0.5 font-semibold whitespace-nowrap text-amber-800 dark:text-amber-300"
    >
      <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
      <span>{t ? t("contingency_badge_short") : "Not assessable"}</span>
    </Badge>
  );
}

export function ConfidenceBadge({ value, t }: { value?: string | null; t?: TFunc }) {
  const raw = value || "";
  const filled = CONFIDENCE_DOTS[raw] ?? 0;
  const label = t ? t(confidenceKey(raw)) : raw;
  return (
    <Badge variant="outline" className="gap-1.5 rounded-full bg-muted/50 px-2.5 py-0.5 font-medium text-muted-foreground">
      <span className="flex items-end gap-0.5" aria-hidden="true">
        {[1, 2, 3].map((n) => (
          <span
            key={n}
            className={cn("w-1 rounded-sm", n <= filled ? "bg-foreground/70" : "bg-foreground/20")}
            style={{ height: `${3 + n * 2}px` }}
          />
        ))}
      </span>
      <span>{label || "N/A"}</span>
    </Badge>
  );
}
