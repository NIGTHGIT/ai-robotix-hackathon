import { Download, Network } from "lucide-react";
import type { DashboardData } from "../types";
import type { TFunc } from "../i18n";
import { StatusBadge } from "../components/Badge";
import { safeArray } from "../lib/format";

interface Props {
  data: DashboardData;
  t: TFunc;
  onOpenPaper: (id: string) => void;
}

/** Finds which paper ids are mentioned inside a free-text summary item. */
function papersMentioned(text: string, paperIds: string[]): string[] {
  const low = (text || "").toLowerCase();
  return paperIds.filter((id) => low.includes(id.toLowerCase()));
}

function LinkedItem({ text, paperIds, t, onOpenPaper }: { text: string; paperIds: string[]; t: TFunc; onOpenPaper: (id: string) => void }) {
  const mentioned = papersMentioned(text, paperIds);
  return (
    <li className="text-sm text-slate-700 dark:text-slate-300">
      <span>{text}</span>
      {mentioned.length > 0 && (
        <span className="mt-1 flex flex-wrap gap-1.5">
          {mentioned.map((id) => (
            <button
              key={id}
              type="button"
              onClick={() => onOpenPaper(id)}
              className="rounded-full border border-blue-500/30 bg-blue-500/10 px-2 py-0.5 font-mono text-[11px] font-semibold text-blue-700 hover:bg-blue-500/20 dark:text-blue-300"
            >
              {id} ↗
            </button>
          ))}
        </span>
      )}
    </li>
  );
}

export function SummaryView({ data, t, onOpenPaper }: Props) {
  const cs = data.collection_summary || {};
  const papers = safeArray(data.papers);
  const paperIds = papers.map((p) => p.paper_id);
  const conflicts = safeArray(cs.conflicting_findings);
  const shared = safeArray(cs.shared_data_studies);
  const further = safeArray(cs.further_evidence_needed);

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

  const block = (title: string, items: string[], emptyText = t("no_data")) => (
    <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="mb-2 text-base font-bold">{title}</h2>
      {items.length ? (
        <ul className="list-disc space-y-2 pl-5">
          {items.map((x, i) => <LinkedItem key={i} text={x} paperIds={paperIds} t={t} onOpenPaper={onOpenPaper} />)}
        </ul>
      ) : (
        <p className="text-sm text-slate-500 dark:text-slate-400">{emptyText}</p>
      )}
    </section>
  );

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold">{t("summary_title")}</h1>
        <div className="flex gap-2">
          <a href="/api/export/collection.md" className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900">
            <Download className="h-3.5 w-3.5" aria-hidden="true" /> {t("download_md")}
          </a>
          <a href="/api/export/collection.json" className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900">
            <Download className="h-3.5 w-3.5" aria-hidden="true" /> {t("download_json")}
          </a>
        </div>
      </div>

      {!hasSummary ? (
        <div className="rounded-xl border border-slate-200 bg-white p-6 text-center dark:border-slate-800 dark:bg-slate-900">
          <p className="text-sm font-semibold">{t("summary_empty_title")}</p>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{t("summary_empty_body")}</p>
        </div>
      ) : (
        <>
          {block(t("conflicts_title"), conflicts)}

          <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="mb-2 flex items-center gap-1.5 text-base font-bold">
              <Network className="h-4 w-4 text-blue-600 dark:text-blue-400" aria-hidden="true" /> {t("shared_title")}
            </h2>
            {shared.length ? (
              <>
                <ul className="list-disc space-y-2 pl-5">
                  {shared.map((x, i) => <LinkedItem key={i} text={x} paperIds={paperIds} t={t} onOpenPaper={onOpenPaper} />)}
                </ul>
                {hasMatrix && (
                  <div className="mt-4 overflow-x-auto">
                    <table className="border-collapse text-left text-sm">
                      <caption className="mb-1 text-left text-xs text-slate-500 dark:text-slate-400">{t("shared_matrix_caption")}</caption>
                      <thead>
                        <tr className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800">
                          <th scope="col" className="px-2 py-2">{t("matrix_paper")}</th>
                          {involved.map((id) => (
                            <th key={id} scope="col" className="px-2 py-2 font-mono text-[10px]" title={id}>{id.slice(0, 8)}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {involved.map((row) => (
                          <tr key={row} className="border-b border-slate-100 dark:border-slate-800/70">
                            <th scope="row" className="px-2 py-2 font-mono text-[11px] font-semibold" title={row}>{row}</th>
                            {involved.map((col) => (
                              <td key={col} className="px-2 py-2 text-center">
                                {row === col ? (
                                  <span className="text-slate-300 dark:text-slate-600" aria-hidden="true">·</span>
                                ) : pairs.get(row)?.has(col) ? (
                                  <span className="text-blue-600 dark:text-blue-400" aria-label={`${row} ↔ ${col}`}>●</span>
                                ) : (
                                  <span className="text-slate-200 dark:text-slate-700" aria-hidden="true">○</span>
                                )}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {!hasMatrix && <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">{t("matrix_none")}</p>}
              </>
            ) : (
              <p className="text-sm text-slate-500 dark:text-slate-400">{t("no_data")}</p>
            )}
          </section>

          {block(t("further_title"), further)}
        </>
      )}

      {papers.length > 0 && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-3 text-base font-bold">{t("nav_collection")}</h2>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800">
                  <th scope="col" className="px-3 py-2">{t("col_paper")}</th>
                  <th scope="col" className="px-3 py-2">{t("col_rec")}</th>
                  <th scope="col" className="px-3 py-2">{t("problems_found")}</th>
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
                    <td className="px-3 py-2.5"><StatusBadge label={p.recommendation} t={t} kind="recommendation" /></td>
                    <td className="px-3 py-2.5">{safeArray(p.reporting_gaps?.documented_problems).length}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
