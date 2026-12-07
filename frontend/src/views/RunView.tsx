import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Clock, CircleDollarSign, Cpu, Upload } from "lucide-react";
import type { DashboardData, RunStatus } from "../types";
import type { TFunc } from "../i18n";
import { formatCost, formatNumber, formatSeconds, safeArray } from "../lib/format";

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

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h1 className="text-lg font-bold">
            {t("run_title")}
            <span className="ml-2 rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
              {status?.mode || "idle"}
            </span>
          </h1>
          <span className="text-sm text-slate-500 dark:text-slate-400">
            {t("run_progress", { done: status?.completed_papers ?? 0, total: status?.total_papers ?? 0 })} · {formatSeconds(status?.elapsed_seconds)}
          </span>
        </div>

        <div
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={status?.progress_pct ?? 0}
          aria-label={t("run_progress", { done: status?.completed_papers ?? 0, total: status?.total_papers ?? 0 })}
          className="my-4 h-2.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800"
        >
          <div className={`h-full transition-all ${finished ? "bg-emerald-500" : "bg-blue-600"}`} style={{ width: `${status?.progress_pct ?? 0}%` }} />
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg border border-slate-200 p-3 text-xs dark:border-slate-800">
            <div className="flex items-center gap-1.5 font-semibold text-slate-500 dark:text-slate-400"><Clock className="h-3.5 w-3.5" aria-hidden="true" /> {t("run_time")}</div>
            <div className="mt-1 text-lg font-bold">{formatSeconds(status?.elapsed_seconds)}</div>
          </div>
          <div className="rounded-lg border border-slate-200 p-3 text-xs dark:border-slate-800">
            <div className="flex items-center gap-1.5 font-semibold text-slate-500 dark:text-slate-400"><Cpu className="h-3.5 w-3.5" aria-hidden="true" /> {t("run_tokens")}</div>
            <div className="mt-1 text-lg font-bold">{showTotals ? `${formatNumber(metrics.input_tokens)} / ${formatNumber(metrics.output_tokens)}` : "—"}</div>
          </div>
          <div className="rounded-lg border border-slate-200 p-3 text-xs dark:border-slate-800">
            <div className="flex items-center gap-1.5 font-semibold text-slate-500 dark:text-slate-400"><CircleDollarSign className="h-3.5 w-3.5" aria-hidden="true" /> {t("run_cost")}</div>
            <div className="mt-1 text-lg font-bold">{showTotals ? formatCost(metrics.cost_usd) : "—"}</div>
          </div>
          <div className="rounded-lg border border-slate-200 p-3 text-xs dark:border-slate-800">
            <div className="flex items-center gap-1.5 font-semibold text-slate-500 dark:text-slate-400"><CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" /> {t("kpi_papers")}</div>
            <div className="mt-1 text-lg font-bold">{status?.completed_papers ?? 0} / {status?.total_papers ?? 0}</div>
          </div>
        </div>

        {status?.last_error && (
          <div role="alert" className="mt-4 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
            <strong>{t("run_error_title")}: </strong>{status.last_error}
          </div>
        )}
        {fetchError && (
          <div role="alert" className="mt-4 rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-800 dark:text-amber-200">
            {fetchError}
          </div>
        )}
      </div>

      {papers.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white p-6 text-center dark:border-slate-800 dark:bg-slate-900">
          <p className="text-sm font-semibold">{running ? t("run_preparing") : t("run_idle")}</p>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{t("run_idle_hint")}</p>
          {!running && (
            <a href="#/upload" className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950">
              <Upload className="h-3.5 w-3.5" aria-hidden="true" /> {t("nav_upload")}
            </a>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          {papers.map(([pid, st]) => {
            const isDone = st === "done";
            const isCurrent = status?.current_paper === pid && !isDone;
            const ready = safeArray(dash?.papers).find((p) => p.paper_id === pid);
            const rationale = (ready?.recommendation_rationale || "").toLowerCase();
            const allCannot = ready ? safeArray(ready.evidence_check).length > 0 && safeArray(ready.evidence_check).every((c) => c.verdict === "Cannot be assessed") : false;
            const isContingency = Boolean(ready) && (rationale.includes("fallback") || (allCannot && ready?.confidence === "Low"));
            const paperActiveIdx = isDone ? STAGE_KEYS.length : isCurrent ? Math.max(activeIdx, 1) : 0;
            return (
              <div key={pid} className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <strong className="text-sm">{pid}</strong>
                  <div className="flex items-center gap-2">
                    {isContingency && (
                      <span title={t("contingency_hint")} className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-xs font-semibold text-amber-700 dark:text-amber-300">
                        {t("contingency_badge")}
                      </span>
                    )}
                    {isDone ? (
                      <button
                        type="button"
                        onClick={() => onOpenPaper(pid)}
                        className="rounded-lg bg-blue-600 px-3 py-1 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950"
                      >
                        {t("run_open_dossier")}
                      </button>
                    ) : (
                      <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs dark:bg-slate-800">
                        {running ? paperStatusLabel(t, st) : t("status_queued")}
                      </span>
                    )}
                  </div>
                </div>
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
                              ? "bg-blue-500/15 text-blue-700 dark:text-blue-300"
                              : "bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400"
                        }`}
                      >
                        {t(key)}
                      </li>
                    );
                  })}
                </ol>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
