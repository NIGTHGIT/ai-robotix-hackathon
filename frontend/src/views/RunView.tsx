import { useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, CircleDollarSign, Clock, Cpu, Loader2, Upload } from "lucide-react";
import type { DashboardData, RunStatus } from "../types";
import type { TFunc } from "../i18n";
import { formatCost, formatNumber, formatSeconds, safeArray } from "../lib/format";
import { ContingencyBadge } from "../components/Badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";

interface Props {
  t: TFunc;
  onOpenPaper: (id: string) => void;
  onFinished: () => void;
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

function Stat({ icon: Icon, label, value }: { icon: typeof Clock; label: string; value: string }) {
  return (
    <div className="rounded-lg border p-3">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-muted-foreground">
        <Icon className="size-3.5" aria-hidden="true" /> {label}
      </div>
      <div className="mt-1 text-lg font-bold">{value}</div>
    </div>
  );
}

export function RunView({ t, onOpenPaper, onFinished }: Props) {
  const [status, setStatus] = useState<RunStatus | null>(null);
  const [dash, setDash] = useState<DashboardData | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const finishedRef = useRef(false);
  const onFinishedRef = useRef(onFinished);
  onFinishedRef.current = onFinished;

  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const [sRes, dRes] = await Promise.all([fetch("/api/status"), fetch("/api/dashboard")]);
        if (!active) return;
        if (!sRes.ok || !dRes.ok) throw new Error(`HTTP ${sRes.status}/${dRes.status}`);
        const sJson: RunStatus = await sRes.json();
        const dJson: DashboardData = await dRes.json();
        setStatus(sJson);
        setDash(dJson);
        setFetchError(null);
        if (!sJson.running && sJson.stage === "done" && !finishedRef.current) {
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
  }, []);

  const papers = Object.entries(status?.paper_statuses || {});
  const running = Boolean(status?.running);
  const finished = !running && status?.stage === "done";
  const activeIdx = activeStageIndex(status?.stage);
  const metrics = dash?.metrics || {};
  const showTotals = finished && (metrics.input_tokens != null || metrics.cost_usd != null);
  const failedCount = Math.max(metrics.papers_failed ?? 0, Object.values(metrics.per_paper || {}).filter((v) => v.status === "contingency").length);
  const totalCount = metrics.papers_count ?? (papers.length || status?.total_papers || 0);
  const completedCount = metrics.papers_completed ?? Math.max(totalCount - failedCount, 0);

  return (
    <div className="space-y-4">
      <Card className="gap-4 py-5">
        <CardHeader className="px-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle className="flex items-center gap-2 text-lg">
              {t("run_title")}
              <Badge variant="secondary" className="font-mono text-[11px] font-normal">{status?.mode || "idle"}</Badge>
              {running && <Loader2 className="size-4 animate-spin text-primary" aria-hidden="true" />}
            </CardTitle>
            <span className="text-sm text-muted-foreground">
              {t("run_progress", { done: status?.completed_papers ?? 0, total: status?.total_papers ?? 0 })} · {formatSeconds(status?.elapsed_seconds)}
            </span>
          </div>
        </CardHeader>
        <CardContent className="space-y-4 px-5">
          <Progress
            value={status?.progress_pct ?? 0}
            aria-label={t("run_progress", { done: status?.completed_papers ?? 0, total: status?.total_papers ?? 0 })}
            className={finished ? "[&>[data-slot=progress-indicator]]:bg-emerald-500" : undefined}
          />
          {status?.status_message && (
            <div className="rounded-lg border bg-muted/40 px-3 py-2 text-xs font-medium text-foreground">
              {status.status_message}
            </div>
          )}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat icon={Clock} label={t("run_time")} value={formatSeconds(status?.elapsed_seconds)} />
            <Stat icon={Cpu} label={t("run_tokens")} value={showTotals ? `${formatNumber(metrics.input_tokens)} / ${formatNumber(metrics.output_tokens)}` : "—"} />
            <Stat icon={CircleDollarSign} label={t("run_cost")} value={showTotals ? formatCost(metrics.cost_usd) : "—"} />
            <Stat icon={CheckCircle2} label={t("kpi_papers")} value={finished ? `${completedCount} / ${totalCount}` : `${status?.completed_papers ?? 0} / ${status?.total_papers ?? 0}`} />
          </div>
          {showTotals && (metrics.total_retries != null || metrics.retry_wait_seconds != null) && (
            <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
              <Badge variant="outline">Reintentos: {metrics.total_retries ?? 0}</Badge>
              <Badge variant="outline">Espera en reintentos/límite: {formatSeconds(metrics.retry_wait_seconds)}</Badge>
              <Badge variant="outline">429s: {metrics.rate_limit_429_count ?? 0}</Badge>
            </div>
          )}

          {finished && failedCount > 0 && (
            <Alert variant="warning">
              <AlertTriangle className="size-4" aria-hidden="true" />
              <AlertTitle>
                {t("contingency_run_summary", { failed: failedCount, total: totalCount })}
              </AlertTitle>
              <AlertDescription>{t("contingency_run_hint")}</AlertDescription>
            </Alert>
          )}

          {status?.last_error && (
            <Alert variant="destructive">
              <AlertTitle>{t("run_error_title")}</AlertTitle>
              <AlertDescription>{status.last_error}</AlertDescription>
            </Alert>
          )}
          {fetchError && (
            <Alert variant="warning">
              <AlertDescription>{fetchError}</AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      {papers.length === 0 ? (
        <Card className="py-10 text-center">
          <CardContent className="px-6">
            <p className="text-sm font-semibold">{running ? t("run_preparing") : t("run_idle")}</p>
            <p className="mt-1 text-xs text-muted-foreground">{t("run_idle_hint")}</p>
            {!running && (
              <Button asChild className="mt-3">
                <a href="#/upload"><Upload className="size-4" /> {t("nav_upload")}</a>
              </Button>
            )}
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {papers.map(([pid, st]) => {
            const isDone = st === "done";
            const isCurrent = status?.current_paper === pid && !isDone;
            const ready = safeArray(dash?.papers).find((p) => p.paper_id === pid);
            const stat = metrics.per_paper?.[pid];
            const isContingency = stat?.status === "contingency" || ready?.audit_status === "contingency";
            const paperActiveIdx = isDone ? STAGE_KEYS.length : isCurrent ? Math.max(activeIdx, 1) : 0;
            return (
              <Card key={pid} className="gap-3 py-4">
                <CardContent className="px-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <strong className="text-sm">{pid}</strong>
                    <div className="flex items-center gap-2">
                      {isContingency && <ContingencyBadge t={t} title={stat?.error_cause || undefined} />}
                      {isDone ? (
                        <Button size="sm" onClick={() => onOpenPaper(pid)}>{t("run_open_dossier")}</Button>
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
                      {STAGE_KEYS.map((key, idx) => {
                        const state = isDone || idx < paperActiveIdx ? "done" : idx === paperActiveIdx && (isCurrent || running) ? "current" : "pending";
                        return (
                          <li
                            key={key}
                            aria-current={state === "current" ? "step" : undefined}
                            className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                              state === "done"
                                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                : state === "current"
                                  ? "bg-primary/15 text-primary"
                                  : "bg-muted text-muted-foreground"
                            }`}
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
