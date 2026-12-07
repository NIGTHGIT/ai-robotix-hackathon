import type { CSSProperties } from "react";
import {
  BadgeCheck,
  CheckCircle2,
  CircleDollarSign,
  Clock,
  Cloud,
  Cpu,
  Database,
  Gauge,
  Hash,
  Sparkles,
} from "lucide-react";
import type { DashboardData } from "../types";
import type { TFunc } from "../i18n";
import { formatCost, formatNumber, formatPercent, formatSeconds } from "../lib/format";
import { ContingencyBadge } from "../components/Badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

interface Props {
  data: DashboardData;
  t: TFunc;
  onOpenPaper: (id: string) => void;
}

function paperLabel(paperId: string): string {
  return (paperId || "").replace(/^\d+[_-]?/, "").replace(/[_-]+/g, " ").trim() || paperId;
}

export function MetricsView({ data, t, onOpenPaper }: Props) {
  const m = data.metrics || {};
  const perPaper = m.per_paper_seconds || {};
  const perPaperStats = m.per_paper || {};
  const stats = m.grounding_stats || {};
  const paperIds = Array.from(new Set([...Object.keys(perPaper), ...Object.keys(stats), ...Object.keys(perPaperStats)])).sort();
  const failedCount = Math.max(m.papers_failed ?? 0, Object.values(perPaperStats).filter((v) => v.status === "contingency").length);
  const totalCount = m.papers_count ?? paperIds.length;
  const completedCount = m.papers_completed ?? Math.max(totalCount - failedCount, 0);

  let totalCit = 0;
  let verCit = 0;
  Object.values(stats).forEach((s) => { totalCit += s.total_citations || 0; verCit += s.verified_citations || 0; });
  const groundingRate = totalCit ? verCit / totalCit : 0;
  const groundingPct = totalCit ? `${(groundingRate * 100).toFixed(1)}%` : t("no_data");
  const hasMetrics = Boolean(m.model || m.mode || paperIds.length || m.cost_usd != null);

  const avgTime = completedCount > 0 && m.elapsed_seconds != null ? m.elapsed_seconds / completedCount : null;
  const avgCost = completedCount > 0 && m.cost_usd != null ? m.cost_usd / completedCount : null;
  const maxTime = Math.max(...paperIds.map((pid) => perPaper[pid] || 0), 1);

  const cards = [
    { label: t("model_label"), value: m.model || m.mode || "—", icon: Cpu, tile: "border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-300" },
    { label: t("provider_label"), value: m.provider || t("offline"), icon: Cloud, tile: "border-violet-500/25 bg-violet-500/10 text-violet-600 dark:text-violet-300" },
    { label: t("papers_completed_label"), value: `${completedCount} / ${totalCount}`, icon: CheckCircle2, tile: "border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300" },
    { label: t("tokens_label"), value: `${formatNumber(m.input_tokens)} / ${formatNumber(m.output_tokens)}`, icon: Hash, tile: "border-cyan-500/25 bg-cyan-500/10 text-cyan-600 dark:text-cyan-300" },
    { label: t("cost_label"), value: formatCost(m.cost_usd), icon: CircleDollarSign, tile: "border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300" },
    { label: t("cache_label"), value: t("cache_hits", { count: m.cache_hits ?? 0 }), icon: Database, tile: "border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-300" },
    { label: t("total_time_label"), value: m.elapsed_seconds != null ? formatSeconds(m.elapsed_seconds) : t("no_data"), icon: Clock, tile: "border-orange-500/25 bg-orange-500/10 text-orange-600 dark:text-orange-300" },
    { label: t("grounding_label"), value: groundingPct, icon: BadgeCheck, tile: "border-teal-500/25 bg-teal-500/10 text-teal-600 dark:text-teal-300" },
  ];

  return (
    <div className="space-y-5">
      <section className="hero-panel p-5 sm:p-7">
        <div className="relative z-10 flex flex-wrap items-end justify-between gap-5">
          <div className="min-w-0 max-w-2xl">
            <div className="inline-flex items-center gap-2 rounded-full border border-primary/25 bg-primary/10 px-2.5 py-1 text-[10px] font-semibold tracking-[0.16em] text-primary uppercase">
              <Sparkles className="size-3" aria-hidden="true" />
              AI Robotix Hackathon
            </div>
            <h1 className="mt-3 text-3xl font-bold tracking-tight sm:text-4xl">
              <span className="text-gradient">{t("metrics_title")}</span>
            </h1>
            <p className="mt-3 text-sm leading-relaxed text-muted-foreground sm:text-base">{t("metrics_sub")}</p>
          </div>
          <div className="rounded-2xl border border-border/60 bg-background/45 px-4 py-3 backdrop-blur-md">
            <div className="text-[10px] font-semibold tracking-[0.14em] text-muted-foreground uppercase">{t("run_config")}</div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <Badge variant="secondary" className="font-mono text-[10px]">{m.model || m.mode || "—"}</Badge>
              <Badge variant="outline" className="font-mono text-[10px]">{m.provider || t("offline")}</Badge>
            </div>
            <div className="mt-1.5 font-mono text-[10px] text-muted-foreground">{m.concurrency != null ? `${m.concurrency} workers` : ""}</div>
          </div>
        </div>
        <div className="pointer-events-none absolute -top-28 -right-16 size-64 rounded-full bg-primary/20 blur-3xl animate-float-slow" aria-hidden="true" />
        <div className="pointer-events-none absolute -bottom-28 left-1/3 size-56 rounded-full bg-cyan-400/10 blur-3xl" aria-hidden="true" />
      </section>

      {!hasMetrics ? (
        <Card className="py-10 text-center">
          <CardContent className="px-6">
            <span className="mx-auto flex size-12 items-center justify-center rounded-2xl border border-primary/20 bg-primary/10 text-primary">
              <Gauge className="size-5" aria-hidden="true" />
            </span>
            <p className="mt-3 text-sm font-semibold">{t("no_metrics")}</p>
          </CardContent>
        </Card>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-4">
            {cards.map(({ label, value, icon: Icon, tile }) => (
              <Card key={label} className="card-hover gap-1 py-4">
                <CardContent className="flex items-start justify-between gap-2 px-4">
                  <div className="min-w-0">
                    <div className="text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">{label}</div>
                    <div className="mt-1.5 truncate text-base font-bold" title={value}>{value}</div>
                  </div>
                  <span className={`flex size-8 shrink-0 items-center justify-center rounded-lg border ${tile}`}>
                    <Icon className="size-3.5" aria-hidden="true" />
                  </span>
                </CardContent>
              </Card>
            ))}
          </div>

          <div className="grid gap-4 md:grid-cols-3">
            <Card className="gap-2 py-4">
              <CardContent className="flex items-center gap-3 px-4">
                <span className="flex size-10 items-center justify-center rounded-xl border border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-300">
                  <Clock className="size-4" aria-hidden="true" />
                </span>
                <div>
                  <div className="text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">{t("avg_time")}</div>
                  <div className="mt-0.5 text-xl font-bold">{avgTime != null ? formatSeconds(avgTime) : "—"}</div>
                </div>
              </CardContent>
            </Card>
            <Card className="gap-2 py-4">
              <CardContent className="flex items-center gap-3 px-4">
                <span className="flex size-10 items-center justify-center rounded-xl border border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300">
                  <CircleDollarSign className="size-4" aria-hidden="true" />
                </span>
                <div>
                  <div className="text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">{t("avg_cost")}</div>
                  <div className="mt-0.5 text-xl font-bold">{formatCost(avgCost)}</div>
                </div>
              </CardContent>
            </Card>
            <Card className="gap-2 py-4">
              <CardContent className="flex items-center gap-3 px-4">
                <div
                  className="ring-meter size-14 shrink-0"
                  style={{ "--pct": groundingRate * 100 } as CSSProperties}
                  role="img"
                  aria-label={`${t("verified_share")}: ${groundingPct}`}
                >
                  <span className="text-[10px] font-bold">{groundingPct}</span>
                </div>
                <div>
                  <div className="text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">{t("verified_share")}</div>
                  <div className="mt-0.5 text-xs text-muted-foreground">{formatNumber(verCit)} / {formatNumber(totalCit)}</div>
                </div>
              </CardContent>
            </Card>
          </div>

          {paperIds.length > 0 && (
            <Card className="gap-3 py-5">
              <CardHeader className="px-5">
                <div className="flex items-center gap-3">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-xl border border-primary/25 bg-primary/10 text-primary">
                    <Gauge className="size-4" aria-hidden="true" />
                  </span>
                  <div className="flex-1">
                    <CardTitle className="text-base">{t("time_by_paper")}</CardTitle>
                    <CardDescription>{t("time_by_paper_sub")}</CardDescription>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-3 px-5">
                {paperIds.map((pid) => {
                  const seconds = perPaper[pid] || 0;
                  const ps = perPaperStats[pid];
                  return (
                    <button
                      key={pid}
                      type="button"
                      onClick={() => onOpenPaper(pid)}
                      className="group block w-full text-left"
                    >
                      <div className="flex items-center justify-between gap-3 text-xs">
                        <span className="min-w-0 truncate font-medium transition-colors group-hover:text-primary">{paperLabel(pid)}</span>
                        <span className="shrink-0 font-mono text-[11px] text-muted-foreground">{seconds ? formatSeconds(seconds) : t("no_data")}</span>
                      </div>
                      <div className="mt-1.5 meter-track">
                        <div className="meter-fill" style={{ width: `${Math.max((seconds / maxTime) * 100, 2)}%` }} />
                      </div>
                      <div className="mt-1 flex items-center justify-between text-[10px] text-muted-foreground">
                        <span className="font-mono">{formatCost(ps?.cost_usd)}</span>
                        <span>{ps?.status === "contingency" ? t("status_contingency") : t("status_ok")}</span>
                      </div>
                    </button>
                  );
                })}
              </CardContent>
            </Card>
          )}

          <Card className="gap-3 py-5">
            <CardHeader className="px-5">
              <CardTitle className="text-base">{t("detail_per_paper")}</CardTitle>
            </CardHeader>
            <CardContent className="px-5">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="text-[10px] tracking-wider uppercase">{t("col_paper")}</TableHead>
                    <TableHead className="text-[10px] tracking-wider uppercase">{t("col_status")}</TableHead>
                    <TableHead className="text-[10px] tracking-wider uppercase">{t("col_time")}</TableHead>
                    <TableHead className="text-[10px] tracking-wider uppercase">{t("col_grounding")}</TableHead>
                    <TableHead className="text-[10px] tracking-wider uppercase">{t("cost_label")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {paperIds.map((pid) => {
                    const s = stats[pid];
                    const ps = perPaperStats[pid];
                    const rate = s && s.total_citations ? s.verified_citations / s.total_citations : null;
                    const isContingency = ps?.status === "contingency";
                    return (
                      <TableRow key={pid} className="transition-colors hover:bg-primary/[0.03]">
                        <TableCell>
                          <Button variant="link" className="h-auto p-0 font-semibold" onClick={() => onOpenPaper(pid)}>
                            {paperLabel(pid)}
                          </Button>
                        </TableCell>
                        <TableCell>
                          {isContingency ? (
                            <ContingencyBadge t={t} title={ps?.error_cause || undefined} />
                          ) : (
                            <Badge variant="outline" className="rounded-full border-emerald-500/30 bg-emerald-500/10 font-normal text-emerald-700 dark:text-emerald-300">
                              {t("status_ok")}
                            </Badge>
                          )}
                        </TableCell>
                        <TableCell>{perPaper[pid] != null ? formatSeconds(perPaper[pid]) : t("no_data")}</TableCell>
                        <TableCell>
                          {s && s.total_citations ? (
                            <div className="flex min-w-52 items-center gap-2">
                              <Progress value={(rate || 0) * 100} className="h-2 w-24 [&>[data-slot=progress-indicator]]:bg-emerald-500" />
                              <span className="text-xs">{s.verified_citations}/{s.total_citations} ({formatPercent(rate)})</span>
                            </div>
                          ) : (
                            <Badge variant="outline" className="font-normal text-muted-foreground">{t("no_data")}</Badge>
                          )}
                        </TableCell>
                        <TableCell className="text-xs text-muted-foreground">{formatCost(ps?.cost_usd)}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
