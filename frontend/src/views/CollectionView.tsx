import { useState } from "react";
import { Search } from "lucide-react";
import type { DashboardData } from "../types";
import { StatusBadge, statusKind } from "../components/Badge";

interface Props {
  data: DashboardData;
  t: (k: string) => string;
  onOpenPaper: (paperId: string) => void;
}

export function CollectionView({ data, t, onOpenPaper }: Props) {
  const [q, setQ] = useState("");
  const [rec, setRec] = useState("");
  const [verdict, setVerdict] = useState("");

  const papers = data.papers || [];
  const m = data.metrics || {};
  const stats = m.grounding_stats || {};

  let totalClaims = 0;
  let totalCit = 0;
  let verCit = 0;
  papers.forEach((p) => { totalClaims += (p.evidence_check || []).length; });
  Object.values(stats).forEach((s) => {
    totalCit += s.total_citations || 0;
    verCit += s.verified_citations || 0;
  });
  const groundPct = totalCit ? `${((verCit / totalCit) * 100).toFixed(1)}%` : "100%";

  const filtered = papers.filter((p) => {
    if (q && !p.paper_id.toLowerCase().includes(q.toLowerCase())) return false;
    if (rec && p.recommendation !== rec) return false;
    if (verdict && !(p.evidence_check || []).some((c) => c.verdict === verdict)) return false;
    return true;
  });

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-5">
        {[
          [t("kpi_papers"), String(papers.length)],
          [t("kpi_claims"), String(totalClaims)],
          [t("kpi_grounding"), groundPct],
          [t("kpi_time"), `${m.elapsed_seconds ?? "-"}s`],
          [t("kpi_cost"), `$${m.cost_usd ?? 0}`],
        ].map(([label, val]) => (
          <div key={label} className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs dark:border-slate-800 dark:bg-slate-900">
            <div className="text-[11px] font-semibold tracking-wider text-slate-500 uppercase dark:text-slate-400">{label}</div>
            <div className="mt-1 text-2xl font-bold">{val}</div>
          </div>
        ))}
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-4 flex flex-wrap gap-2.5">
          <div className="relative min-w-[220px] flex-1">
            <Search className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-slate-400" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder={t("search_ph")}
              className="w-full rounded-lg border border-slate-200 bg-slate-50 py-2 pr-3 pl-9 text-sm dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <select
            value={rec}
            onChange={(e) => setRec(e.target.value)}
            className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-800"
          >
            <option value="">{t("all_recs")}</option>
            {["Accept", "Minor revision", "Major revision", "Reject"].map((r) => (
              <option key={r} value={r}>{r}</option>
            ))}
          </select>
          <select
            value={verdict}
            onChange={(e) => setVerdict(e.target.value)}
            className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-800"
          >
            <option value="">{t("all_verdicts")}</option>
            {["Supported", "Partially supported", "Not supported", "Cannot be assessed"].map((v) => (
              <option key={v} value={v}>{v}</option>
            ))}
          </select>
        </div>

        {papers.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-800/50 dark:text-slate-300">
            {t("no_data")}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-xs tracking-wider text-slate-500 uppercase dark:border-slate-800 dark:text-slate-400">
                  <th className="px-3 py-2.5">{t("col_paper")}</th>
                  <th className="px-3 py-2.5">{t("col_rec")}</th>
                  <th className="px-3 py-2.5">{t("col_conf")}</th>
                  <th className="px-3 py-2.5">{t("col_verdicts")}</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((p) => {
                  const checks = p.evidence_check || [];
                  const counts = { supported: 0, partial: 0, not: 0, cannot: 0 };
                  checks.forEach((c) => { counts[statusKind(c.verdict)]++; });
                  const tot = Math.max(checks.length, 1);
                  return (
                    <tr
                      key={p.paper_id}
                      tabIndex={0}
                      onClick={() => onOpenPaper(p.paper_id)}
                      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpenPaper(p.paper_id); } }}
                      className="cursor-pointer border-b border-slate-100 transition hover:bg-slate-50 dark:border-slate-800/70 dark:hover:bg-slate-800/60"
                    >
                      <td className="px-3 py-3.5 font-semibold">{p.paper_id}</td>
                      <td className="px-3 py-3.5"><StatusBadge label={p.recommendation} /></td>
                      <td className="px-3 py-3.5 text-slate-600 dark:text-slate-300">{p.confidence}</td>
                      <td className="px-3 py-3.5">
                        <div className="flex items-center gap-2.5">
                          <div className="flex h-2.5 w-36 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                            <div className="bg-emerald-500" style={{ width: `${(counts.supported / tot) * 100}%` }} />
                            <div className="bg-amber-500" style={{ width: `${(counts.partial / tot) * 100}%` }} />
                            <div className="bg-rose-500" style={{ width: `${(counts.not / tot) * 100}%` }} />
                            <div className="bg-slate-400" style={{ width: `${(counts.cannot / tot) * 100}%` }} />
                          </div>
                          <span className="text-xs text-slate-500">{checks.length}</span>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
