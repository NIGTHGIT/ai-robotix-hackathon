import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  CircleDollarSign,
  Clock,
  Cpu,
  History,
  Loader2,
  Upload,
} from "lucide-react";
import type { DashboardData, RunStatus } from "../types";
import type { TFunc } from "../i18n";
import { apiFetch } from "../lib/api";
import { formatCost, formatNumber, formatSeconds, safeArray } from "../lib/format";
import { ContingencyBadge } from "../components/Badge";
import { cn } from "@/lib/utils";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";

interface Props {
  t: TFunc;
  onOpenPaper: (id: string) => void;
  onFinished: () => void;
  runId?: string;
  dashboard?: DashboardData | null;
  runStatus?: "running" | "completed" | "failed";
}

const STAGE_KEYS = ["stage_index", "stage_data", "stage_draft", "stage_critic", "stage_verify", "stage_done"] as const;

/** Approximate active stage from the global run stage (the pipeline reports coarse stages). */
function activeStageIndex(stage?: string): number {
  switch (stage) {
    case "indexing": return 0;
    case "reviewing": return 2;
    case "summarizing": return 4;
    case "done": return 5;
    default: return 0;
  }
}

function paperStatusLabel(t: TFunc, status: string): string {
  const map: Record<string, string> = {
    indexing: "status_indexing",
    processing: "status_processing",
    reviewing: "status_reviewing",
    done: "status_done",
    queued: "status_queued",
  };
  return t(map[status] || "status_processing");
}

function Stat({ icon: Icon, label, value, tone }: { icon: typeof Clock; label: string; value: string; tone: string }) {
  return (
    <div className="rounded-xl border border-border/60 bg-background/40 p-3">
      <div className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
        <span className={cn("flex size-6 items-center justify-center rounded-md border", tone)}>
          <Icon className="size-3.5" aria-hidden="true" />
        </span>
        {label}
      </div>
      <div className="mt-1.5 text-lg font-bold tracking-tight">{value}</div>
    </div>
  );
}

export function RunView({ t, onOpenPaper, onFinished, runId, dashboard, runStatus }: Props) {
  const [status, setStatus] = useState<RunStatus | null>(null);
  const [dash, setDash] = useState<DashboardData | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const finishedRef = useRef(false);
  const onFinishedRef = useRef(onFinished);
  onFinishedRef.current = onFinished;

  const historical = Boolean(runId && runId !== "current");
  const liveHistorical = historical && runStatus === "running";

  useEffect(() => {
    if (historical && !liveHistorical) return;
    let active = true;
    const runQuery = historical ? `?run=${encodeURIComponent(runId || "")}` : "";
    const poll = async () => {
      try {
        const [sRes, dRes] = await Promise.all([apiFetch(`/api/status${runQuery}`), apiFetch(`/api/dashboard${runQuery}`)]);
        if (!active) return;
        if (!sRes.ok || !dRes.ok) throw new Error(`HTTP ${sRes.status}/${dRes.status}`);
        const sJson: RunStatus = await sRes.json();
        const dJson: DashboardData = await dRes.json();
        setStatus(sJson);
        setDash(dJson);
        setFetchError(null);
        if (!sJson.running && sJson.stage === "done" && !finishedRef.current && (!historical || runStatus === "running")) {
          finishedRef.current = true;
          onFinishedRef.current();
        }
        if (sJson.running) finishedRef.current = false;
      } catch (err) {
        if (active) setFetchError(err instanceof Error ? err.message : "Network error");
      }
    };
    poll();
    const timer = window.setInterval(poll, 1000);
    return () => { active = false; window.clearInterval(timer); };
  }, [historical, liveHistorical, runId, runStatus]);

  const staticHistorical = historical && !liveHistorical;
  const effectiveDash = staticHistorical ? dashboard || null : dash || dashboard || null;
  const metrics = effectiveDash?.metrics || {};
  const paperCount = metrics.papers_count ?? (effectiveDash?.papers?.length || Object.keys(metrics.per_paper || {}).length || 0);

  const historicalPaperStatuses: Record<string, string> = {};
  if (historical) {
    Object.keys(metrics.per_paper || {}).forEach((pid) => {
      historicalPaperStatuses[pid] = metrics.per_paper?.[pid]?.status === "contingency" ? "contingency" : "done";
    });
    safeArray(effectiveDash?.papers).forEach((p) => {
      historicalPaperStatuses[p.paper_id] = p.audit_status === "contingency" ? "contingency" : "done";
    });
  }

  const resolvedMode =
    metrics.mode ||
    (effectiveDash?.active_provider ? `${effectiveDash.active_provider}:${effectiveDash.active_model || ""}`.replace(/:$/, "") : "");

  const statusView: RunStatus | null = staticHistorical
    ? {
        running: false,
        source: "",
        mode: resolvedMode,
        stage: runStatus === "failed" ? "error" : "done",
        status_message: runStatus === "failed" ? t("run_finished_with_failures") : t("run_historical_note"),
        current_paper: null,
        completed_papers: metrics.papers_completed ?? paperCount,
        total_papers: paperCount,
        progress_pct: 100,
        elapsed_seconds: metrics.elapsed_seconds ?? metrics.wall_time_seconds ?? 0,
        paper_statuses: historicalPaperStatuses,
        last_error: null,
      }
    : status;

  const papers = Object.entries(statusView?.paper_statuses || {});
  const running = Boolean(statusView?.running);
  const finished = staticHistorical || (!running && statusView?.stage === "done");
  const activeIdx = activeStageIndex(statusView?.stage);
  const showTotals = finished && (metrics.input_tokens != null || metrics.cost_usd != null);
  const failedCount = Math.max(runStatus === "failed" ? 1 : 0, metrics.papers_failed ?? 0, Object.values(metrics.per_paper || {}).filter((v) => v.status === "contingency").length);
  const totalCount = metrics.papers_count ?? (papers.length || statusView?.total_papers || 0);
  const completedCount = metrics.papers_completed ?? Math.max(totalCount - failedCount, 0);
  const progressPct = staticHistorical ? 100 : (statusView?.progress_pct ?? 0);
  const progressLabel = staticHistorical
    ? t("run_attempt_finished")
    : running && statusView?.stage === "summarizing"
      ? t("run_finalizing_collection", { done: statusView?.completed_papers ?? 0, total: statusView?.total_papers ?? 0 })
      : t("run_progress", { done: statusView?.completed_papers ?? 0, total: statusView?.total_papers ?? 0 });

  return (
    <div className="space-y-4">
      <Card className="hero-panel gap-4 overflow-hidden py-0">
        <CardContent className="p-5 sm:p-6">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0">
              <div className="inline-flex items-center gap-2 rounded-full border border-primary/25 bg-primary/10 px-2.5 py-1 text-[10px] font-semibold tracking-[0.16em] text-primary uppercase">
                {staticHistorical ? <History className="size-3" aria-hidden="true" /> : <Loader2 className={cn("size-3", running && "animate-spin")} aria-hidden="true" />}
                {staticHistorical ? t("run_historical_badge") : t("run_title")}
              </div>
              <h1 className="mt-2 text-2xl font-bold tracking-tight sm:text-3xl">
                <span className="text-gradient">{t("run_title")}</span>
              </h1>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Badge variant="secondary" className="font-mono text-[11px] font-normal">
                  {statusView?.mode || (staticHistorical ? t("run_historical_badge") : "idle")}
                </Badge>
                {staticHistorical && statusView?.mode && (
                  <Badge variant="outline" className="text-[11px] font-normal">
                    {t("run_historical_badge")}
                  </Badge>
                )}
                {running && <Badge variant="outline" className="gap-1.5 rounded-full border-emerald-500/30 bg-emerald-500/10 font-normal text-emerald-700 dark:text-emerald-300"><span className="size-1.5 rounded-full bg-emerald-500 animate-pulse-soft" aria-hidden="true" /> Live</Badge>}
                {finished && !running && (
                  <Badge
                    variant="outline"
                    className={cn(
                      "rounded-full font-normal",
                      failedCount > 0
                        ? "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                        : "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
                    )}
                  >
                    {failedCount > 0 ? t("run_finished_with_failures") : t("run_finished")}
                  </Badge>
                )}
              </div>
            </div>
            <div className="text-right text-sm text-muted-foreground">
              <div className="font-mono text-xs">{formatSeconds(statusView?.elapsed_seconds)}</div>
              <div className="mt-1 text-[11px]">{progressLabel}</div>
            </div>
          </div>

          <div className="mt-5">
            <div className="mb-1.5 flex items-center justify-between text-[11px] font-medium">
              <span className="text-muted-foreground">{progressLabel}</span>
              <span className="font-mono">{Math.round(progressPct)}%</span>
            </div>
            <Progress
              value={progressPct}
              aria-label={t("run_progress", { done: statusView?.completed_papers ?? 0, total: statusView?.total_papers ?? 0 })}
              className={cn(
                "h-2.5",
                finished && failedCount === 0 && "[&>[data-slot=progress-indicator]]:bg-gradient-to-r [&>[data-slot=progress-indicator]]:from-emerald-500 [&>[data-slot=progress-indicator]]:to-cyan-400",
                finished && failedCount > 0 && "[&>[data-slot=progress-indicator]]:bg-amber-500",
              )}
            />
          </div>

          <ol className="mt-4 flex flex-wrap gap-1.5" aria-label={t("run_title")}>
            {STAGE_KEYS.map((key, idx) => {
              const state = finished || idx < activeIdx ? "done" : idx === activeIdx && running ? "current" : "pending";
              return (
                <li
                  key={key}
                  aria-current={state === "current" ? "step" : undefined}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[10px] font-medium transition-colors",
                    state === "done"
                      ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                      : state === "current"
                        ? "border-primary/30 bg-primary/10 text-primary"
                        : "border-border/60 bg-muted/40 text-muted-foreground",
                  )}
                >
                  <span className="font-mono text-[9px] opacity-70">{state === "done" ? "✓" : idx + 1}</span>
                  {t(key)}
                </li>
              );
            })}
          </ol>

          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat icon={Clock} label={t("run_time")} value={formatSeconds(statusView?.elapsed_seconds)} tone="border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-300" />
            <Stat icon={Cpu} label={t("run_tokens")} value={showTotals ? `${formatNumber(metrics.input_tokens)} / ${formatNumber(metrics.output_tokens)}` : "—"} tone="border-violet-500/25 bg-violet-500/10 text-violet-600 dark:text-violet-300" />
            <Stat icon={CircleDollarSign} label={t("run_cost")} value={showTotals ? formatCost(metrics.cost_usd) : "—"} tone="border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300" />
            <Stat icon={CheckCircle2} label={t("kpi_papers")} value={finished ? `${completedCount} / ${totalCount}` : `${statusView?.completed_papers ?? 0} / ${statusView?.total_papers ?? 0}`} tone="border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300" />
          </div>

          {showTotals && (metrics.total_retries != null || metrics.retry_wait_seconds != null) && (
            <div className="mt-3 flex flex-wrap gap-2 text-xs text-muted-foreground">
              <Badge variant="outline">Reintentos: {metrics.total_retries ?? 0}</Badge>
              <Badge variant="outline">Espera en reintentos/límite: {formatSeconds(metrics.retry_wait_seconds)}</Badge>
              <Badge variant="outline">429s: {metrics.rate_limit_429_count ?? 0}</Badge>
            </div>
          )}

          {historical && !liveHistorical && (
            <Alert variant="info" className="mt-4 py-2.5">
              <History className="size-4" aria-hidden="true" />
              <AlertDescription className="text-xs">{t("run_historical_hint")}</AlertDescription>
            </Alert>
          )}

          {finished && failedCount > 0 && (
            <Alert variant="warning" className="mt-4">
              <AlertTriangle className="size-4" aria-hidden="true" />
              <AlertTitle>{t("contingency_run_summary", { failed: failedCount, total: totalCount })}</AlertTitle>
              <AlertDescription>{t("contingency_run_hint")}</AlertDescription>
            </Alert>
          )}

          {statusView?.last_error && (
            <Alert variant="destructive" className="mt-4">
              <AlertTitle>{t("run_error_title")}</AlertTitle>
              <AlertDescription>{statusView.last_error}</AlertDescription>
            </Alert>
          )}
          {fetchError && (
            <Alert variant="warning" className="mt-4">
              <AlertDescription>{fetchError}</AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      {papers.length === 0 ? (
        <Card className="py-10 text-center">
          <CardContent className="px-6">
            <span className="mx-auto flex size-12 items-center justify-center rounded-2xl border border-primary/20 bg-primary/10 text-primary">
              <Upload className="size-5" aria-hidden="true" />
            </span>
            <p className="mt-3 text-sm font-semibold">{running ? t("run_preparing") : t("run_idle")}</p>
            <p className="mt-1 text-xs text-muted-foreground">{t("run_idle_hint")}</p>
            {!running && (
              <Button asChild className="mt-4">
                <a href="#/upload"><Upload className="size-4" /> {t("nav_upload")}</a>
              </Button>
            )}
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {papers.map(([pid, st], idx) => {
            const isDone = st === "done" || st === "contingency";
            const isCurrent = statusView?.current_paper === pid && !isDone;
            const ready = finished ? safeArray(effectiveDash?.papers).find((p) => p.paper_id === pid) : undefined;
            const stat = finished ? metrics.per_paper?.[pid] : undefined;
            const isContingency = stat?.status === "contingency" || ready?.audit_status === "contingency" || st === "contingency";
            const paperActiveIdx = isDone ? STAGE_KEYS.length : isCurrent ? Math.max(activeIdx, 1) : 0;
            return (
              <Card key={pid} className="card-hover gap-3 py-4">
                <CardContent className="px-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-3">
                      <span className="hidden size-8 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-muted/45 font-mono text-[10px] font-semibold text-muted-foreground sm:flex">
                        {String(idx + 1).padStart(2, "0")}
                      </span>
                      <strong className="truncate text-sm">{pid}</strong>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {stat?.cost_usd != null && (
                        <Badge variant="outline" className="font-mono text-[11px] font-normal">
                          {formatCost(stat.cost_usd)}
                        </Badge>
                      )}
                      {stat?.elapsed_seconds != null && (
                        <Badge variant="outline" className="font-mono text-[11px] font-normal text-muted-foreground">
                          {formatSeconds(stat.elapsed_seconds)}
                        </Badge>
                      )}
                      {stat?.input_tokens != null && (
                        <Badge variant="secondary" className="hidden font-mono text-[10px] font-normal sm:inline-flex">
                          {formatNumber(stat.input_tokens)} / {formatNumber(stat.output_tokens)} tok
                        </Badge>
                      )}
                      {isContingency && <ContingencyBadge t={t} title={stat?.error_cause || undefined} />}
                      {finished && ready ? (
                        <Button size="sm" className="gap-1.5" onClick={() => onOpenPaper(pid)}>
                          {t("run_open_dossier")}
                        </Button>
                      ) : isDone ? (
                        <Badge variant="secondary" className="rounded-full font-normal">
                          {running ? t("run_dossier_waiting") : t("run_preparing")}
                        </Badge>
                      ) : (
                        <Badge variant="secondary" className="rounded-full font-normal">
                          {running ? paperStatusLabel(t, st) : t("status_queued")}
                        </Badge>
                      )}
                    </div>
                  </div>
                  {isContingency ? (
                    <p className="mt-2.5 text-xs text-muted-foreground">
                      {stat?.error_cause ? t("contingency_cause", { cause: stat.error_cause }) : t("contingency_hint")} · {t("contingency_rerun")}
                    </p>
                  ) : (
                    <ol className="mt-2.5 flex flex-wrap gap-1.5" aria-label={t("run_title")}>
                      {STAGE_KEYS.map((key, stageIdx) => {
                        const state = isDone || stageIdx < paperActiveIdx ? "done" : stageIdx === paperActiveIdx && (isCurrent || running) ? "current" : "pending";
                        return (
                          <li
                            key={key}
                            aria-current={state === "current" ? "step" : undefined}
                            className={cn(
                              "rounded-full px-2.5 py-0.5 text-[11px] font-medium",
                              state === "done"
                                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                : state === "current"
                                  ? "bg-primary/15 text-primary"
                                  : "bg-muted text-muted-foreground",
                            )}
                          >
                            {t(key)}
                          </li>
                        );
                      })}
                    </ol>
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
