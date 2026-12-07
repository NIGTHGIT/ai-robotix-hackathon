import { useState } from "react";
import { AlertTriangle, ArrowUpRight, BadgeCheck, CircleDollarSign, Clock, FileText, ListChecks, Search, UploadCloud, Layers } from "lucide-react";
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

function VerdictBar({ checks }: { checks: { verdict: string }[] }) {
  const counts = { supported: 0, partial: 0, not: 0, cannot: 0 };
  checks.forEach((c) => { counts[statusKind(c.verdict)]++; });
  const tot = Math.max(checks.length, 1);
  return (
    <div className="flex items-center gap-2.5">
      <div className="flex h-2.5 w-36 overflow-hidden rounded-full bg-muted" aria-hidden="true">
        <div className="bg-verdict-supported" style={{ width: `${(counts.supported / tot) * 100}%` }} />
        <div className="bg-verdict-partial" style={{ width: `${(counts.partial / tot) * 100}%` }} />
        <div className="bg-verdict-not" style={{ width: `${(counts.not / tot) * 100}%` }} />
        <div className="bg-verdict-cannot" style={{ width: `${(counts.cannot / tot) * 100}%` }} />
      </div>
      <span className="text-xs text-muted-foreground">{checks.length}</span>
    </div>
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
  papers.forEach((p) => { totalClaims += safeArray(p.evidence_check).length; });
  Object.values(stats).forEach((s) => {
    totalCit += s.total_citations || 0;
    verCit += s.verified_citations || 0;
  });
  const grounding = totalCit ? `${((verCit / totalCit) * 100).toFixed(1)}%` : t("no_data");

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
    { label: t("kpi_papers"), value: hasContingency ? `${completed} / ${papers.length}` : String(papers.length), icon: FileText },
    { label: t("kpi_claims"), value: formatNumber(totalClaims), icon: ListChecks },
    { label: t("kpi_grounding"), value: grounding, icon: BadgeCheck },
    { label: t("kpi_time"), value: m.elapsed_seconds != null ? formatSeconds(m.elapsed_seconds) : t("no_data"), icon: Clock },
    { label: t("kpi_cost"), value: formatCost(m.cost_usd), icon: CircleDollarSign },
  ];

  return (
    <div className="space-y-6">
      <section className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0 max-w-2xl">
          <div className="flex items-center gap-2 text-[11px] font-semibold tracking-[0.18em] text-primary uppercase">
            <span className="inline-block size-1.5 rounded-full bg-primary" aria-hidden="true" />
            AI Robotix Hackathon
          </div>
          <h1 className="mt-2 text-2xl font-bold tracking-tight sm:text-3xl">{t("hero_title")}</h1>
          <p className="mt-2 text-sm text-muted-foreground">{t("collection_sub")}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button asChild>
            <a href="#/upload"><UploadCloud className="size-4" /> {t("hero_cta_upload")}</a>
          </Button>
          <Button variant="outline" asChild>
            <a href="#/summary"><Layers className="size-4" /> {t("hero_cta_summary")}</a>
          </Button>
        </div>
      </section>

      <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-5">
        {kpis.map(({ label, value, icon: Icon }) => (
          <Card key={label} className="gap-1 py-4">
            <CardContent className="px-4">
              <div className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
                <Icon className="size-3.5" aria-hidden="true" /> {label}
              </div>
              <div className="mt-1 truncate text-xl font-bold" title={value}>{value}</div>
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
        <CardHeader className="px-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="text-base">{t("collection_title")}</CardTitle>
              <CardDescription>{t("table_caption")}</CardDescription>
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
                <SelectItem value="Supported">{t("verdict_supported")}</SelectItem>
                <SelectItem value="Partially supported">{t("verdict_partial")}</SelectItem>
                <SelectItem value="Not supported">{t("verdict_not")}</SelectItem>
                <SelectItem value="Cannot be assessed">{t("verdict_cannot")}</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {papers.length === 0 ? (
            <div className="rounded-lg border border-dashed bg-muted/30 p-6 text-sm">
              <strong>{t("collection_empty_title")}</strong>
              <p className="mt-1 text-muted-foreground">{t("collection_empty_body")}</p>
              <Button size="sm" asChild className="mt-3">
                <a href="#/upload">{t("nav_upload")}</a>
              </Button>
            </div>
          ) : filtered.length === 0 ? (
            <div className="rounded-lg border border-dashed bg-muted/30 p-6 text-sm">
              <strong>{t("no_results_title")}</strong>
              <p className="mt-1 text-muted-foreground">{t("no_results_body")}</p>
              <Button size="sm" variant="outline" onClick={clearFilters} className="mt-3">
                {t("clear_filters")}
              </Button>
            </div>
          ) : (
            <>
              {/* Mobile: stacked cards */}
              <ul className="space-y-2.5 sm:hidden">
                {filtered.map((p) => {
                  const checks = safeArray(p.evidence_check);
                  const isContingency = contingencyIds.has(p.paper_id);
                  return (
                    <li key={p.paper_id}>
                      <button
                        type="button"
                        onClick={() => onOpenPaper(p.paper_id)}
                        className="w-full rounded-lg border p-3.5 text-left transition-colors hover:bg-muted/50"
                      >
                        <div className="font-semibold">{shortTitle(p.paper_id)}</div>
                        <div className="font-mono text-[11px] text-muted-foreground">{p.paper_id}</div>
                        <div className="mt-2 flex flex-wrap items-center gap-1.5">
                          {isContingency ? (
                            <ContingencyBadge t={t} />
                          ) : (
                            <>
                              <StatusBadge label={p.recommendation} t={t} kind="recommendation" />
                              <ConfidenceBadge value={p.confidence} t={t} />
                            </>
                          )}
                        </div>
                        <div className="mt-2">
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
                    <TableRow>
                      <TableHead>{t("col_paper")}</TableHead>
                      <TableHead>{t("col_rec")}</TableHead>
                      <TableHead>{t("col_conf")}</TableHead>
                      <TableHead>{t("col_verdicts")}</TableHead>
                      <TableHead className="w-8"><span className="sr-only">{t("next")}</span></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filtered.map((p) => {
                      const checks = safeArray(p.evidence_check);
                      const isContingency = contingencyIds.has(p.paper_id);
                      return (
                        <TableRow
                          key={p.paper_id}
                          tabIndex={0}
                          onClick={() => onOpenPaper(p.paper_id)}
                          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpenPaper(p.paper_id); } }}
                          className="cursor-pointer focus-visible:bg-muted/50"
                        >
                          <TableCell className="py-3">
                            <div className="font-semibold">{shortTitle(p.paper_id)}</div>
                            <div className="font-mono text-[11px] text-muted-foreground">{p.paper_id}</div>
                          </TableCell>
                          <TableCell>
                            {isContingency ? <ContingencyBadge t={t} /> : <StatusBadge label={p.recommendation} t={t} kind="recommendation" />}
                          </TableCell>
                          <TableCell>
                            {isContingency ? <span className="text-xs text-muted-foreground">—</span> : <ConfidenceBadge value={p.confidence} t={t} />}
                          </TableCell>
                          <TableCell><VerdictBar checks={checks} /></TableCell>
                          <TableCell><ArrowUpRight className="size-4 text-muted-foreground" aria-hidden="true" /></TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
