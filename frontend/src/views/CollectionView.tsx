import { useState } from "react";
import { Search } from "lucide-react";
import type { DashboardData } from "../types";
import { recommendationKey, type TFunc } from "../i18n";
import { ConfidenceBadge, StatusBadge, statusKind } from "../components/Badge";
import { formatCost, formatNumber, formatSeconds, safeArray } from "../lib/format";

interface Props {
  data: DashboardData;
  t: TFunc;
  onOpenPaper: (paperId: string) => void;
}

/** "01_Meigs_2008_Type_2_Diabetes" -> "Meigs 2008 Type 2 Diabetes" */
export function shortTitle(paperId: string): string {
  const cleaned = (paperId || "").replace(/^\d+[_-]?/, "").replace(/[_-]+/g, " ").trim();
  return cleaned || paperId;
}

export function CollectionView({ data, t, onOpenPaper }: Props) {
  const [q, setQ] = useState("");
  const [rec, setRec] = useState("");
  const [verdict, setVerdict] = useState("");

  const papers = safeArray(data.papers);
  const m = data.metrics || {};
  const stats = m.grounding_stats || {};

  let totalClaims = 0;
  let totalCit = 0;
  let verCit = 0;
  papers.forEach((p) => { totalClaims += safeArray(p.evidence_check).length; });
  Object.values(stats).forEach((s) => {
    totalCit += s.total_citations || 0;
    verCit += s.verified_citations || 0;
  });
  const grounding = totalCit ? `${((verCit / totalCit) * 100).toFixed(1)}%` : t("no_data");

  const filtered = papers.filter((p) => {
    if (q && !p.paper_id.toLowerCase().includes(q.toLowerCase())) return false;
    if (rec && p.recommendation !== rec) return false;
    if (verdict && !safeArray(p.evidence_check).some((c) => c.verdict === verdict)) return false;
    return true;
  });

  const hasFilters = Boolean(q || rec || verdict);
  const clearFilters = () => { setQ(""); setRec(""); setVerdict(""); };

  const kpis: [string, string][] = [
    [t("kpi_papers"), String(papers.length)],
    [t("kpi_claims"), formatNumber(totalClaims)],
    [t("kpi_grounding"), grounding],
    [t("kpi_time"), m.elapsed_seconds != null ? formatSeconds(m.elapsed_seconds) : t("no_data")],
    [t("kpi_cost"), formatCost(m.cost_usd)],
  ];

  return (
    <div className="space-y-5">
      <h1 className="text-xl font-bold">{t("collection_title")}</h1>

      <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-5">
        {kpis.map(([label, val]) => (
          <div key={label} className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs dark:border-slate-800 dark:bg-slate-900">
            <div className="text-[11px] font-semibold tracking-wider text-slate-500 uppercase dark:text-slate-400">{label}</div>
            <div className="mt-1 truncate text-2xl font-bold" title={val}>{val}</div>
          </div>
        ))}
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-4 flex flex-wrap gap-2.5">
          <div className="relative min-w-[220px] flex-1">
            <Search className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-slate-400" aria-hidden="true" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder={t("search_ph")}
              aria-label={t("search_ph")}
              className="w-full rounded-lg border border-slate-200 bg-slate-50 py-2 pr-3 pl-9 text-sm dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <select
            value={rec}
            onChange={(e) => setRec(e.target.value)}
            aria-label={t("all_recs")}
            className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-800"
          >
            <option value="">{t("all_recs")}</option>
            {(["Accept", "Minor revision", "Major revision", "Reject"] as const).map((r) => (
              <option key={r} value={r}>{t(recommendationKey(r))}</option>
            ))}
          </select>
          <select
            value={verdict}
            onChange={(e) => setVerdict(e.target.value)}
            aria-label={t("all_verdicts")}
            className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-800"
          >
            <option value="">{t("all_verdicts")}</option>
            <option value="Supported">{t("verdict_supported")}</option>
            <option value="Partially supported">{t("verdict_partial")}</option>
            <option value="Not supported">{t("verdict_not")}</option>
            <option value="Cannot be assessed">{t("verdict_cannot")}</option>
          </select>
        </div>

        {papers.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-5 text-sm dark:border-slate-800 dark:bg-slate-800/50">
            <strong>{t("collection_empty_title")}</strong>
            <p className="mt-1 text-slate-600 dark:text-slate-300">{t("collection_empty_body")}</p>
            <a href="#/upload" className="mt-3 inline-block rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950">
              {t("nav_upload")}
            </a>
          </div>
        ) : filtered.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-5 text-sm dark:border-slate-800 dark:bg-slate-800/50">
            <strong>{t("no_results_title")}</strong>
            <p className="mt-1 text-slate-600 dark:text-slate-300">{t("no_results_body")}</p>
            <button type="button" onClick={clearFilters} className="mt-3 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
              {t("clear_filters")}
            </button>
          </div>
        ) : (
          <>
          {/* Mobile: stacked cards instead of a cut-off table */}
          <ul className="space-y-2.5 sm:hidden">
            {filtered.map((p) => {
              const checks = safeArray(p.evidence_check);
              const counts = { supported: 0, partial: 0, not: 0, cannot: 0 };
              checks.forEach((c) => { counts[statusKind(c.verdict)]++; });
              const tot = Math.max(checks.length, 1);
              return (
                <li key={p.paper_id}>
                  <button
                    type="button"
                    onClick={() => onOpenPaper(p.paper_id)}
                    className="w-full rounded-xl border border-slate-200 p-3.5 text-left hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/60"
                  >
                    <div className="font-semibold">{shortTitle(p.paper_id)}</div>
                    <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400">{p.paper_id}</div>
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <StatusBadge label={p.recommendation} t={t} kind="recommendation" />
                      <ConfidenceBadge value={p.confidence} t={t} />
                    </div>
                    <div className="mt-2 flex items-center gap-2">
                      <div className="flex h-2.5 flex-1 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800" aria-hidden="true">
                        <div className="bg-emerald-500" style={{ width: `${(counts.supported / tot) * 100}%` }} />
                        <div className="bg-amber-500" style={{ width: `${(counts.partial / tot) * 100}%` }} />
                        <div className="bg-rose-500" style={{ width: `${(counts.not / tot) * 100}%` }} />
                        <div className="bg-slate-400" style={{ width: `${(counts.cannot / tot) * 100}%` }} />
                      </div>
                      <span className="text-xs text-slate-500">{checks.length}</span>
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>

          <div className="hidden overflow-x-auto sm:block">
            <table className="w-full border-collapse text-left text-sm">
              <caption className="sr-only">{t("table_caption")}</caption>
              <thead>
                <tr className="border-b border-slate-200 text-xs tracking-wider text-slate-500 uppercase dark:border-slate-800 dark:text-slate-400">
                  <th scope="col" className="px-3 py-2.5">{t("col_paper")}</th>
                  <th scope="col" className="px-3 py-2.5">{t("col_rec")}</th>
                  <th scope="col" className="px-3 py-2.5">{t("col_conf")}</th>
                  <th scope="col" className="px-3 py-2.5">{t("col_verdicts")}</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((p) => {
                  const checks = safeArray(p.evidence_check);
                  const counts = { supported: 0, partial: 0, not: 0, cannot: 0 };
                  checks.forEach((c) => { counts[statusKind(c.verdict)]++; });
                  const tot = Math.max(checks.length, 1);
                  return (
                    <tr
                      key={p.paper_id}
                      tabIndex={0}
                      onClick={() => onOpenPaper(p.paper_id)}
                      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpenPaper(p.paper_id); } }}
                      className="cursor-pointer border-b border-slate-100 transition hover:bg-slate-50 focus-visible:bg-slate-50 dark:border-slate-800/70 dark:hover:bg-slate-800/60"
                    >
                      <td className="px-3 py-3.5">
                        <div className="font-semibold">{shortTitle(p.paper_id)}</div>
                        <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400">{p.paper_id}</div>
                      </td>
                      <td className="px-3 py-3.5"><StatusBadge label={p.recommendation} t={t} kind="recommendation" /></td>
                      <td className="px-3 py-3.5"><ConfidenceBadge value={p.confidence} t={t} /></td>
                      <td className="px-3 py-3.5">
                        <div className="flex items-center gap-2.5">
                          <div className="flex h-2.5 w-36 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800" aria-hidden="true">
                            <div className="bg-emerald-500" style={{ width: `${(counts.supported / tot) * 100}%` }} />
                            <div className="bg-amber-500" style={{ width: `${(counts.partial / tot) * 100}%` }} />
                            <div className="bg-rose-500" style={{ width: `${(counts.not / tot) * 100}%` }} />
                            <div className="bg-slate-400" style={{ width: `${(counts.cannot / tot) * 100}%` }} />
                          </div>
                          <span className="text-xs text-slate-500" title={`${t("verdict_supported")}: ${counts.supported} · ${t("verdict_partial")}: ${counts.partial} · ${t("verdict_not")}: ${counts.not} · ${t("verdict_cannot")}: ${counts.cannot}`}>
                            {checks.length}
                          </span>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          </>
        )}
        {hasFilters && filtered.length > 0 && (
          <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">
            {filtered.length} / {papers.length} papers
          </p>
        )}
      </div>
    </div>
  );
}
