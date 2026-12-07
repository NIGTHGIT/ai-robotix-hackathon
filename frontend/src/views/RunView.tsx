import { useEffect, useState } from "react";
import type { DashboardData, RunStatus } from "../types";

interface Props {
  t: (k: string) => string;
  onOpenPaper: (id: string) => void;
  onFinished: () => void;
}

const STAGES = ["Indexar", "Verificar datos", "Redactar dossier", "Crítico", "Verificar citas", "Listo"];

export function RunView({ t, onOpenPaper, onFinished }: Props) {
  const [status, setStatus] = useState<RunStatus | null>(null);
  const [dash, setDash] = useState<DashboardData | null>(null);

  useEffect(() => {
    let active = true;
    const poll = async () => {
      const [sRes, dRes] = await Promise.all([fetch("/api/status"), fetch("/api/dashboard")]);
      if (!active) return;
      const sJson: RunStatus = await sRes.json();
      const dJson: DashboardData = await dRes.json();
      setStatus(sJson);
      setDash(dJson);
      if (!sJson.running && sJson.stage === "done") {
        onFinished();
      }
    };
    poll();
    const timer = setInterval(poll, 1000);
    return () => { active = false; clearInterval(timer); };
  }, []);

  const papers = Object.entries(status?.paper_statuses || {});

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-bold">{t("nav_run")} — {status?.mode || "idle"}</h2>
        <span className="text-sm text-slate-500">
          {status?.completed_papers ?? 0} / {status?.total_papers ?? 0} papers · {status?.elapsed_seconds ?? 0}s
        </span>
      </div>

      <div className="my-4 h-2.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
        <div className="h-full bg-blue-600 transition-all" style={{ width: `${status?.progress_pct ?? 0}%` }} />
      </div>

      {status?.last_error && (
        <div className="mb-4 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
          {status.last_error}
        </div>
      )}

      {papers.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-800/50 dark:text-slate-300">
          {status?.running ? "Preparando..." : "No hay ninguna ejecución activa."}
        </div>
      ) : (
        <div className="space-y-3">
          {papers.map(([pid, st]) => {
            const isDone = st === "done";
            const ready = (dash?.papers || []).find((p) => p.paper_id === pid);
            const isContingency = ready && (ready.recommendation_rationale || "").includes("fallback");
            return (
              <div key={pid} className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <strong className="text-sm">{pid}</strong>
                  <div className="flex items-center gap-2">
                    {isContingency && (
                      <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-xs font-semibold text-amber-700 dark:text-amber-300">
                        {t("contingency_badge")}
                      </span>
                    )}
                    {isDone ? (
                      <button
                        type="button"
                        onClick={() => onOpenPaper(pid)}
                        className="rounded-lg bg-blue-600 px-3 py-1 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950"
                      >
                        Abrir dossier
                      </button>
                    ) : (
                      <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs dark:bg-slate-800">{st}</span>
                    )}
                  </div>
                </div>
                <div className="mt-2.5 flex flex-wrap gap-1.5">
                  {STAGES.map((s, idx) => (
                    <span
                      key={s}
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                        isDone
                          ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                          : idx <= 2
                          ? "bg-blue-500/15 text-blue-700 dark:text-blue-300"
                          : "bg-slate-100 text-slate-500 dark:bg-slate-800"
                      }`}
                    >
                      {s}
                    </span>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

