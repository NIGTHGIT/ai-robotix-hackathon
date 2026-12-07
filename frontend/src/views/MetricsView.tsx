import type { DashboardData } from "../types";
import type { TFunc } from "../i18n";
import { formatCost, formatNumber, formatPercent, formatSeconds } from "../lib/format";

interface Props {
  data: DashboardData;
  t: TFunc;
  onOpenPaper: (id: string) => void;
}

export function MetricsView({ data, t, onOpenPaper }: Props) {
  const m = data.metrics || {};
  const perPaper = m.per_paper_seconds || {};
  const stats = m.grounding_stats || {};
  const paperIds = Array.from(new Set([...Object.keys(perPaper), ...Object.keys(stats)])).sort();

  let totalCit = 0;
  let verCit = 0;
  Object.values(stats).forEach((s) => { totalCit += s.total_citations || 0; verCit += s.verified_citations || 0; });
  const groundingPct = totalCit ? `${((verCit / totalCit) * 100).toFixed(1)}%` : t("no_data");
  const hasMetrics = Boolean(m.model || m.mode || paperIds.length || m.cost_usd != null);

  const cards: [string, string][] = [
    [t("model_label"), m.model || m.mode || "—"],
    [t("provider_label"), m.provider || t("offline")],
    [t("tokens_label"), `${formatNumber(m.input_tokens)} / ${formatNumber(m.output_tokens)}`],
    [t("cost_label"), formatCost(m.cost_usd)],
    [t("cache_label"), t("cache_hits", { count: m.cache_hits ?? 0 })],
    [t("total_time_label"), m.elapsed_seconds != null ? formatSeconds(m.elapsed_seconds) : t("no_data")],
    [t("grounding_label"), groundingPct],
  ];

  return (
    <div className="space-y-5">
      <h1 className="text-xl font-bold">{t("metrics_title")}</h1>

      <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-4">
        {cards.map(([label, val]) => (
          <div key={label} className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs dark:border-slate-800 dark:bg-slate-900">
            <div className="text-[11px] font-semibold tracking-wider text-slate-500 uppercase dark:text-slate-400">{label}</div>
            <div className="mt-1 truncate text-base font-bold" title={val}>{val}</div>
          </div>
        ))}
      </div>

      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-3 text-base font-bold">{t("detail_per_paper")}</h2>
        {!hasMetrics || paperIds.length === 0 ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">{t("no_data")}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800">
                  <th scope="col" className="px-3 py-2">{t("col_paper")}</th>
                  <th scope="col" className="px-3 py-2">{t("col_time")}</th>
                  <th scope="col" className="px-3 py-2">{t("col_grounding")}</th>
                  <th scope="col" className="px-3 py-2">{t("cost_label")}</th>
                </tr>
              </thead>
              <tbody>
                {paperIds.map((pid) => {
                  const s = stats[pid];
                  const rate = s && s.total_citations ? s.verified_citations / s.total_citations : null;
                  return (
                    <tr key={pid} className="border-b border-slate-100 dark:border-slate-800/70">
                      <td className="px-3 py-2.5">
                        <button type="button" onClick={() => onOpenPaper(pid)} className="font-semibold text-blue-600 hover:underline dark:text-blue-400">
                          {pid}
                        </button>
                      </td>
                      <td className="px-3 py-2.5">{perPaper[pid] != null ? formatSeconds(perPaper[pid]) : t("no_data")}</td>
                      <td className="px-3 py-2.5">
                        {s && s.total_citations ? (
                          <div className="flex items-center gap-2">
                            <div className="h-2 w-24 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800" aria-hidden="true">
                              <div className="h-full bg-emerald-500" style={{ width: `${(rate || 0) * 100}%` }} />
                            </div>
                            <span className="text-xs">{s.verified_citations}/{s.total_citations} ({formatPercent(rate)})</span>
                          </div>
                        ) : (
                          <span className="text-xs text-slate-500 dark:text-slate-400">{t("no_data")}</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-xs text-slate-500 dark:text-slate-400">{t("no_data")}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
