import { useState, type CSSProperties } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  BadgeCheck,
  CircleDollarSign,
  Clock,
  FileText,
  Layers,
  ListChecks,
  Search,
  ShieldCheck,
  Sparkles,
  UploadCloud,
} from "lucide-react";
import type { DashboardData } from "../types";
import { recommendationKey, type TFunc } from "../i18n";
import { ConfidenceBadge, ContingencyBadge, StatusBadge, statusKind } from "../components/Badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatCost, formatNumber, formatSeconds, safeArray } from "../lib/format";

interface Props {
  data: DashboardData;
  t: TFunc;
  onOpenPaper: (paperId: string) => void;
}

/** "01_Meigs_2008_Type_2_Diabetes" -> "Meigs 2008 Type 2 Diabetes" */
export function shortTitle(paperId: string): string {
  const cleaned = (paperId || "").replace(/^\d+[_-]?/, "").replace(/[_-]+/g, " ").trim();
  return cleaned || paperId;
}

const VERDICT_SEGMENTS = [
  { key: "supported", labelKey: "verdict_supported", bar: "bg-verdict-supported", dot: "bg-verdict-supported" },
  { key: "not", labelKey: "verdict_not", bar: "bg-verdict-not", dot: "bg-verdict-not" },
  { key: "cannot", labelKey: "verdict_cannot", bar: "bg-verdict-cannot", dot: "bg-verdict-cannot" },
] as const;

function VerdictBar({ checks }: { checks: { verdict: string }[] }) {
  const counts: Record<string, number> = { supported: 0, partial: 0, not: 0, cannot: 0 };
  checks.forEach((c) => { counts[statusKind(c.verdict)]++; });
  const tot = Math.max(checks.length, 1);
  return (
    <div className="flex items-center gap-2.5">
      <div
        className="flex h-2.5 w-36 overflow-hidden rounded-full bg-muted ring-1 ring-border/50 ring-inset"
        aria-hidden="true"
        title={VERDICT_SEGMENTS.map((s) => `${counts[s.key]}`).join(" · ")}
      >
        {VERDICT_SEGMENTS.map((segment) => (
          <div
            key={segment.key}
            className={`${segment.bar} transition-all`}
            style={{ width: `${(counts[segment.key] / tot) * 100}%` }}
          />
        ))}
      </div>
      <span className="font-mono text-[11px] text-muted-foreground">{checks.length}</span>
    </div>
  );
}

function PaperIndex({ value }: { value: number }) {
  return (
    <span className="hidden size-8 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-muted/45 font-mono text-[10px] font-semibold text-muted-foreground sm:flex">
      {String(value + 1).padStart(2, "0")}
    </span>
  );
}

export function CollectionView({ data, t, onOpenPaper }: Props) {
  const [q, setQ] = useState("");
  const [rec, setRec] = useState("all");
  const [verdict, setVerdict] = useState("all");

  const papers = safeArray(data.papers);
  const m = data.metrics || {};
  const stats = m.grounding_stats || {};

  const contingencyIds = new Set<string>();
  papers.forEach((p) => {
    if (p.audit_status === "contingency" || m.per_paper?.[p.paper_id]?.status === "contingency") {
      contingencyIds.add(p.paper_id);
    }
  });
  const failed = Math.max(m.papers_failed ?? 0, contingencyIds.size);
  const completed = m.papers_completed ?? Math.max(papers.length - failed, 0);
  const hasContingency = failed > 0;

  let totalClaims = 0;
  let totalCit = 0;
  let verCit = 0;
  const verdictCounts: Record<string, number> = { supported: 0, partial: 0, not: 0, cannot: 0 };
  papers.forEach((p) => {
    const checks = safeArray(p.evidence_check);
    totalClaims += checks.length;
    checks.forEach((c) => { verdictCounts[statusKind(c.verdict)]++; });
  });
  Object.values(stats).forEach((s) => {
    totalCit += s.total_citations || 0;
    verCit += s.verified_citations || 0;
  });
  const groundingRate = totalCit ? verCit / totalCit : 0;
  const grounding = totalCit ? `${(groundingRate * 100).toFixed(1)}%` : t("no_data");
  const totalVerdicts = VERDICT_SEGMENTS.reduce((sum, segment) => sum + verdictCounts[segment.key], 0);

  const filtered = papers.filter((p) => {
    if (q && !p.paper_id.toLowerCase().includes(q.toLowerCase())) return false;
    if (rec === "contingency") {
      if (!contingencyIds.has(p.paper_id)) return false;
    } else if (rec !== "all") {
      // A contingency dossier carries a fallback recommendation; never match it as a real verdict.
      if (contingencyIds.has(p.paper_id) || p.recommendation !== rec) return false;
    }
    if (verdict !== "all" && !safeArray(p.evidence_check).some((c) => c.verdict === verdict)) return false;
    return true;
  });

  const hasFilters = Boolean(q || rec !== "all" || verdict !== "all");
  const clearFilters = () => { setQ(""); setRec("all"); setVerdict("all"); };

  const kpis = [
    {
      label: t("kpi_papers"),
      value: hasContingency ? `${completed} / ${papers.length}` : String(papers.length),
      hint: t("kpi_papers_hint"),
      icon: FileText,
      tile: "border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-300",
    },
    {
      label: t("kpi_claims"),
      value: formatNumber(totalClaims),
      hint: t("kpi_claims_hint"),
      icon: ListChecks,
      tile: "border-violet-500/25 bg-violet-500/10 text-violet-600 dark:text-violet-300",
    },
    {
      label: t("kpi_grounding"),
      value: grounding,
      hint: t("kpi_grounding_hint"),
      icon: BadgeCheck,
      tile: "border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300",
    },
    {
      label: t("kpi_time"),
      value: m.elapsed_seconds != null ? formatSeconds(m.elapsed_seconds) : t("no_data"),
      hint: t("kpi_time_hint"),
      icon: Clock,
      tile: "border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-300",
    },
    {
      label: t("kpi_cost"),
      value: formatCost(m.cost_usd),
      hint: t("kpi_cost_hint"),
      icon: CircleDollarSign,
      tile: "border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300",
    },
  ];

  return (
    <div className="space-y-6">
      <section className="hero-panel p-5 sm:p-7">
        <div className="relative z-10 grid gap-6 lg:grid-cols-[minmax(0,1fr)_300px] lg:items-center">
          <div className="min-w-0">
            <div className="inline-flex items-center gap-2 rounded-full border border-primary/25 bg-primary/10 px-2.5 py-1 text-[10px] font-semibold tracking-[0.16em] text-primary uppercase">
              <Sparkles className="size-3" aria-hidden="true" />
              AI Robotix Hackathon
            </div>
            <h1 className="mt-3 text-3xl font-bold tracking-tight sm:text-4xl">
              <span className="text-gradient">{t("hero_title")}</span>
            </h1>
            <p className="mt-3 max-w-2xl text-sm leading-relaxed text-muted-foreground sm:text-base">{t("collection_sub")}</p>
            <div className="mt-5 flex flex-wrap gap-2">
              <Button asChild className="gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-cyan-500 text-white shadow-lg shadow-blue-600/20 dark:from-blue-500 dark:to-cyan-400 dark:text-slate-950">
                <a href="#/upload"><UploadCloud className="size-4" aria-hidden="true" /> {t("hero_cta_upload")}</a>
              </Button>
              {papers.length > 0 && <>
                <Button variant="outline" asChild className="gap-2 rounded-xl bg-background/40 backdrop-blur">
                  <a href="#/summary"><Layers className="size-4" aria-hidden="true" /> {t("nav_summary")}</a>
                </Button>
                <Button variant="outline" asChild className="gap-2 rounded-xl bg-background/40 backdrop-blur">
                  <a href="#/metrics"><CircleDollarSign className="size-4" aria-hidden="true" /> {t("nav_metrics")}</a>
                </Button>
              </>}
            </div>
          </div>

          <div className="relative rounded-2xl border border-border/60 bg-background/45 p-4 shadow-lg shadow-black/5 backdrop-blur-md">
            <div className="flex items-center gap-3.5">
              <div
                className="ring-meter size-20 shrink-0"
                style={{ "--pct": groundingRate * 100 } as CSSProperties}
                role="img"
                aria-label={`${t("health_sub")}: ${grounding}`}
              >
                <span className="text-lg font-bold tracking-tight">{grounding}</span>
              </div>
              <div className="min-w-0">
                <div className="text-[10px] font-semibold tracking-[0.14em] text-muted-foreground uppercase">{t("health_title")}</div>
                <div className="mt-0.5 text-sm font-semibold">{t("health_sub")}</div>
                <div className="mt-1 font-mono text-[11px] text-muted-foreground">
                  {formatNumber(verCit)} / {formatNumber(totalCit)}
                </div>
              </div>
            </div>
            <div className="mt-4 grid grid-cols-2 gap-2">
              <div className="rounded-xl border border-border/60 bg-background/40 px-2.5 py-2">
                <div className="text-[10px] text-muted-foreground">{t("kpi_papers")}</div>
                <div className="text-sm font-bold">{papers.length}</div>
              </div>
              <div className="rounded-xl border border-border/60 bg-background/40 px-2.5 py-2">
                <div className="text-[10px] text-muted-foreground">{t("kpi_claims")}</div>
                <div className="text-sm font-bold">{formatNumber(totalClaims)}</div>
              </div>
            </div>
          </div>
        </div>
        <div className="pointer-events-none absolute -top-28 -right-16 size-64 rounded-full bg-primary/20 blur-3xl animate-float-slow" aria-hidden="true" />
        <div className="pointer-events-none absolute -bottom-28 left-1/3 size-56 rounded-full bg-cyan-400/10 blur-3xl" aria-hidden="true" />
      </section>

      <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-5">
        {kpis.map(({ label, value, hint, icon: Icon, tile }) => (
          <Card key={label} className="card-hover group relative gap-1 overflow-hidden py-4">
            <span className="absolute inset-x-4 top-0 h-px bg-gradient-to-r from-transparent via-primary/50 to-transparent opacity-0 transition-opacity group-hover:opacity-100" aria-hidden="true" />
            <CardContent className="flex items-start justify-between gap-2 px-4">
              <div className="min-w-0">
                <div className="text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">{label}</div>
                <div className="mt-1.5 truncate text-xl font-bold tracking-tight" title={value}>{value}</div>
                <div className="mt-0.5 text-[10px] leading-snug text-muted-foreground/80">{hint}</div>
              </div>
              <span className={`flex size-9 shrink-0 items-center justify-center rounded-xl border ${tile}`}>
                <Icon className="size-4" aria-hidden="true" />
              </span>
            </CardContent>
          </Card>
        ))}
      </div>

      {hasContingency && (
        <Alert variant="warning">
          <AlertTriangle className="size-4" aria-hidden="true" />
          <AlertTitle>{t("contingency_run_summary", { failed, total: papers.length })}</AlertTitle>
          <AlertDescription>
            <p>{t("contingency_run_hint")}</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {papers.filter((p) => contingencyIds.has(p.paper_id)).map((p) => (
                <Button key={p.paper_id} variant="outline" size="sm" className="h-6 rounded-full px-2 font-mono text-[11px]" onClick={() => onOpenPaper(p.paper_id)}>
                  {p.paper_id}
                </Button>
              ))}
            </div>
          </AlertDescription>
        </Alert>
      )}

      <Card className="gap-4 py-5">
        <CardContent className="flex flex-col gap-4 px-5 lg:flex-row lg:items-center">
          <div className="flex shrink-0 items-center gap-3">
            <span className="flex size-10 items-center justify-center rounded-xl border border-primary/25 bg-primary/10 text-primary">
              <BadgeCheck className="size-4" aria-hidden="true" />
            </span>
            <div>
              <div className="text-sm font-semibold">{t("verdict_distribution")}</div>
              <div className="text-[11px] text-muted-foreground">{t("verdict_distribution_sub")}</div>
            </div>
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex h-2.5 overflow-hidden rounded-full bg-muted ring-1 ring-border/50 ring-inset" aria-hidden="true">
              {VERDICT_SEGMENTS.map((segment) => (
                <div
                  key={segment.key}
                  className={`${segment.bar} transition-all`}
                  style={{ width: `${totalVerdicts ? (verdictCounts[segment.key] / totalVerdicts) * 100 : 0}%` }}
                />
              ))}
            </div>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
              {VERDICT_SEGMENTS.map((segment) => (
                <span key={segment.key} className="inline-flex items-center gap-1.5">
                  <span className={`size-1.5 rounded-full ${segment.dot}`} aria-hidden="true" />
                  {t(segment.labelKey)}
                  <span className="font-mono font-semibold text-foreground">{verdictCounts[segment.key]}</span>
                </span>
              ))}
            </div>
          </div>
        </CardContent>
      </Card>

      <Card className="gap-4 py-5">
        <CardHeader className="px-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-3">
              <span className="flex size-10 items-center justify-center rounded-xl border border-border/70 bg-muted/50 text-muted-foreground">
                <Layers className="size-4" aria-hidden="true" />
              </span>
              <div>
                <CardTitle className="text-base">{t("collection_title")}</CardTitle>
                <CardDescription>{t("table_caption")}</CardDescription>
              </div>
            </div>
            <Badge variant="secondary" className="font-mono text-[11px]">
              {hasFilters ? `${filtered.length} / ${papers.length}` : `${papers.length}`}
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="px-5">
          <div className="mb-4 flex flex-wrap gap-2.5">
            <div className="relative min-w-[220px] flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("search_ph")} aria-label={t("search_ph")} className="pl-9" />
            </div>
            <Select value={rec} onValueChange={setRec}>
              <SelectTrigger aria-label={t("all_recs")} className="min-w-44">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{t("all_recs")}</SelectItem>
                {(["Accept", "Minor revision", "Major revision", "Reject"] as const).map((r) => (
                  <SelectItem key={r} value={r}>{t(recommendationKey(r))}</SelectItem>
                ))}
                {hasContingency && <SelectItem value="contingency">{t("contingency_badge_short")}</SelectItem>}
              </SelectContent>
            </Select>
            <Select value={verdict} onValueChange={setVerdict}>
              <SelectTrigger aria-label={t("all_verdicts")} className="min-w-44">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{t("all_verdicts")}</SelectItem>
                <SelectItem value="Verified">{t("verdict_supported")}</SelectItem>
                <SelectItem value="Contradicted">{t("verdict_not")}</SelectItem>
                <SelectItem value="Cannot be assessed">{t("verdict_cannot")}</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {papers.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-border/70 bg-muted/20 p-8 text-center">
              <span className="mx-auto flex size-12 items-center justify-center rounded-2xl border border-primary/20 bg-primary/10 text-primary">
                <FileText className="size-5" aria-hidden="true" />
              </span>
              <strong className="mt-3 block text-sm">{t("collection_empty_title")}</strong>
              <p className="mx-auto mt-1 max-w-md text-xs text-muted-foreground">{t("collection_empty_body")}</p>
              <Button size="sm" asChild className="mt-4">
                <a href="#/upload">{t("nav_upload")}</a>
              </Button>
            </div>
          ) : filtered.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-border/70 bg-muted/20 p-8 text-center">
              <span className="mx-auto flex size-12 items-center justify-center rounded-2xl border border-border/70 bg-muted/40 text-muted-foreground">
                <Search className="size-5" aria-hidden="true" />
              </span>
              <strong className="mt-3 block text-sm">{t("no_results_title")}</strong>
              <p className="mx-auto mt-1 max-w-md text-xs text-muted-foreground">{t("no_results_body")}</p>
              <Button size="sm" variant="outline" onClick={clearFilters} className="mt-4">
                {t("clear_filters")}
              </Button>
            </div>
          ) : (
            <>
              {/* Mobile: stacked cards */}
              <ul className="space-y-2.5 sm:hidden">
                {filtered.map((p, idx) => {
                  const checks = safeArray(p.evidence_check);
                  const isContingency = contingencyIds.has(p.paper_id);
                  return (
                    <li key={p.paper_id}>
                      <button
                        type="button"
                        onClick={() => onOpenPaper(p.paper_id)}
                        className="group w-full rounded-xl border border-border/70 bg-card/60 p-3.5 text-left transition-colors hover:border-primary/25 hover:bg-primary/[0.04]"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="font-semibold">{shortTitle(p.paper_id)}</div>
                            <div className="font-mono text-[11px] text-muted-foreground">{p.paper_id}</div>
                          </div>
                          <ArrowUpRight className="mt-0.5 size-4 shrink-0 text-muted-foreground transition-colors group-hover:text-primary" aria-hidden="true" />
                        </div>
                        <div className="mt-2 flex flex-wrap items-center gap-1.5">
                          {isContingency ? (
                            <ContingencyBadge t={t} />
                          ) : (
                            <>
                              <StatusBadge label={p.recommendation} t={t} kind="recommendation" />
                              <ConfidenceBadge value={p.confidence} t={t} />
                              {m.per_paper?.[p.paper_id]?.cost_usd != null && (
                                <Badge variant="outline" className="font-mono text-[10px]">
                                  {formatCost(m.per_paper[p.paper_id]?.cost_usd)}
                                </Badge>
                              )}
                            </>
                          )}
                        </div>
                        <div className="mt-2.5">
                          <VerdictBar checks={checks} />
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>

              {/* Desktop table */}
              <div className="hidden sm:block">
                <Table>
                  <caption className="sr-only">{t("table_caption")}</caption>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead className="text-[10px] tracking-wider uppercase">{t("col_paper")}</TableHead>
                      <TableHead className="text-[10px] tracking-wider uppercase">{t("col_rec")}</TableHead>
                      <TableHead className="text-[10px] tracking-wider uppercase">{t("col_conf")}</TableHead>
                      <TableHead className="text-[10px] tracking-wider uppercase">{t("cost_label")}</TableHead>
                      <TableHead className="text-[10px] tracking-wider uppercase">{t("col_verdicts")}</TableHead>
                      <TableHead className="w-10"><span className="sr-only">{t("next")}</span></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filtered.map((p, idx) => {
                      const checks = safeArray(p.evidence_check);
                      const isContingency = contingencyIds.has(p.paper_id);
                      return (
                        <TableRow
                          key={p.paper_id}
                          tabIndex={0}
                          onClick={() => onOpenPaper(p.paper_id)}
                          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpenPaper(p.paper_id); } }}
                          className="group cursor-pointer transition-colors hover:bg-primary/[0.04] focus-visible:bg-muted/50"
                        >
                          <TableCell className="py-3">
                            <div className="flex items-center gap-3">
                              <PaperIndex value={idx} />
                              <div className="min-w-0">
                                <div className="font-semibold transition-colors group-hover:text-primary">{shortTitle(p.paper_id)}</div>
                                <div className="truncate font-mono text-[11px] text-muted-foreground">{p.paper_id}</div>
                              </div>
                            </div>
                          </TableCell>
                          <TableCell>
                            {isContingency ? <ContingencyBadge t={t} /> : <StatusBadge label={p.recommendation} t={t} kind="recommendation" />}
                          </TableCell>
                          <TableCell>
                            {isContingency ? <span className="text-xs text-muted-foreground">—</span> : <ConfidenceBadge value={p.confidence} t={t} />}
                          </TableCell>
                          <TableCell className="font-mono text-xs text-muted-foreground">
                            {formatCost(m.per_paper?.[p.paper_id]?.cost_usd)}
                          </TableCell>
                          <TableCell><VerdictBar checks={checks} /></TableCell>
                          <TableCell>
                            <span className="flex size-7 items-center justify-center rounded-full border border-transparent text-muted-foreground transition-all group-hover:border-primary/30 group-hover:bg-primary/10 group-hover:text-primary">
                              <ArrowUpRight className="size-3.5" aria-hidden="true" />
                            </span>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
                <p className="mt-3 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  <ShieldCheck className="size-3.5 text-primary" aria-hidden="true" />
                  {t("table_hint")}
                </p>
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
