import { useEffect, useState } from "react";
import { CheckCircle2, ChevronLeft, ChevronRight, Copy, FileText, X, XCircle } from "lucide-react";
import type { Citation, EvidenceChunk } from "../types";

interface Props {
  open: boolean;
  paperId: string;
  citations: Citation[];
  initialIndex: number;
  chunks: Record<string, EvidenceChunk>;
  t: (k: string) => string;
  onClose: () => void;
  onToast: (msg: string) => void;
}

export function EvidenceInspector({ open, paperId, citations, initialIndex, chunks, t, onClose, onToast }: Props) {
  const [idx, setIdx] = useState(initialIndex);
  const [showPdf, setShowPdf] = useState(false);

  useEffect(() => {
    setIdx(initialIndex);
    setShowPdf(false);
  }, [initialIndex, citations, open]);

  if (!open) return null;
  const cit = citations[idx];
  const chunk = cit ? chunks[cit.chunk_id] : undefined;
  const rawText = chunk?.text || "";
  const pdfPage = cit?.pdf_page || chunk?.page || 1;
  const isPdf = (cit?.source_file || "").toLowerCase().endsWith(".pdf");
  const fileUrl = cit
    ? `/api/file/${encodeURIComponent(paperId)}/${cit.source_file.split("/").map(encodeURIComponent).join("/")}#page=${pdfPage}`
    : "";

  const renderHighlighted = () => {
    if (!rawText || !cit?.evidence_quote) return rawText || t("no_data");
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

  return (
    <>
      <div className="fixed inset-0 z-40 bg-slate-950/45 backdrop-blur-[1px]" onClick={onClose} aria-hidden="true" />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={t("inspector_title")}
        className="fixed inset-x-0 bottom-0 z-50 h-[80vh] overflow-y-auto rounded-t-2xl border-t border-slate-200 bg-white p-5 shadow-2xl md:inset-y-0 md:left-auto md:right-0 md:h-full md:w-[540px] md:rounded-none md:border-l md:border-t-0 dark:border-slate-800 dark:bg-slate-900"
      >
        <div className="mb-4 flex items-center justify-between gap-2">
          <h2 className="text-base font-bold">{t("inspector_title")}</h2>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={idx <= 0}
              onClick={() => { setIdx((i) => Math.max(0, i - 1)); setShowPdf(false); }}
              className="rounded-lg border border-slate-200 p-1.5 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
              aria-label="Previous citation"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <span className="px-1.5 text-xs text-slate-500 dark:text-slate-400">
              {idx + 1} / {Math.max(citations.length, 1)}
            </span>
            <button
              type="button"
              disabled={idx >= citations.length - 1}
              onClick={() => { setIdx((i) => Math.min(citations.length - 1, i + 1)); setShowPdf(false); }}
              className="rounded-lg border border-slate-200 p-1.5 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
              aria-label="Next citation"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="ml-1 rounded-lg border border-slate-200 p-1.5 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              aria-label="Close inspector"
            >
              <X className="h-4 w-4" />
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
                  <CheckCircle2 className="h-4 w-4" /> {t("verified_seal")}
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-rose-500/12 px-3 py-1 text-xs font-semibold text-rose-700 dark:text-rose-300">
                  <XCircle className="h-4 w-4" /> {t("unverified_seal")}
                </span>
              )}
            </div>

            <div className="space-y-1 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs dark:border-slate-800 dark:bg-slate-800/60">
              <div><strong>Archivo:</strong> {cit.source_file}</div>
              <div><strong>Sección:</strong> {chunk?.section || t("no_data")}</div>
              <div><strong>Página:</strong> PDF p. {pdfPage}{cit.printed_page ? ` · imp. ${cit.printed_page}` : ""}</div>
              <div><strong>Figura/Tabla:</strong> {cit.figure_table || t("no_data")}</div>
              <div><strong>Líneas/Chunk:</strong> {cit.line_start ? `L${cit.line_start}–L${cit.line_end || cit.line_start}` : cit.chunk_id}</div>
            </div>

            <div className="max-h-64 overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm leading-relaxed dark:border-slate-800 dark:bg-slate-950">
              {renderHighlighted()}
            </div>

            <div className="flex flex-wrap gap-2">
              {isPdf && (
                <button
                  type="button"
                  onClick={() => setShowPdf(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950"
                >
                  <FileText className="h-3.5 w-3.5" /> {t("open_pdf")} {pdfPage}
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard?.writeText(`${paperId} | ${cit.source_file} (${cit.location}): "${cit.evidence_quote}"`);
                  onToast("Referencia copiada");
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:hover:bg-slate-700"
              >
                <Copy className="h-3.5 w-3.5" /> {t("copy_ref")}
              </button>
            </div>

            {showPdf && isPdf && (
              <iframe src={fileUrl} title={`PDF page ${pdfPage}`} className="h-96 w-full rounded-xl border border-slate-200 bg-white dark:border-slate-700" />
            )}
          </div>
        )}
      </aside>
    </>
  );
}

