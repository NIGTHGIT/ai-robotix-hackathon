import { Download } from "lucide-react";
import type { DashboardData } from "../types";
import { StatusBadge } from "../components/Badge";

interface Props {
  data: DashboardData;
  t: (k: string) => string;
  onOpenPaper: (id: string) => void;
}

export function SummaryView({ data, t, onOpenPaper }: Props) {
  const cs = data.collection_summary || {};
  const papers = data.papers || [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold">{t("nav_summary")}</h1>
        <div className="flex gap-2">
          <a href="/api/export/collection.md" className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900">
            <Download className="h-3.5 w-3.5" /> {t("download_md")}
          </a>
          <a href="/api/export/collection.json" className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900">
            <Download className="h-3.5 w-3.5" /> {t("download_json")}
          </a>
        </div>
      </div>

      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-2 text-base font-bold">{t("conflicts_title")}</h2>
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700 dark:text-slate-300">
          {(cs.conflicting_findings || []).map((x, i) => <li key={i}>{x}</li>)}
          {!(cs.conflicting_findings || []).length && <li>{t("no_data")}</li>}
        </ul>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-2 text-base font-bold">{t("shared_title")}</h2>
        <ul className="mb-4 list-disc space-y-1 pl-5 text-sm text-slate-700 dark:text-slate-300">
          {(cs.shared_data_studies || []).map((x, i) => <li key={i}>{x}</li>)}
          {!(cs.shared_data_studies || []).length && <li>{t("no_data")}</li>}
        </ul>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800">
                <th className="px-3 py-2">Paper</th>
                <th className="px-3 py-2">{t("col_rec")}</th>
                <th className="px-3 py-2">{t("problems_found")}</th>
              </tr>
            </thead>
            <tbody>
              {papers.map((p) => (
                <tr key={p.paper_id} className="border-b border-slate-100 dark:border-slate-800/70">
                  <td className="px-3 py-2.5">
                    <button type="button" onClick={() => onOpenPaper(p.paper_id)} className="font-semibold text-blue-600 hover:underline dark:text-blue-400">
                      {p.paper_id}
                    </button>
                  </td>
                  <td className="px-3 py-2.5"><StatusBadge label={p.recommendation} /></td>
                  <td className="px-3 py-2.5">{(p.reporting_gaps?.documented_problems || []).length}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-2 text-base font-bold">{t("further_title")}</h2>
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700 dark:text-slate-300">
          {(cs.further_evidence_needed || []).map((x, i) => <li key={i}>{x}</li>)}
          {!(cs.further_evidence_needed || []).length && <li>{t("no_data")}</li>}
        </ul>
      </section>
    </div>
  );
}

