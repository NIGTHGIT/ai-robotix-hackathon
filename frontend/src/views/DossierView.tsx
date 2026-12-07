import { useEffect, useState } from "react";
import { ArrowLeft, Copy, Download, Link2 } from "lucide-react";
import type { Citation, EvidenceChunk, ReviewDossier } from "../types";
import { StatusBadge } from "../components/Badge";

interface Props {
  paper: ReviewDossier;
  chunks: Record<string, EvidenceChunk>;
  t: (k: string) => string;
  onBack: () => void;
  onInspect: (citations: Citation[], idx: number) => void;
  onToast: (msg: string) => void;
}

export function DossierView({ paper, t, onBack, onInspect, onToast }: Props) {
  const [activeSec, setActiveSec] = useState("sec-1");
  const [focusedClaim, setFocusedClaim] = useState(0);
  const checks = paper.evidence_check || [];

  useEffect(() => {
    const obs = new IntersectionObserver(
      (entries) => {
        entries.forEach((en) => {
          if (en.isIntersecting) setActiveSec(en.target.id);
        });
      },
      { rootMargin: "-20% 0px -65% 0px" },
    );
    document.querySelectorAll(".dossier-sec").forEach((el) => obs.observe(el));
    return () => obs.disconnect();
  }, [paper.paper_id]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (["INPUT", "TEXTAREA", "SELECT"].includes((document.activeElement as HTMLElement)?.tagName)) return;
      if (e.key === "j" || e.key === "k") {
        if (!checks.length) return;
        setFocusedClaim((prev) => {
          const next = Math.max(0, Math.min(checks.length - 1, prev + (e.key === "j" ? 1 : -1)));
          document.getElementById(`claim-card-${next}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
          return next;
        });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [checks.length]);

  const sections = [
    ["sec-1", `1. ${t("sec_summary")}`],
    ["sec-2", `2. ${t("sec_claims")}`],
    ["sec-3", `3. ${t("sec_evidence")}`],
    ["sec-4", `4. ${t("sec_data")}`],
    ["sec-5", `5. ${t("sec_gaps")}`],
    ["sec-6", `6. ${t("sec_questions")}`],
    ["sec-7", `7. ${t("sec_rec")}`],
  ];

  const dc = paper.data_and_code_check || { verified: [], failed: [], could_not_run: [] };
  const rg = paper.reporting_gaps || { documented_problems: [], missing_information: [] };

  return (
    <div className="space-y-5">
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <button type="button" onClick={onBack} className="inline-flex items-center gap-1 text-xs font-semibold text-blue-600 hover:underline dark:text-blue-400">
              <ArrowLeft className="h-3.5 w-3.5" /> {t("back_collection")}
            </button>
            <h1 className="mt-1.5 text-xl font-bold break-all">{paper.paper_id}</h1>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <StatusBadge label={paper.recommendation} />
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                {t("col_conf")}: {paper.confidence}
              </span>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <a href={`/api/export/${encodeURIComponent(paper.paper_id)}.md`} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
              <Download className="h-3.5 w-3.5" /> {t("download_md")}
            </a>
            <a href={`/api/export/${encodeURIComponent(paper.paper_id)}.json`} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
              <Download className="h-3.5 w-3.5" /> {t("download_json")}
            </a>
            <button
              type="button"
              onClick={() => { navigator.clipboard?.writeText(location.href); onToast("Enlace copiado"); }}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              <Link2 className="h-3.5 w-3.5" /> {t("copy_link")}
            </button>
          </div>
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-[230px_1fr]">
        <aside className="rounded-xl border border-slate-200 bg-white p-3 lg:sticky lg:top-20 lg:self-start dark:border-slate-800 dark:bg-slate-900">
          <nav className="space-y-1">
            {sections.map(([id, label]) => (
              <a
                key={id}
                href={`#${id}`}
                onClick={(e) => {
                  e.preventDefault();
                  document.getElementById(id)?.scrollIntoView({ behavior: "smooth" });
                }}
                className={`block rounded-lg border-l-2 px-3 py-1.5 text-xs transition ${
                  activeSec === id
                    ? "border-blue-600 bg-blue-50 font-semibold text-blue-700 dark:border-blue-400 dark:bg-blue-500/10 dark:text-blue-300"
                    : "border-transparent text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
                }`}
              >
                {label}
              </a>
            ))}
          </nav>
        </aside>

        <div className="space-y-4">
          <section id="sec-1" className="dossier-sec rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="mb-2 text-base font-bold">1. {t("sec_summary")}</h2>
            <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">{paper.summary || t("no_data")}</p>
          </section>

          <section id="sec-2" className="dossier-sec rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="mb-2 text-base font-bold">2. {t("sec_claims")}</h2>
            <ol className="list-decimal space-y-1.5 pl-5 text-sm text-slate-700 dark:text-slate-300">
              {(paper.main_claims || []).map((c, i) => <li key={i}>{c}</li>)}
            </ol>
          </section>

          <section id="sec-3" className="dossier-sec rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="mb-3 text-base font-bold">3. {t("sec_evidence")}</h2>
            <div className="space-y-3">
              {checks.map((c, idx) => (
                <div
                  key={c.claim_number}
                  id={`claim-card-${idx}`}
                  className={`rounded-xl border p-4 transition ${
                    focusedClaim === idx
                      ? "border-blue-500 ring-2 ring-blue-500/20 dark:border-blue-400"
                      : "border-slate-200 dark:border-slate-800"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-bold">#{c.claim_number}</span>
                    <StatusBadge label={c.verdict} />
                  </div>
                  <p className="mt-1.5 text-sm font-medium">{c.claim_text}</p>
                  <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">{c.rationale}</p>
                  {c.verdict === "Cannot be assessed" && (
                    <div className="mt-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-800/60 dark:text-slate-300">
                      ⓘ {t("cannot_explain")}
                    </div>
                  )}
                  <div className="mt-2.5 flex flex-wrap gap-1.5">
                    {(c.citations || []).map((cit, cIdx) => (
                      <button
                        key={`${cit.chunk_id}-${cIdx}`}
                        type="button"
                        onClick={() => onInspect(c.citations, cIdx)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium hover:border-blue-500 hover:text-blue-600 dark:border-slate-700 dark:bg-slate-800 dark:hover:text-blue-400"
                      >
                        <span>{cit.verified ? "✓" : "?"}</span>
                        <span>{cit.source_file} · {cit.location}</span>
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section id="sec-4" className="dossier-sec rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="mb-3 text-base font-bold">4. {t("sec_data")}</h2>
            <div className="space-y-3 text-sm">
              <div><strong>{t("verified_lbl")}:</strong><ul className="mt-1 list-disc pl-5 text-slate-700 dark:text-slate-300">{(dc.verified || []).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
              <div><strong>{t("failed_lbl")}:</strong><ul className="mt-1 list-disc pl-5 text-rose-700 dark:text-rose-300">{(dc.failed || []).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
              <div><strong>{t("not_run_lbl")}:</strong><ul className="mt-1 list-disc pl-5 text-slate-600 dark:text-slate-400">{(dc.could_not_run || []).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
            </div>
          </section>

          <section id="sec-5" className="dossier-sec rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="mb-3 text-base font-bold">5. {t("sec_gaps")}</h2>
            <div className="grid gap-4 md:grid-cols-2">
              <div className="rounded-xl border border-slate-200 p-3.5 text-sm dark:border-slate-800">
                <strong className="text-xs tracking-wider uppercase">{t("problems_found")}</strong>
                <ul className="mt-2 list-disc space-y-1 pl-4 text-slate-700 dark:text-slate-300">{(rg.documented_problems || []).map((x, i) => <li key={i}>{x}</li>)}</ul>
              </div>
              <div className="rounded-xl border border-slate-200 p-3.5 text-sm dark:border-slate-800">
                <strong className="text-xs tracking-wider uppercase">{t("missing_info")}</strong>
                <ul className="mt-2 list-disc space-y-1 pl-4 text-slate-700 dark:text-slate-300">{(rg.missing_information || []).map((x, i) => <li key={i}>{x}</li>)}</ul>
              </div>
            </div>
          </section>

          <section id="sec-6" className="dossier-sec rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-base font-bold">6. {t("sec_questions")}</h2>
              <button
                type="button"
                onClick={() => { navigator.clipboard?.writeText((paper.questions_for_authors || []).join("\n")); onToast("Preguntas copiadas"); }}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                <Copy className="h-3.5 w-3.5" /> {t("copy_questions")}
              </button>
            </div>
            <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700 dark:text-slate-300">
              {(paper.questions_for_authors || []).map((q, i) => <li key={i}>{q}</li>)}
            </ul>
          </section>

          <section id="sec-7" className="dossier-sec rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="mb-2 text-base font-bold">7. {t("sec_rec")}</h2>
            <div className="mb-2 flex items-center gap-2"><StatusBadge label={paper.recommendation} /><span className="text-xs text-slate-500">{paper.confidence}</span></div>
            <p className="text-sm text-slate-700 dark:text-slate-300">{paper.recommendation_rationale}</p>
          </section>
        </div>
      </div>
    </div>
  );
}

