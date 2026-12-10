import { AlertTriangle, ArrowUpRight, Database, Download, FileQuestion, FileText, GitCompare, ListChecks, Network, Scale, ShieldCheck, Sparkles } from "lucide-react";
import type { DashboardData } from "../types";
import type { TFunc } from "../i18n";
import { ContingencyBadge, StatusBadge } from "../components/Badge";
import { downloadArtifact } from "../lib/api";
import { safeArray } from "../lib/format";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

interface Props {
  data: DashboardData;
  t: TFunc;
  runId: string;
  onOpenPaper: (id: string) => void;
  onToast: (msg: string, kind?: "info" | "success" | "error") => void;
}

/** Finds which paper ids are mentioned inside a free-text summary item. */
function papersMentioned(text: string, paperIds: string[]): string[] {
  const low = (text || "").toLowerCase();
  return paperIds.filter((id) => low.includes(id.toLowerCase()));
}

function LinkedItem({ text, paperIds, onOpenPaper }: { text: string; paperIds: string[]; onOpenPaper: (id: string) => void }) {
  const mentioned = papersMentioned(text, paperIds);
  return (
    <li className="group rounded-xl border border-border/60 bg-background/30 p-3 text-sm transition-colors hover:border-primary/25 hover:bg-primary/[0.03]">
      <div className="flex gap-2.5">
        <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary/60" aria-hidden="true" />
        <div className="min-w-0">
          <p className="leading-relaxed">{text}</p>
          {mentioned.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {mentioned.map((id) => (
                <Button key={id} variant="outline" size="sm" onClick={() => onOpenPaper(id)} className="h-6 gap-1 rounded-full px-2 font-mono text-[10px]">
                  {id}
                  <ArrowUpRight className="size-2.5" aria-hidden="true" />
                </Button>
              ))}
            </div>
          )}
        </div>
      </div>
    </li>
  );
}

export function SummaryView({ data, t, runId, onOpenPaper, onToast }: Props) {
  const download = async (ext: "md" | "json") => {
    const query = runId && runId !== "current" ? `?run=${encodeURIComponent(runId)}` : "";
    try {
      await downloadArtifact(`/api/export/collection.${ext}${query}`, `collection.${ext}`);
    } catch {
      onToast(t("download_error"), "error");
    }
  };
  const cs = data.collection_summary || {};
  const papers = safeArray(data.papers);
  const paperIds = papers.map((p) => p.paper_id);
  const conflicts = safeArray(cs.conflicting_findings);
  const shared = safeArray(cs.shared_data_studies);
  const further = safeArray(cs.further_evidence_needed);
  const verification = cs.verification_overview || {};
  const findingOverview = cs.finding_overview || {};
  const comparability = safeArray(cs.comparability_notes);
  const economics = safeArray(cs.economic_analysis_notes);
  const findingCount = Object.values(findingOverview).reduce((sum, count) => sum + count, 0);
  const hasPrecision =
    Object.keys(verification).length > 0 ||
    Object.keys(findingOverview).length > 0 ||
    comparability.length > 0 ||
    economics.length > 0;
  const precisionKpis = [
    {
      label: t("precision_verifications"),
      value: `${verification.executed ?? 0}/${verification.total ?? 0}`,
      icon: ShieldCheck,
      tone: "border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-300",
    },
    {
      label: t("precision_discrepancies"),
      value: String(verification.discrepancies ?? 0),
      icon: AlertTriangle,
      tone: "border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300",
    },
    {
      label: t("precision_inconclusive"),
      value: String(verification.inconclusive ?? 0),
      icon: FileQuestion,
      tone: "border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-300",
    },
    {
      label: t("precision_findings"),
      value: String(findingCount),
      icon: ListChecks,
      tone: "border-violet-500/25 bg-violet-500/10 text-violet-600 dark:text-violet-300",
    },
  ];

  const contingencyIds = new Set<string>();
  papers.forEach((p) => {
    if (p.audit_status === "contingency" || data.metrics?.per_paper?.[p.paper_id]?.status === "contingency") {
      contingencyIds.add(p.paper_id);
    }
  });
  const failed = Math.max(data.metrics?.papers_failed ?? 0, contingencyIds.size);
  const hasContingency = failed > 0;

  // Derive a paper x paper adjacency from the free-text shared-data items.
  const pairs = new Map<string, Set<string>>();
  shared.forEach((item) => {
    const ids = papersMentioned(item, paperIds);
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j++) {
        if (!pairs.has(ids[i])) pairs.set(ids[i], new Set());
        if (!pairs.has(ids[j])) pairs.set(ids[j], new Set());
        pairs.get(ids[i])!.add(ids[j]);
        pairs.get(ids[j])!.add(ids[i]);
      }
    }
  });
  const involved = Array.from(pairs.keys()).sort();
  const hasMatrix = involved.length > 0;
  const hasSummary = conflicts.length > 0 || shared.length > 0 || further.length > 0;

  const kpis = [
    {
      label: t("summary_kpi_conflicts"),
      value: String(conflicts.length),
      icon: AlertTriangle,
      tile: "border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300",
    },
    {
      label: t("summary_kpi_shared"),
      value: String(shared.length),
      icon: Database,
      tile: "border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-300",
    },
    {
      label: t("summary_kpi_further"),
      value: String(further.length),
      icon: FileQuestion,
      tile: "border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-300",
    },
    {
      label: t("summary_kpi_papers"),
      value: String(papers.length),
      icon: FileText,
      tile: "border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300",
    },
  ];

  const listBlock = (
    title: string,
    items: string[],
    emptyText: string,
    icon: typeof AlertTriangle,
    tone: string,
  ) => {
    const Icon = icon;
    return (
      <Card className="gap-3 py-5">
        <CardHeader className="px-5">
          <div className="flex items-center gap-3">
            <span className={`flex size-9 shrink-0 items-center justify-center rounded-xl border ${tone}`}>
              <Icon className="size-4" aria-hidden="true" />
            </span>
            <CardTitle className="flex-1 text-base">{title}</CardTitle>
            <Badge variant="secondary" className="font-mono text-[11px]">{items.length}</Badge>
          </div>
        </CardHeader>
        <CardContent className="px-5">
          {items.length ? (
            <ul className="space-y-2">
              {items.map((x, i) => <LinkedItem key={i} text={x} paperIds={paperIds} onOpenPaper={onOpenPaper} />)}
            </ul>
          ) : (
            <div className="rounded-xl border border-dashed border-border/70 bg-muted/20 px-4 py-6 text-center">
              <ShieldCheck className="mx-auto size-6 text-emerald-500/80" aria-hidden="true" />
              <p className="mt-2 text-xs text-muted-foreground">{emptyText}</p>
            </div>
          )}
        </CardContent>
      </Card>
    );
  };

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
              <span className="text-gradient">{t("summary_title")}</span>
            </h1>
            <p className="mt-3 text-sm leading-relaxed text-muted-foreground sm:text-base">{t("summary_sub")}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={() => void download("md")} className="gap-1.5 rounded-xl bg-background/40 backdrop-blur">
              <Download className="size-4" /> {t("download_md")}
            </Button>
            <Button variant="outline" size="sm" onClick={() => void download("json")} className="gap-1.5 rounded-xl bg-background/40 backdrop-blur">
              <Download className="size-4" /> {t("download_json")}
            </Button>
          </div>
        </div>
        <div className="pointer-events-none absolute -top-28 -right-16 size-64 rounded-full bg-primary/20 blur-3xl animate-float-slow" aria-hidden="true" />
        <div className="pointer-events-none absolute -bottom-28 left-1/3 size-56 rounded-full bg-cyan-400/10 blur-3xl" aria-hidden="true" />
      </section>

      <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-4">
        {kpis.map(({ label, value, icon: Icon, tile }) => (
          <Card key={label} className="card-hover gap-1 py-4">
            <CardContent className="flex items-center justify-between gap-2 px-4">
              <div>
                <div className="text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">{label}</div>
                <div className="mt-1.5 text-2xl font-bold tracking-tight">{value}</div>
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
          <AlertDescription>{t("contingency_run_hint")}</AlertDescription>
        </Alert>
      )}

      {hasPrecision && (
        <Card className="gap-3 py-5">
          <CardHeader className="px-5">
            <div className="flex items-center gap-3">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-xl border border-primary/25 bg-primary/10 text-primary">
                <ShieldCheck className="size-4" aria-hidden="true" />
              </span>
              <div className="flex-1">
                <CardTitle className="text-base">{t("precision_title")}</CardTitle>
                <CardDescription>{t("precision_sub")}</CardDescription>
              </div>
              <Badge variant="secondary" className="font-mono text-[11px]">{verification.total ?? 0}</Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-4 px-5">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {precisionKpis.map(({ label, value, icon: Icon, tone }) => (
                <div key={label} className="rounded-xl border border-border/60 bg-background/30 p-3">
                  <div className="flex items-center gap-1.5 text-[9px] font-semibold tracking-[0.1em] text-muted-foreground uppercase">
                    <span className={`flex size-5 items-center justify-center rounded-md border ${tone}`}>
                      <Icon className="size-3" aria-hidden="true" />
                    </span>
                    <span className="truncate">{label}</span>
                  </div>
                  <div className="mt-1 text-xl font-bold tracking-tight">{value}</div>
                </div>
              ))}
            </div>
            <div className="grid items-start gap-3 md:grid-cols-2">
              <div className="rounded-xl border border-border/60 bg-background/30 p-3">
                <div className="flex items-center gap-2 text-xs font-semibold">
                  <ListChecks className="size-3.5 text-violet-500" aria-hidden="true" />
                  {t("precision_findings")}
                </div>
                {Object.keys(findingOverview).length > 0 ? (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {Object.entries(findingOverview).sort(([a], [b]) => a.localeCompare(b)).map(([type, count]) => (
                      <Badge key={type} variant="outline" className="rounded-full text-[10px] font-normal">
                        {type}: {count}
                      </Badge>
                    ))}
                  </div>
                ) : (
                  <p className="mt-2 text-xs text-muted-foreground">{t("precision_empty")}</p>
                )}
              </div>
              <div className="rounded-xl border border-border/60 bg-background/30 p-3">
                <div className="flex items-center gap-2 text-xs font-semibold">
                  <GitCompare className="size-3.5 text-cyan-500" aria-hidden="true" />
                  {t("precision_comparisons")}
                </div>
                {comparability.length > 0 ? (
                  <ul className="mt-2 space-y-1 text-[11px] leading-relaxed text-muted-foreground">
                    {comparability.slice(0, 5).map((note, idx) => (
                      <li key={idx} className="line-clamp-3">{note}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="mt-2 text-xs text-muted-foreground">{t("precision_empty")}</p>
                )}
              </div>
            </div>
            {economics.length > 0 && (
              <div className="rounded-xl border border-border/60 bg-background/30 p-3">
                <div className="flex items-center gap-2 text-xs font-semibold">
                  <Scale className="size-3.5 text-amber-500" aria-hidden="true" />
                  {t("precision_economics")}
                </div>
                <ul className="mt-2 space-y-1 text-[11px] leading-relaxed text-muted-foreground">
                  {economics.slice(0, 5).map((note, idx) => <li key={idx} className="line-clamp-3">{note}</li>)}
                </ul>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {!hasSummary ? (
        <Card className="py-10 text-center">
          <CardContent className="px-6">
            <span className="mx-auto flex size-12 items-center justify-center rounded-2xl border border-primary/20 bg-primary/10 text-primary">
              <Network className="size-5" aria-hidden="true" />
            </span>
            <p className="mt-3 text-sm font-semibold">{t("summary_empty_title")}</p>
            <p className="mt-1 text-xs text-muted-foreground">{t("summary_empty_body")}</p>
          </CardContent>
        </Card>
      ) : (
        <>
          <div className="grid items-start gap-4 md:grid-cols-2">
            {listBlock(t("conflicts_title"), conflicts, t("summary_no_conflicts"), AlertTriangle, "border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300")}
            {listBlock(t("further_title"), further, t("summary_no_further"), FileQuestion, "border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-300")}
          </div>

          <Card className="gap-3 py-5">
            <CardHeader className="px-5">
              <div className="flex items-center gap-3">
                <span className="flex size-9 shrink-0 items-center justify-center rounded-xl border border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-300">
                  <Network className="size-4" aria-hidden="true" />
                </span>
                <div className="flex-1">
                  <CardTitle className="text-base">{t("shared_title")}</CardTitle>
                  <CardDescription>{t("shared_matrix_caption")}</CardDescription>
                </div>
                <Badge variant="secondary" className="font-mono text-[11px]">{shared.length}</Badge>
              </div>
            </CardHeader>
            <CardContent className="space-y-4 px-5">
              {shared.length ? (
                <>
                  <ul className="space-y-2">
                    {shared.map((x, i) => <LinkedItem key={i} text={x} paperIds={paperIds} onOpenPaper={onOpenPaper} />)}
                  </ul>
                  {hasMatrix ? (
                    <div className="overflow-x-auto rounded-xl border border-border/60 bg-background/25 p-3">
                      <Table className="w-auto">
                        <TableHeader>
                          <TableRow className="hover:bg-transparent">
                            <TableHead>{t("matrix_paper")}</TableHead>
                            {involved.map((id) => (
                              <TableHead key={id} className="font-mono text-[10px]" title={id}>{id.slice(0, 8)}</TableHead>
                            ))}
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {involved.map((row) => (
                            <TableRow key={row}>
                              <TableHead scope="row" className="font-mono text-[11px] font-semibold normal-case" title={row}>{row}</TableHead>
                              {involved.map((col) => (
                                <TableCell key={col} className="text-center">
                                  {row === col ? (
                                    <span className="text-muted-foreground/30" aria-hidden="true">·</span>
                                  ) : pairs.get(row)?.has(col) ? (
                                    <span
                                      className="inline-block size-2.5 rounded-[3px] bg-gradient-to-br from-primary to-cyan-400 shadow-sm"
                                      aria-label={`${row} ↔ ${col}`}
                                    />
                                  ) : (
                                    <span className="inline-block size-2.5 rounded-[3px] border border-border/70 bg-muted/30" aria-hidden="true" />
                                  )}
                                </TableCell>
                              ))}
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                      <div className="mt-3 flex flex-wrap gap-4 text-[10px] text-muted-foreground">
                        <span className="inline-flex items-center gap-1.5">
                          <span className="inline-block size-2.5 rounded-[3px] bg-gradient-to-br from-primary to-cyan-400" aria-hidden="true" />
                          {t("summary_matrix_legend_shared")}
                        </span>
                        <span className="inline-flex items-center gap-1.5">
                          <span className="inline-block size-2.5 rounded-[3px] border border-border/70 bg-muted/30" aria-hidden="true" />
                          {t("summary_matrix_legend_none")}
                        </span>
                      </div>
                    </div>
                  ) : (
                    <p className="text-xs text-muted-foreground">{t("matrix_none")}</p>
                  )}
                </>
              ) : (
                <div className="rounded-xl border border-dashed border-border/70 bg-muted/20 px-4 py-6 text-center">
                  <ShieldCheck className="mx-auto size-6 text-emerald-500/80" aria-hidden="true" />
                  <p className="mt-2 text-xs text-muted-foreground">{t("summary_no_shared")}</p>
                </div>
              )}
            </CardContent>
          </Card>
        </>
      )}

      {papers.length > 0 && (
        <Card className="gap-3 py-5">
          <CardHeader className="px-5">
            <div className="flex items-center gap-3">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-xl border border-border/70 bg-muted/50 text-muted-foreground">
                <FileText className="size-4" aria-hidden="true" />
              </span>
              <div className="flex-1">
                <CardTitle className="text-base">{t("nav_collection")}</CardTitle>
                <CardDescription>{t("table_caption")}</CardDescription>
              </div>
              <Badge variant="secondary" className="font-mono text-[11px]">{papers.length}</Badge>
            </div>
          </CardHeader>
          <CardContent className="px-5">
            <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead className="text-[10px] tracking-wider uppercase">{t("col_paper")}</TableHead>
                  <TableHead className="text-[10px] tracking-wider uppercase">{t("col_rec")}</TableHead>
                  <TableHead className="text-[10px] tracking-wider uppercase">{t("problems_found")}</TableHead>
                  <TableHead className="w-10"><span className="sr-only">{t("next")}</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {papers.map((p) => (
                  <TableRow
                    key={p.paper_id}
                    tabIndex={0}
                    onClick={() => onOpenPaper(p.paper_id)}
                    onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpenPaper(p.paper_id); } }}
                    className="group cursor-pointer transition-colors hover:bg-primary/[0.04] focus-visible:bg-muted/50"
                  >
                    <TableCell className="py-3">
                      <div className="font-semibold transition-colors group-hover:text-primary">{p.paper_id}</div>
                    </TableCell>
                    <TableCell>
                      {contingencyIds.has(p.paper_id) ? <ContingencyBadge t={t} /> : <StatusBadge label={p.recommendation} t={t} kind="recommendation" />}
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary" className="font-mono">{safeArray(p.reporting_gaps?.documented_problems).length}</Badge>
                    </TableCell>
                    <TableCell>
                      <span className="flex size-7 items-center justify-center rounded-full border border-transparent text-muted-foreground transition-all group-hover:border-primary/30 group-hover:bg-primary/10 group-hover:text-primary">
                        <ArrowUpRight className="size-3.5" aria-hidden="true" />
                      </span>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
