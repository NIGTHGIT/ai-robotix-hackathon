import { useEffect, useRef, useState } from "react";
import { CheckCircle2, ChevronLeft, ChevronRight, Copy, ExternalLink, FileText, X, XCircle } from "lucide-react";
import type { Citation, EvidenceChunk } from "../types";
import type { TFunc } from "../i18n";

interface Props {
  open: boolean;
  paperId: string;
  citations: Citation[];
  initialIndex: number;
  chunks: Record<string, EvidenceChunk>;
  t: TFunc;
  onClose: () => void;
  onToast: (msg: string, kind?: "info" | "success" | "error") => void;
}

export function EvidenceInspector({ open, paperId, citations, initialIndex, chunks, t, onClose, onToast }: Props) {
  const [idx, setIdx] = useState(initialIndex);
  const [showPdf, setShowPdf] = useState(false);
  const panelRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    setIdx(initialIndex);
    setShowPdf(false);
  }, [initialIndex, citations, open]);

  // Focus management + scroll lock while the dialog is open.
  useEffect(() => {
    if (!open) return;
    const previouslyFocused = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeRef.current?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Tab" && panelRef.current) {
        const focusables = panelRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), iframe, [tabindex]:not([tabindex="-1"])',
        );
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      previouslyFocused?.focus?.();
    };
  }, [open]);

  if (!open) return null;
  const cit = citations[idx];
  const chunk = cit ? chunks[cit.chunk_id] : undefined;
  const rawText = chunk?.text || "";
  const pdfPage = cit?.pdf_page || chunk?.page || 1;
  const isPdf = (cit?.source_file || "").toLowerCase().endsWith(".pdf");
  const encodedPath = cit ? cit.source_file.split("/").map(encodeURIComponent).join("/") : "";
  const fileUrl = cit ? `/api/file/${encodeURIComponent(paperId)}/${encodedPath}#page=${pdfPage}` : "";
  const go = (next: number) => {
    setIdx(Math.max(0, Math.min(citations.length - 1, next)));
    setShowPdf(false);
  };

  const highlight = () => {
    if (!rawText) return t("no_data");
    if (!cit?.evidence_quote) return rawText;
    const pos = rawText.toLowerCase().indexOf(cit.evidence_quote.toLowerCase());
    if (pos === -1) return rawText;
    return (
      <>
        {rawText.slice(0, pos)}
        <mark className="rounded bg-amber-300/60 px-1 text-slate-950 dark:bg-amber-400/40 dark:text-amber-50">
          {rawText.slice(pos, pos + cit.evidence_quote.length)}
        </mark>
        {rawText.slice(pos + cit.evidence_quote.length)}
      </>
    );
  };

  const quoteFound = Boolean(rawText && cit?.evidence_quote && rawText.toLowerCase().includes(cit.evidence_quote.toLowerCase()));

  return (
    <>
      <div className="fixed inset-0 z-40 bg-slate-950/45 backdrop-blur-[1px]" onClick={onClose} aria-hidden="true" />
      <aside
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="inspector-title"
        className="fixed inset-x-0 bottom-0 z-50 h-[85vh] overflow-y-auto rounded-t-2xl border-t border-slate-200 bg-white p-5 shadow-2xl md:inset-y-0 md:left-auto md:right-0 md:h-full md:w-[560px] md:rounded-none md:border-t-0 md:border-l dark:border-slate-800 dark:bg-slate-900"
      >
        <div className="mb-4 flex items-center justify-between gap-2">
          <h2 id="inspector-title" className="text-base font-bold">{t("inspector_title")}</h2>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={idx <= 0}
              onClick={() => go(idx - 1)}
              className="rounded-lg border border-slate-200 p-1.5 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
              aria-label={t("prev_citation")}
            >
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            </button>
            <span className="px-1.5 text-xs text-slate-500 dark:text-slate-400" aria-live="polite">
              {t("citation_counter", { index: idx + 1, total: Math.max(citations.length, 1) })}
            </span>
            <button
              type="button"
              disabled={idx >= citations.length - 1}
              onClick={() => go(idx + 1)}
              className="rounded-lg border border-slate-200 p-1.5 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
              aria-label={t("next_citation")}
            >
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </button>
            <button
              ref={closeRef}
              type="button"
              onClick={onClose}
              className="ml-1 rounded-lg border border-slate-200 p-1.5 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              aria-label={t("close_inspector")}
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>

        {!cit ? (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-800/50">
            {t("no_data")}
          </div>
        ) : (
          <div className="space-y-4">
            <div>
              {cit.verified ? (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/12 px-3 py-1 text-xs font-semibold text-emerald-700 dark:text-emerald-300">
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" /> {t("verified_seal")}
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-rose-500/12 px-3 py-1 text-xs font-semibold text-rose-700 dark:text-rose-300">
                  <XCircle className="h-4 w-4" aria-hidden="true" /> {t("unverified_seal")}
                </span>
              )}
            </div>

            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs dark:border-slate-800 dark:bg-slate-800/60">
              <dt className="font-semibold">{t("file_label")}</dt>
              <dd className="min-w-0 break-all">{cit.source_file || t("no_data")}</dd>
              <dt className="font-semibold">{t("section_label")}</dt>
              <dd>{chunk?.section || t("no_data")}</dd>
              <dt className="font-semibold">{t("page_label")}</dt>
              <dd>PDF {pdfPage}{cit.printed_page ? ` · ${t("printed_page_short")} ${cit.printed_page}` : ""}</dd>
              <dt className="font-semibold">{t("figure_label")}</dt>
              <dd>{cit.figure_table || t("no_data")}</dd>
              <dt className="font-semibold">{t("lines_label")}</dt>
              <dd>{cit.line_start ? `L${cit.line_start}–L${cit.line_end || cit.line_start}` : (cit.location || t("no_data"))}</dd>
            </dl>

            <div>
              <h3 className="mb-1.5 text-xs font-semibold tracking-wider text-slate-500 uppercase dark:text-slate-400">{t("evidence_label")}</h3>
              <div className="max-h-64 overflow-y-auto rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm leading-relaxed whitespace-pre-wrap dark:border-slate-800 dark:bg-slate-950">
                {highlight()}
              </div>
              {rawText && !quoteFound && cit.evidence_quote && (
                <p className="mt-1.5 text-xs text-amber-700 dark:text-amber-300">ⓘ {t("quote_not_in_chunk")}</p>
              )}
            </div>

            <div className="flex flex-wrap gap-2">
              {isPdf && (
                <button
                  type="button"
                  onClick={() => setShowPdf((v) => !v)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950"
                >
                  <FileText className="h-3.5 w-3.5" aria-hidden="true" /> {t("open_pdf")} {pdfPage}
                </button>
              )}
              {isPdf && (
                <a
                  href={fileUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:hover:bg-slate-700"
                >
                  <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" /> {t("open_pdf_tab")}
                </a>
              )}
              <button
                type="button"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(`${paperId} | ${cit.source_file} (${cit.location}): "${cit.evidence_quote}"`);
                    onToast(t("toast_reference_copied"), "success");
                  } catch {
                    onToast(t("toast_copy_failed"), "error");
                  }
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:hover:bg-slate-700"
              >
                <Copy className="h-3.5 w-3.5" aria-hidden="true" /> {t("copy_ref")}
              </button>
            </div>

            {showPdf && isPdf && (
              <iframe src={fileUrl} title={`PDF ${pdfPage}`} className="h-96 w-full rounded-xl border border-slate-200 bg-white dark:border-slate-700" />
            )}
          </div>
        )}
      </aside>
    </>
  );
}
