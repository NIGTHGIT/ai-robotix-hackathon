import type { DashboardData } from "../types";

interface Props {
  data: DashboardData;
  t: (k: string) => string;
  onOpenPaper: (id: string) => void;
}

export function MetricsView({ data, t, onOpenPaper }: Props) {
  const m = data.metrics || {};
  const perPaper = m.per_paper_seconds || {};
  const stats = m.grounding_stats || {};

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-5">
        {[
          ["Modelo", m.model || m.mode || "-"],
          ["Proveedor", m.provider || "Offline"],
          ["Tokens (In / Out)", `${m.input_tokens ?? 0} / ${m.output_tokens ?? 0}`],
          [t("kpi_cost"), `$${m.cost_usd ?? 0}`],
          ["Cache hits", String(m.cache_hits ?? 0)],
        ].map(([label, val]) => (
          <div key={label} className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs dark:border-slate-800 dark:bg-slate-900">
            <div className="text-[11px] font-semibold tracking-wider text-slate-500 uppercase dark:text-slate-400">{label}</div>
            <div className="mt-1 text-base font-bold">{val}</div>
          </div>
        ))}
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-3 text-base font-bold">Detalle por paper</h2>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800">
                <th className="px-3 py-2">Paper</th>
                <th className="px-3 py-2">Tiempo</th>
                <th className="px-3 py-2">Grounding rate</th>
              </tr>
            </thead>
            <tbody>
              {Object.keys(stats).map((pid) => {
                const s = stats[pid];
                const g = s.total_citations ? `${s.verified_citations}/${s.total_citations} (${Math.round(s.grounding_rate * 100)}%)` : "100%";
                return (
                  <tr key={pid} className="border-b border-slate-100 dark:border-slate-800/70">
                    <td className="px-3 py-2.5">
                      <button type="button" onClick={() => onOpenPaper(pid)} className="font-semibold text-blue-600 hover:underline dark:text-blue-400">
                        {pid}
                      </button>
                    </td>
                    <td className="px-3 py-2.5">{perPaper[pid] ?? "-"}s</td>
                    <td className="px-3 py-2.5">{g}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

