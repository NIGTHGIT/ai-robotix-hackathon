import type { DashboardData } from "../types";
import type { TFunc } from "../i18n";
import { formatCost, formatNumber, formatPercent, formatSeconds } from "../lib/format";
import { ContingencyBadge } from "../components/Badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

interface Props {
  data: DashboardData;
  t: TFunc;
  onOpenPaper: (id: string) => void;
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
  const groundingPct = totalCit ? `${((verCit / totalCit) * 100).toFixed(1)}%` : t("no_data");
  const hasMetrics = Boolean(m.model || m.mode || paperIds.length || m.cost_usd != null);

  const cards: [string, string][] = [
    [t("model_label"), m.model || m.mode || "—"],
    [t("provider_label"), m.provider || t("offline")],
    [t("papers_completed_label"), `${completedCount} / ${totalCount}`],
    [t("tokens_label"), `${formatNumber(m.input_tokens)} / ${formatNumber(m.output_tokens)}`],
    [t("cost_label"), formatCost(m.cost_usd)],
    [t("cache_label"), t("cache_hits", { count: m.cache_hits ?? 0 })],
    [t("total_time_label"), m.elapsed_seconds != null ? formatSeconds(m.elapsed_seconds) : t("no_data")],
    [t("grounding_label"), groundingPct],
  ];

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-bold tracking-tight">{t("metrics_title")}</h1>

      <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-4">
        {cards.map(([label, val]) => (
          <Card key={label} className="gap-1 py-4">
            <CardContent className="px-4">
              <div className="text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">{label}</div>
              <div className="mt-1 truncate text-base font-bold" title={val}>{val}</div>
            </CardContent>
          </Card>
        ))}
      </div>

      <Card className="gap-3 py-5">
        <CardHeader className="px-5">
          <CardTitle className="text-base">{t("detail_per_paper")}</CardTitle>
        </CardHeader>
        <CardContent className="px-5">
          {!hasMetrics || paperIds.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("no_data")}</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("col_paper")}</TableHead>
                  <TableHead>{t("col_status")}</TableHead>
                  <TableHead>{t("col_time")}</TableHead>
                  <TableHead>{t("col_grounding")}</TableHead>
                  <TableHead>{t("cost_label")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {paperIds.map((pid) => {
                  const s = stats[pid];
                  const ps = perPaperStats[pid];
                  const rate = s && s.total_citations ? s.verified_citations / s.total_citations : null;
                  const isContingency = ps?.status === "contingency";
                  return (
                    <TableRow key={pid}>
                      <TableCell>
                        <Button variant="link" className="h-auto p-0 font-semibold" onClick={() => onOpenPaper(pid)}>
                          {pid}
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
          )}
        </CardContent>
      </Card>
    </div>
  );
}
