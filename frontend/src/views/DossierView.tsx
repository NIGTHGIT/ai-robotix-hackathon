import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  BadgeCheck,
  CheckCircle2,
  CircleDollarSign,
  CircleHelp,
  Copy,
  Download,
  FileText,
  GitCompare,
  Link2,
  ListChecks,
  MessageSquare,
  MousePointerClick,
  Scale,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type { Citation, PerPaperStat, ReviewDossier } from "../types";
import { confidenceKey, type TFunc } from "../i18n";
import { downloadArtifact } from "../lib/api";
import { ConfidenceBadge, ContingencyBadge, StatusBadge, statusKind } from "../components/Badge";
import { PrecisionPanel } from "../components/PrecisionPanel";
import { formatCost, safeArray } from "../lib/format";
import { cn } from "@/lib/utils";
import { shortTitle } from "./CollectionView";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";

interface Props {
  paper: ReviewDossier;
  t: TFunc;
  runId: string;
  onBack: () => void;
  onInspect: (citations: Citation[], idx: number) => void;
  onToast: (msg: string, kind?: "info" | "success" | "error") => void;
  /** Technical failure from run metrics; overrides the dossier flag when present. */
  contingency?: boolean;
  errorCause?: string | null;
  paperStat?: PerPaperStat | null;
}

interface PaperMeta {
  title?: string;
  doi?: string;
}

const VERDICT_BAR: Record<ReturnType<typeof statusKind>, string> = {
  supported: "bg-emerald-500",
  partial: "bg-amber-500",
  not: "bg-rose-500",
  cannot: "bg-slate-400",
};

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

function SectionCard({
  id,
  index,
  title,
  icon: Icon,
  children,
  className,
}: {
  id: string;
  index: number;
  title: string;
  icon: typeof FileText;
  children: ReactNode;
  className?: string;
}) {
  return (
    <Card id={id} className={`dossier-sec gap-3 py-5 ${className || ""}`}>
      <CardHeader className="px-5">
        <div className="flex items-center gap-3">
          <span className="section-index">{String(index).padStart(2, "0")}</span>
          <div className="flex min-w-0 items-center gap-2">
            <Icon className="size-4 shrink-0 text-primary" aria-hidden="true" />
            <CardTitle className="truncate text-base">{title}</CardTitle>
          </div>
        </div>
      </CardHeader>
      <CardContent className="px-5">{children}</CardContent>
    </Card>
  );
}

function StatTile({ icon: Icon, label, value, mono }: { icon: typeof FileText; label: string; value: string; mono?: boolean }) {
  return (
    <div className="rounded-xl border border-border/60 bg-background/40 p-2.5 backdrop-blur-sm">
      <div className="flex items-center gap-1.5 text-[9px] font-semibold tracking-[0.12em] text-muted-foreground uppercase">
        <Icon className="size-3 text-primary" aria-hidden="true" /> {label}
      </div>
      <div className={cn("mt-1 truncate font-semibold", mono ? "font-mono text-[11px]" : "text-sm")} title={value}>{value}</div>
    </div>
  );
}

export function DossierView({ paper, t, runId, onBack, onInspect, onToast, contingency, errorCause, paperStat }: Props) {
  const [activeSec, setActiveSec] = useState("sec-1");
  const [focusedClaim, setFocusedClaim] = useState(0);
  const [meta, setMeta] = useState<PaperMeta | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const checks = safeArray(paper.evidence_check);
  const isContingency = Boolean(contingency || paper.audit_status === "contingency");

  const download = async (ext: "md" | "json") => {
    const query = runId && runId !== "current" ? `?run=${encodeURIComponent(runId)}` : "";
    try {
      await downloadArtifact(`/api/export/${encodeURIComponent(paper.paper_id)}.${ext}${query}`, `${paper.paper_id}.${ext}`);
    } catch {
      onToast(t("download_error"), "error");
    }
  };

  useEffect(() => {
    let active = true;
    fetch(`/api/paper/${encodeURIComponent(paper.paper_id)}/meta`)
      .then((res) => (res.ok ? res.json() : null))
      .then((json) => { if (active && json) setMeta(json); })
      .catch(() => { /* metadata is optional */ });
    return () => { active = false; };
  }, [paper.paper_id]);

  useEffect(() => {
    const root = bodyRef.current;
    if (!root) return;
    const obs = new IntersectionObserver(
      (entries) => {
        entries.forEach((en) => {
          if (en.isIntersecting) setActiveSec(en.target.id);
        });
      },
      { rootMargin: "-20% 0px -65% 0px" },
    );
    root.querySelectorAll(".dossier-sec").forEach((el) => obs.observe(el));
    return () => obs.disconnect();
  }, [paper.paper_id]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (["INPUT", "TEXTAREA", "SELECT"].includes((document.activeElement as HTMLElement)?.tagName)) return;
      if (e.key === "j" || e.key === "k") {
        if (!checks.length) return;
        setFocusedClaim((prev) => {
          const next = Math.max(0, Math.min(checks.length - 1, prev + (e.key === "j" ? 1 : -1)));
          document.getElementById(`claim-card-${next}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
          return next;
        });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [checks.length]);

  const sections = [
    { id: "sec-1", label: t("sec_summary"), icon: FileText },
    { id: "sec-2", label: t("sec_claims"), icon: ListChecks },
    { id: "sec-3", label: t("sec_evidence"), icon: BadgeCheck },
    { id: "sec-4", label: t("sec_data"), icon: GitCompare },
    { id: "sec-5", label: t("sec_gaps"), icon: AlertTriangle },
    { id: "sec-6", label: t("sec_questions"), icon: MessageSquare },
    { id: "sec-7", label: isContingency ? t("status_contingency") : t("sec_rec"), icon: Scale },
  ];

  const dc = paper.data_and_code_check || { verified: [], failed: [], could_not_run: [] };
  const rg = paper.reporting_gaps || { documented_problems: [], missing_information: [] };

  const verdictCounts = { supported: 0, partial: 0, not: 0, cannot: 0 };
  let totalCitations = 0;
  let verifiedCitations = 0;
  checks.forEach((c) => {
    verdictCounts[statusKind(c.verdict)]++;
    safeArray(c.citations).forEach((cit) => {
      totalCitations++;
      if (cit.verified) verifiedCitations++;
    });
  });

  const copy = async (text: string, okMsg: string) => {
    const ok = await copyText(text);
    onToast(ok ? okMsg : t("toast_copy_failed"), ok ? "success" : "error");
  };

  const title = meta?.title || shortTitle(paper.paper_id);

  const citationChip = (cit: Citation, citations: Citation[], idx: number) => (
    <Button
      key={`${cit.chunk_id}-${idx}`}
      type="button"
      variant="outline"
      size="sm"
      onClick={() => onInspect(citations, idx)}
      title={`${cit.source_file} · ${cit.location}${cit.evidence_quote ? ` — ${cit.evidence_quote}` : ""}`}
      className={cn(
        "h-auto max-w-full gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium",
        cit.verified
          ? "border-emerald-500/30 bg-emerald-500/[0.06] text-emerald-700 hover:bg-emerald-500/10 dark:text-emerald-300"
          : "border-amber-500/30 bg-amber-500/[0.06] text-amber-700 hover:bg-amber-500/10 dark:text-amber-300",
      )}
    >
      {cit.verified ? <CheckCircle2 className="size-3.5 shrink-0" aria-hidden="true" /> : <CircleHelp className="size-3.5 shrink-0" aria-hidden="true" />}
      <span className="truncate">
        {cit.source_file} · {cit.location}
        {cit.evidence_quote ? ` — “${cit.evidence_quote.slice(0, 48).trim()}...”` : ""}
      </span>
      <span className="shrink-0 font-semibold underline decoration-current/50 underline-offset-2">
        Leer más
      </span>
    </Button>
  );

  return (
    <div className="space-y-4">
      <Card className="hero-panel overflow-hidden py-0">
        <CardContent className="p-5 sm:p-6">
          <Button variant="link" size="sm" onClick={onBack} className="h-auto gap-1.5 px-0 text-xs text-muted-foreground hover:text-foreground">
            <ArrowLeft className="size-3.5" aria-hidden="true" /> {t("back_collection")}
          </Button>
          <div className="mt-2 flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0">
              <div className="inline-flex items-center gap-2 rounded-full border border-primary/25 bg-primary/10 px-2.5 py-1 text-[10px] font-semibold tracking-[0.16em] text-primary uppercase">
                <Sparkles className="size-3" aria-hidden="true" />
                {t("dossier_label")}
              </div>
              <h1 className="mt-2 text-2xl font-bold tracking-tight break-words sm:text-3xl">
                <span className="text-gradient">{title}</span>
              </h1>
              <div className="mt-1 font-mono text-xs text-muted-foreground">{paper.paper_id}</div>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                {isContingency ? (
                  <>
                    <ContingencyBadge t={t} title={errorCause || undefined} />
                    <Badge variant="secondary" className="rounded-full font-normal">{t("contingency_recommendation")}</Badge>
                  </>
                ) : (
                  <>
                    <StatusBadge label={paper.recommendation} t={t} kind="recommendation" />
                    <ConfidenceBadge value={paper.confidence} t={t} />
                  </>
                )}
                <Badge variant="outline" className="max-w-full gap-1 truncate rounded-full bg-background/40 font-normal text-muted-foreground backdrop-blur">
                  <span className="font-semibold">{t("doi_label")}:</span> {meta?.doi || t("doi_missing")}
                </Badge>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" onClick={() => void download("md")} className="gap-1.5 rounded-xl bg-background/40 backdrop-blur">
                <Download className="size-4" /> {t("download_md")}
              </Button>
              <Button variant="outline" size="sm" onClick={() => void download("json")} className="gap-1.5 rounded-xl bg-background/40 backdrop-blur">
                <Download className="size-4" /> {t("download_json")}
              </Button>
              <Button variant="outline" size="sm" onClick={() => copy(location.href, t("toast_link_copied"))} className="gap-1.5 rounded-xl bg-background/40 backdrop-blur">
                <Link2 className="size-4" /> {t("copy_link")}
              </Button>
            </div>
          </div>

          <div className={cn("mt-5 grid grid-cols-2 gap-2", paperStat?.cost_usd != null ? "sm:grid-cols-5" : "sm:grid-cols-4")}>
            <StatTile icon={ListChecks} label={t("stat_claims")} value={String(checks.length)} />
            <StatTile icon={BadgeCheck} label={t("stat_citations")} value={`${verifiedCitations} / ${totalCitations}`} />
            <StatTile icon={ShieldCheck} label={t("stat_confidence")} value={t(confidenceKey(paper.confidence))} />
            {paperStat?.cost_usd != null && (
              <StatTile icon={CircleDollarSign} label={t("cost_label")} value={formatCost(paperStat.cost_usd)} mono />
            )}
            <StatTile icon={FileText} label={t("stat_doi")} value={meta?.doi || "—"} mono />
          </div>
        </CardContent>
        <div className="pointer-events-none absolute -top-28 -right-16 size-64 rounded-full bg-primary/20 blur-3xl animate-float-slow" aria-hidden="true" />
        <div className="pointer-events-none absolute -bottom-28 left-1/3 size-56 rounded-full bg-cyan-400/10 blur-3xl" aria-hidden="true" />
      </Card>

      {isContingency && (
        <Alert variant="warning">
          <AlertTriangle className="size-4" aria-hidden="true" />
          <AlertTitle>{t("contingency_title")}</AlertTitle>
          <AlertDescription>
            <p>{errorCause ? t("contingency_body", { cause: errorCause }) : t("contingency_no_cause")}</p>
            <p className="mt-1 font-medium">{t("contingency_rerun")}</p>
          </AlertDescription>
        </Alert>
      )}

      <PrecisionPanel paper={paper} t={t} onInspect={onInspect} />

      <div className="grid min-w-0 gap-4 lg:grid-cols-[250px_1fr]">
        <aside className="min-w-0 lg:sticky lg:top-20 lg:self-start" aria-label={t("toc_label")}>
          <Card className="gap-0 overflow-hidden py-2">
            <div className="px-3 pb-2 text-[10px] font-semibold tracking-[0.16em] text-muted-foreground uppercase">{t("toc_label")}</div>
            <nav className="flex gap-1 overflow-x-auto px-2 pb-1 lg:block lg:space-y-0.5 lg:overflow-visible">
              {sections.map(({ id, label, icon: Icon }, idx) => (
                <a
                  key={id}
                  href={`#${id}`}
                  aria-current={activeSec === id ? "true" : undefined}
                  onClick={(e) => {
                    e.preventDefault();
                    document.getElementById(id)?.scrollIntoView({ behavior: "smooth" });
                  }}
                  className={cn(
                    "group flex shrink-0 items-center gap-2 rounded-lg border border-transparent px-2 py-1.5 text-xs whitespace-nowrap transition-colors lg:whitespace-normal lg:leading-snug",
                    activeSec === id
                      ? "border-primary/20 bg-primary/10 font-semibold text-foreground"
                      : "text-muted-foreground hover:bg-muted/60 hover:text-foreground",
                  )}
                >
                  <span className={cn(
                    "flex size-5 shrink-0 items-center justify-center rounded-md border font-mono text-[9px]",
                    activeSec === id ? "border-primary/30 bg-primary/15 text-primary" : "border-border/60 bg-muted/40 text-muted-foreground",
                  )}>
                    {idx + 1}
                  </span>
                  <Icon className={cn("size-3.5 shrink-0", activeSec === id ? "text-primary" : "text-muted-foreground/70")} aria-hidden="true" />
                  <span className="min-w-0">{label}</span>
                </a>
              ))}
            </nav>
            <div className="mt-2 hidden items-center gap-1.5 border-t border-border/60 px-3 pt-2 text-[10px] text-muted-foreground lg:flex">
              <span className="rounded border border-border/60 bg-muted/40 px-1 py-0.5 font-mono text-[9px]">j/k</span>
              {t("footer_shortcuts")}
            </div>
          </Card>
        </aside>

        <div ref={bodyRef} className="min-w-0 space-y-4">
          <SectionCard id="sec-1" index={1} title={t("sec_summary")} icon={FileText}>
            <div className="rounded-xl border border-border/60 bg-muted/20 p-4 text-sm leading-relaxed text-muted-foreground">
              {paper.summary || t("no_data")}
            </div>
          </SectionCard>

          <SectionCard id="sec-2" index={2} title={t("sec_claims")} icon={ListChecks}>
            {safeArray(paper.main_claims).length ? (
              <ol className="space-y-2">
                {safeArray(paper.main_claims).map((c, i) => (
                  <li key={i} className="flex gap-3 rounded-xl border border-border/60 bg-background/25 p-3 text-sm">
                    <span className="flex size-6 shrink-0 items-center justify-center rounded-md border border-primary/25 bg-primary/10 font-mono text-[10px] font-bold text-primary">
                      {i + 1}
                    </span>
                    <span className="leading-relaxed">{c}</span>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="text-sm text-muted-foreground">{t("no_claims")}</p>
            )}
          </SectionCard>

          <SectionCard id="sec-3" index={3} title={t("sec_evidence")} icon={BadgeCheck}>
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <div className="flex flex-1 items-start gap-2 rounded-lg bg-muted/50 px-3 py-2 text-xs text-muted-foreground">
                <MousePointerClick className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" /> {t("inspector_hint")}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {(["supported", "not", "cannot"] as const).map((kind) => (
                  <span key={kind} className="inline-flex items-center gap-1 rounded-full border border-border/60 bg-background/30 px-2 py-0.5 text-[10px] text-muted-foreground">
                    <span className={cn("size-1.5 rounded-full", VERDICT_BAR[kind])} aria-hidden="true" />
                    {t(`verdict_${kind}`)}
                    <span className="font-mono font-semibold text-foreground">{verdictCounts[kind]}</span>
                  </span>
                ))}
              </div>
            </div>
            {paper.indicators && (
              <div className="mb-3 grid gap-2 rounded-xl border border-border/60 bg-muted/20 p-3 text-xs sm:grid-cols-2">
                <div>
                  <div className="font-semibold">{paper.indicators.total_claims} afirmaciones analizadas</div>
                  <div className="mt-1 text-[10px] font-semibold tracking-wide text-muted-foreground uppercase">Veredictos finales</div>
                  <div className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                    <span>Verificadas: <strong className="text-foreground">{verdictCounts.supported}</strong></span>
                    <span>· Contradichas: <strong className="text-foreground">{verdictCounts.not}</strong></span>
                    <span>· No evaluables: <strong className="text-foreground">{verdictCounts.cannot}</strong></span>
                  </div>
                  <div className="mt-1 text-[10px] font-semibold tracking-wide text-muted-foreground uppercase">Estado científico interno</div>
                  <div className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                    <span>Respaldadas: <strong className="text-foreground">{paper.indicators.supported_claims}</strong></span>
                    <span>· Parciales: <strong className="text-foreground">{paper.indicators.partially_supported_claims}</strong></span>
                    <span>· Contradichas: <strong className="text-foreground">{paper.indicators.contradicted_claims}</strong></span>
                    <span>· Insuficientes: <strong className="text-foreground">{paper.indicators.insufficient_evidence_claims}</strong></span>
                    <span>· No evaluables: <strong className="text-foreground">{paper.indicators.not_assessable_claims}</strong></span>
                  </div>
                </div>
                <div>
                  <div className="font-semibold">Indicadores de citas</div>
                  <div className="mt-1 flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                    <span>Referencias: <strong className="text-foreground">{paper.indicators.total_references}</strong></span>
                    <span>· Localizadas: <strong className="text-foreground">{paper.indicators.located_references}</strong></span>
                    <span>· Verificadas: <strong className="text-foreground">{paper.indicators.verified_references}</strong></span>
                    <span>· Respaldo directo: <strong className="text-foreground">{paper.indicators.directly_supporting_claims}</strong></span>
                  </div>
                </div>
              </div>
            )}
            {checks.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("no_data")}</p>
            ) : (
              <div className="space-y-3">
                {checks.map((c, idx) => (
                  <article
                    key={`${c.claim_number}-${idx}`}
                    id={`claim-card-${idx}`}
                    aria-label={t("claim_label", { n: c.claim_number })}
                    className={cn(
                      "relative overflow-hidden rounded-xl border border-border/70 bg-card/40 p-4 pl-5 transition-all",
                      focusedClaim === idx ? "border-primary/40 ring-2 ring-primary/20" : "hover:border-primary/20",
                    )}
                  >
                    <span className={cn("absolute inset-y-3 left-0 w-1 rounded-full", VERDICT_BAR[statusKind(c.verdict)])} aria-hidden="true" />
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-bold">{c.claim_id ? `${c.claim_id} · ` : ""}{t("claim_label", { n: c.claim_number })}</span>
                      <StatusBadge label={c.verdict} t={t} kind="verdict" />
                    </div>
                    <p className="mt-1.5 text-sm font-medium">{c.claim_text}</p>
                    <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{c.rationale}</p>
                    {safeArray(c.subclaims).length > 0 && (
                      <div className="mt-3 space-y-2 border-l-2 border-primary/25 pl-3">
                        {safeArray(c.subclaims).map((sub) => (
                          <div key={sub.subclaim_id} className="rounded-lg border border-border/60 bg-muted/30 p-2.5 text-xs">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="font-semibold">{sub.subclaim_id}: {sub.text}</span>
                              <StatusBadge label={sub.verdict} t={t} kind="verdict" />
                            </div>
                            <p className="mt-1 text-muted-foreground">{sub.rationale}</p>
                            {safeArray(sub.citations).length > 0 && (
                              <div className="mt-1.5 flex flex-wrap gap-1">
                                {safeArray(sub.citations).map((scit, sIdx) => citationChip(scit, safeArray(sub.citations), sIdx))}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                    {c.verdict === "Cannot be assessed" && (
                      <div className="mt-2 flex gap-2 rounded-lg border border-amber-500/20 bg-amber-500/[0.06] px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
                        <CircleHelp className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                        <span>{t("cannot_explain_specific")}</span>
                      </div>
                    )}
                    <div className="mt-2.5 flex flex-wrap gap-1.5">
                      {safeArray(c.citations).length === 0 ? (
                        <span className="text-xs text-muted-foreground">{t("no_citations")}</span>
                      ) : (
                        safeArray(c.citations).map((cit, cIdx) => citationChip(cit, safeArray(c.citations), cIdx))
                      )}
                    </div>
                  </article>
                ))}
              </div>
            )}
          </SectionCard>

          <SectionCard id="sec-4" index={4} title={t("sec_data")} icon={GitCompare}>
            <div className="grid gap-3 md:grid-cols-3">
              {[
                { label: t("verified_lbl"), items: safeArray(dc.verified), icon: CheckCircle2, tone: "border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300", text: "text-emerald-700 dark:text-emerald-300" },
                { label: t("failed_lbl"), items: safeArray(dc.failed), icon: AlertTriangle, tone: "border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300", text: "text-rose-700 dark:text-rose-300" },
                { label: t("not_run_lbl"), items: safeArray(dc.could_not_run), icon: CircleHelp, tone: "border-slate-500/25 bg-slate-500/10 text-slate-600 dark:text-slate-300", text: "text-muted-foreground" },
              ].map(({ label, items, icon: Icon, tone, text }) => (
                <div key={label} className="min-w-0 overflow-hidden rounded-xl border border-border/60 bg-background/25 p-3.5">
                  <div className="flex items-center gap-2">
                    <span className={`flex size-7 shrink-0 items-center justify-center rounded-lg border ${tone}`}>
                      <Icon className="size-3.5" aria-hidden="true" />
                    </span>
                    <strong className="truncate text-xs tracking-wider uppercase">{label}</strong>
                    <Badge variant="secondary" className="ml-auto h-5 shrink-0 px-1.5 font-mono text-[10px]">{items.length}</Badge>
                  </div>
                  <ul className={`mt-2 list-disc space-y-1 pl-4 text-xs ${text}`}>
                    {items.map((x, i) => <li key={i} className="break-words [overflow-wrap:anywhere]">{x}</li>)}
                    {!items.length && <li className="list-none text-muted-foreground">{t("no_data")}</li>}
                  </ul>
                </div>
              ))}
            </div>
            {safeArray(paper.verification_levels).length > 0 && (
              <div className="mt-3 grid gap-2 md:grid-cols-3">
                {safeArray(paper.verification_levels).map((lvl) => (
                  <div key={lvl.level} className="min-w-0 rounded-xl border border-border/60 bg-muted/20 p-3 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <strong className="truncate">{lvl.label}</strong>
                      <Badge variant={lvl.performed ? "secondary" : "outline"} className="shrink-0 font-mono text-[10px]">
                        {lvl.status}
                      </Badge>
                    </div>
                    <p className="mt-1.5 break-words text-[11px] text-muted-foreground">{lvl.method}</p>
                  </div>
                ))}
              </div>
            )}
            {safeArray(dc.quantitative_checks).length > 0 && (
              <div className="mt-3 overflow-x-auto rounded-xl border border-border/70">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border/70 bg-muted/50">
                    <tr>
                      <th className="px-3 py-2 font-semibold">{t("data_table_metric")}</th>
                      <th className="px-3 py-2 font-semibold">{t("data_table_recomputed")}</th>
                      <th className="px-3 py-2 font-semibold">{t("data_table_published")}</th>
                      <th className="px-3 py-2 font-semibold">{t("data_table_difference")}</th>
                      <th className="px-3 py-2 font-semibold">{t("data_table_status")}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {safeArray(dc.quantitative_checks).map((qc, i) => (
                      <tr key={i} className="transition-colors hover:bg-primary/[0.03]">
                        <td className="px-3 py-2 font-medium">{qc.claim_or_metric}<div className="text-[11px] font-normal text-muted-foreground">{qc.data_used}</div></td>
                        <td className="px-3 py-2 font-mono text-[11px]">{qc.recomputed_result}</td>
                        <td className="px-3 py-2 font-mono text-[11px]">{qc.published_result}</td>
                        <td className="px-3 py-2">{qc.difference}</td>
                        <td className="px-3 py-2">
                          <Badge
                            variant="outline"
                            className={cn(
                              "rounded-full font-normal",
                              qc.status === "verified"
                                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                : qc.status === "discrepancy"
                                  ? "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                                  : "border-slate-500/30 bg-slate-500/10 text-slate-700 dark:text-slate-300",
                            )}
                          >
                            {qc.status}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </SectionCard>

          <SectionCard id="sec-5" index={5} title={t("sec_gaps")} icon={AlertTriangle}>
            <div className="grid gap-3 md:grid-cols-2">
              {[
                { label: t("problems_found"), items: safeArray(rg.documented_problems), icon: AlertTriangle, tone: "border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300" },
                { label: t("missing_info"), items: safeArray(rg.missing_information), icon: CircleHelp, tone: "border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-300" },
              ].map(({ label, items, icon: Icon, tone }) => (
                <div key={label} className="rounded-xl border border-border/60 bg-background/25 p-3.5 text-sm">
                  <div className="flex items-center gap-2">
                    <span className={`flex size-7 items-center justify-center rounded-lg border ${tone}`}>
                      <Icon className="size-3.5" aria-hidden="true" />
                    </span>
                    <strong className="text-xs tracking-wider uppercase">{label}</strong>
                    <Badge variant="secondary" className="ml-auto h-5 px-1.5 font-mono text-[10px]">{items.length}</Badge>
                  </div>
                  <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-muted-foreground">
                    {items.map((x, i) => <li key={i}>{x}</li>)}
                    {!items.length && <li className="list-none">{t("no_data")}</li>}
                  </ul>
                </div>
              ))}
            </div>
            {safeArray(rg.possible_inconsistencies).length > 0 && (
              <div className="mt-4 space-y-2">
                <div className="flex items-center gap-2 text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                  <GitCompare className="size-3.5 text-primary" aria-hidden="true" />
                  {t("possible_inconsistencies")}
                </div>
                {safeArray(rg.possible_inconsistencies).map((inc, i) => {
                  const tone = inc.severity === "high"
                    ? "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                    : inc.severity === "medium"
                      ? "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                      : "border-slate-500/30 bg-slate-500/10 text-slate-700 dark:text-slate-300";
                  return (
                    <div key={i} className="rounded-xl border border-border/60 bg-background/25 p-3.5 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="outline">{inc.category}</Badge>
                        <Badge variant="outline" className={tone}>{inc.severity}</Badge>
                        <span className="text-sm font-semibold">{inc.description}</span>
                      </div>
                      <p className="mt-1 text-muted-foreground">{inc.explanation}</p>
                      <p className="mt-1 text-[11px] text-muted-foreground">
                        <span className="font-semibold">{t("source_label")}:</span> {inc.evidence_source} · {safeArray(inc.locations).join(", ")}
                      </p>
                    </div>
                  );
                })}
              </div>
            )}
            {safeArray(rg.experimental_design_limitations).length > 0 && (
              <div className="mt-4 rounded-xl border border-border/60 bg-background/25 p-3.5 text-sm">
                <div className="flex items-center gap-2">
                  <span className="flex size-7 items-center justify-center rounded-lg border border-violet-500/25 bg-violet-500/10 text-violet-600 dark:text-violet-300">
                    <ShieldAlert className="size-3.5" aria-hidden="true" />
                  </span>
                  <strong className="text-xs tracking-wider uppercase">{t("design_limitations")}</strong>
                </div>
                <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-muted-foreground">
                  {safeArray(rg.experimental_design_limitations).map((x, i) => <li key={i}>{x}</li>)}
                </ul>
              </div>
            )}
          </SectionCard>

          <SectionCard id="sec-6" index={6} title={t("sec_questions")} icon={MessageSquare}>
            <div className="mb-2 flex justify-end">
              <Button variant="outline" size="sm" onClick={() => copy(safeArray(paper.questions_for_authors).join("\n"), t("toast_questions_copied"))} className="gap-1.5 rounded-xl">
                <Copy className="size-4" /> {t("copy_questions")}
              </Button>
            </div>
            {safeArray(paper.questions_for_authors).length ? (
              <ul className="space-y-2">
                {safeArray(paper.questions_for_authors).map((q, i) => (
                  <li key={i} className="flex gap-2.5 rounded-xl border border-border/60 bg-background/25 p-3 text-sm">
                    <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border border-primary/25 bg-primary/10 font-mono text-[9px] font-bold text-primary">
                      {i + 1}
                    </span>
                    <span className="leading-relaxed">{q}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">{t("no_questions")}</p>
            )}
          </SectionCard>

          <SectionCard id="sec-7" index={7} title={isContingency ? t("status_contingency") : t("sec_rec")} icon={Scale}>
            {isContingency ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <ContingencyBadge t={t} title={errorCause || undefined} />
                  <Badge variant="secondary" className="rounded-full font-normal">{t("contingency_recommendation")}</Badge>
                </div>
                <p className="mt-3 text-sm text-muted-foreground">
                  {errorCause ? t("contingency_body", { cause: errorCause }) : t("contingency_no_cause")}
                </p>
                <Separator className="my-3" />
                <h3 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">{t("contingency_technical_detail")}</h3>
                <p className="mt-1 text-sm">{paper.recommendation_rationale || t("no_data")}</p>
              </>
            ) : (
              <>
                <div className="rounded-xl border border-primary/20 bg-gradient-to-br from-primary/[0.08] via-transparent to-cyan-500/[0.04] p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge label={paper.recommendation} t={t} kind="recommendation" />
                    <ConfidenceBadge value={paper.confidence} t={t} />
                  </div>
                  <p className="mt-2 text-sm leading-relaxed">{paper.recommendation_rationale || t("no_data")}</p>
                </div>
                {(safeArray(paper.strengths).length > 0 || safeArray(paper.weaknesses).length > 0 || safeArray(paper.audit_limitations).length > 0) && (
                  <div className="mt-4 grid gap-3 text-xs md:grid-cols-3">
                    {[
                      { label: t("strengths"), items: safeArray(paper.strengths), icon: ShieldCheck, tone: "border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300" },
                      { label: t("weaknesses"), items: safeArray(paper.weaknesses), icon: AlertTriangle, tone: "border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-300" },
                      { label: t("audit_limitations"), items: safeArray(paper.audit_limitations), icon: ShieldAlert, tone: "border-violet-500/25 bg-violet-500/10 text-violet-600 dark:text-violet-300" },
                    ].map(({ label, items, icon: Icon, tone }) => items.length > 0 && (
                      <div key={label} className="rounded-xl border border-border/60 bg-background/25 p-3">
                        <div className="flex items-center gap-2">
                          <span className={`flex size-6 items-center justify-center rounded-md border ${tone}`}>
                            <Icon className="size-3" aria-hidden="true" />
                          </span>
                          <strong>{label}</strong>
                        </div>
                        <ul className="mt-1.5 list-disc space-y-1 pl-4 text-muted-foreground">
                          {items.map((x, i) => <li key={i}>{x}</li>)}
                        </ul>
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}
          </SectionCard>
        </div>
      </div>
    </div>
  );
}
