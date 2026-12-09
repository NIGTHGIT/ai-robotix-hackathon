import { useEffect, useRef, useState } from "react";
import { CheckCircle2, ChevronLeft, ChevronRight, Copy, ExternalLink, FileText, X, XCircle } from "lucide-react";
import type { Citation, EvidenceChunk } from "../types";
import type { TFunc } from "../i18n";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import { ScrollArea } from "./ui/scroll-area";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "./ui/sheet";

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

/** Mirrors the backend grounding normalization: whitespace, dashes and soft PDF hyphenation. */
function normalizeText(text: string): string {
  return text
    .replace(/-\n/g, "")
    .replace(/\u00ad/g, "")
    .replace(/[–—−]/g, "-")
    .replace(/\s+/g, " ")
    .replace(/\s*([=<>])\s*/g, "$1")
    .trim()
    .toLowerCase();
}

/** Normalizes raw chunk text while keeping a map back to raw indices for highlighting. */
function normalizeWithMap(text: string): { norm: string; map: number[] } {
  let norm = "";
  const map: number[] = [];
  let lastWasSpace = false;
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === "-" && text[i + 1] === "\n") {
      i += 2;
      lastWasSpace = false;
      continue;
    }
    if (ch === "\u00ad") {
      i += 1;
      continue;
    }
    if (/\s/.test(ch)) {
      if (!lastWasSpace) {
        norm += " ";
        map.push(i);
        lastWasSpace = true;
      }
      i += 1;
      continue;
    }
    norm += ch === "–" || ch === "—" || ch === "−" ? "-" : ch.toLowerCase();
    map.push(i);
    lastWasSpace = false;
    i += 1;
  }
  // Mirror backend operator typography: "P = 0.01" -> "p=0.01".
  let compactNorm = "";
  const compactMap: number[] = [];
  for (let j = 0; j < norm.length; j += 1) {
    const ch = norm[j];
    if (ch === " ") {
      const prev = compactNorm[compactNorm.length - 1];
      let k = j + 1;
      while (k < norm.length && norm[k] === " ") k += 1;
      const next = norm[k];
      if (prev === "=" || prev === "<" || prev === ">" || next === "=" || next === "<" || next === ">") {
        continue;
      }
    }
    compactNorm += ch;
    compactMap.push(map[j]);
  }
  let start = 0;
  let end = compactNorm.length;
  while (start < end && compactNorm[start] === " ") start += 1;
  while (end > start && compactNorm[end - 1] === " ") end -= 1;
  return { norm: compactNorm.slice(start, end), map: compactMap.slice(start, end) };
}

function locateQuote(rawText: string, quote: string): { start: number; end: number } | null {
  const normalized = normalizeWithMap(rawText);
  const target = normalizeText(quote);
  if (!target) return null;
  const pos = normalized.norm.indexOf(target);
  if (pos === -1) return null;
  const start = normalized.map[pos];
  const end = normalized.map[pos + target.length - 1] + 1;
  if (start == null || end == null) return null;
  return { start, end };
}

export function EvidenceInspector({ open, paperId, citations, initialIndex, chunks, t, onClose, onToast }: Props) {
  const [idx, setIdx] = useState(initialIndex);
  const [showPdf, setShowPdf] = useState(false);
  const evidenceRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setIdx(initialIndex);
    setShowPdf(false);
  }, [initialIndex, citations, open]);

  const cit = citations[idx];
  const chunk = cit ? chunks[cit.chunk_id] : undefined;
  const rawText = chunk?.text || "";
  const pdfPage = cit?.pdf_page ?? chunk?.page ?? null;
  const isPdf = (cit?.source_file || "").toLowerCase().endsWith(".pdf");
  const encodedPath = cit ? cit.source_file.split("/").map(encodeURIComponent).join("/") : "";
  const fileUrl = cit ? `/api/file/${encodeURIComponent(paperId)}/${encodedPath}#page=${pdfPage ?? 1}` : "";
  const go = (next: number) => {
    setIdx(Math.max(0, Math.min(citations.length - 1, next)));
    setShowPdf(false);
  };

  const exactMatch = (() => {
    if (!cit || cit.quote_char_start == null || cit.quote_char_end == null) return null;
    const start = cit.quote_char_start;
    const end = cit.quote_char_end;
    if (start < 0 || end <= start || end > rawText.length) return null;
    return { start, end };
  })();
  const quoteMatch = cit?.evidence_quote
    ? exactMatch ?? locateQuote(rawText, cit.evidence_quote)
    : null;

  const highlight = () => {
    if (!rawText) return t("no_data");
    if (!quoteMatch) return rawText;
    return (
      <>
        {rawText.slice(0, quoteMatch.start)}
        <mark className="evidence-mark">{rawText.slice(quoteMatch.start, quoteMatch.end)}</mark>
        {rawText.slice(quoteMatch.end)}
      </>
    );
  };

  const quoteFound = Boolean(rawText && cit?.evidence_quote && quoteMatch);

  useEffect(() => {
    if (!open) return;
    const frame = requestAnimationFrame(() => {
      const container = evidenceRef.current;
      const mark = container?.querySelector<HTMLElement>("mark.evidence-mark");
      if (!container || !mark) return;
      const markRect = mark.getBoundingClientRect();
      const containerRect = container.getBoundingClientRect();
      const delta = markRect.top - containerRect.top;
      container.scrollTop += delta - container.clientHeight / 2 + markRect.height / 2;
    });
    return () => cancelAnimationFrame(frame);
  }, [idx, open, rawText]);

  return (
    <Sheet open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <SheetContent side="right" showClose={false} className="flex w-full flex-col gap-0 p-0 sm:max-w-xl">
        <SheetHeader className="gap-2 border-b px-5 py-4">
          <div className="flex items-center justify-between gap-2">
            <SheetTitle className="text-base">{t("inspector_title")}</SheetTitle>
            <div className="flex items-center gap-1.5">
              <Button variant="outline" size="icon" className="size-7" disabled={idx <= 0} onClick={() => go(idx - 1)} aria-label={t("prev_citation")}>
                <ChevronLeft className="size-4" />
              </Button>
              <span className="min-w-12 text-center text-xs text-muted-foreground" aria-live="polite">
                {t("citation_counter", { index: idx + 1, total: Math.max(citations.length, 1) })}
              </span>
              <Button variant="outline" size="icon" className="size-7" disabled={idx >= citations.length - 1} onClick={() => go(idx + 1)} aria-label={t("next_citation")}>
                <ChevronRight className="size-4" />
              </Button>
              <Button variant="ghost" size="icon" className="size-7" onClick={onClose} aria-label={t("close_inspector")}>
                <X className="size-4" />
              </Button>
            </div>
          </div>
          <SheetDescription className="sr-only">{t("evidence_label")}</SheetDescription>
        </SheetHeader>

        <ScrollArea className="flex-1">
          {!cit ? (
            <div className="p-5 text-sm text-muted-foreground">{t("no_data")}</div>
          ) : (
            <div className="space-y-4 px-5 py-4">
              {cit.verified ? (
                <Badge variant="outline" className="gap-1.5 rounded-full border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-emerald-700 dark:text-emerald-300">
                  <CheckCircle2 className="size-4" aria-hidden="true" /> {t("verified_seal")}
                </Badge>
              ) : (
                <Badge variant="outline" className="gap-1.5 rounded-full border-rose-500/30 bg-rose-500/10 px-3 py-1 text-rose-700 dark:text-rose-300">
                  <XCircle className="size-4" aria-hidden="true" /> {t("unverified_seal")}
                </Badge>
              )}

              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 rounded-lg border bg-muted/40 p-3.5 text-xs">
                <dt className="font-semibold">{t("file_label")}</dt>
                <dd className="min-w-0 break-all">{cit.source_file || t("no_data")}</dd>
                <dt className="font-semibold">{t("section_label")}</dt>
                <dd>{chunk?.section || t("no_data")}</dd>
                {isPdf && (
                  <>
                    <dt className="font-semibold">{t("page_label")}</dt>
                    <dd>PDF {pdfPage ?? 1}{cit.printed_page ? ` · ${t("printed_page_short")} ${cit.printed_page}` : ""}</dd>
                  </>
                )}
                <dt className="font-semibold">{t("figure_label")}</dt>
                <dd>{cit.figure_table || t("no_data")}</dd>
                <dt className="font-semibold">{t("lines_label")}</dt>
                <dd>{cit.line_start ? `L${cit.line_start}–L${cit.line_end || cit.line_start}` : (cit.location || t("no_data"))}</dd>
              </dl>

              <div>
                <h3 className="mb-1.5 text-xs font-semibold tracking-wider text-muted-foreground uppercase">{t("evidence_label")}</h3>
                <div ref={evidenceRef} className="max-h-64 overflow-y-auto rounded-lg border bg-muted/30 p-4 text-sm leading-relaxed break-all whitespace-pre-wrap">
                  {highlight()}
                </div>
                {rawText && !quoteFound && cit.evidence_quote && (
                  <p className="mt-1.5 text-xs text-amber-700 dark:text-amber-300">ⓘ {t("quote_not_in_chunk")}</p>
                )}
              </div>

              <div className="flex flex-wrap gap-2">
                {isPdf && (
                  <Button size="sm" onClick={() => setShowPdf((v) => !v)}>
                    <FileText className="size-4" /> {t("open_pdf")} {pdfPage}
                  </Button>
                )}
                {isPdf && (
                  <Button size="sm" variant="outline" asChild>
                    <a href={fileUrl} target="_blank" rel="noreferrer">
                      <ExternalLink className="size-4" /> {t("open_pdf_tab")}
                    </a>
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  onClick={async () => {
                    try {
                      const quoteForCopy = cit.evidence_quote || chunk?.text || "";
                      await navigator.clipboard.writeText(`${paperId} | ${cit.source_file} (${cit.location}): "${quoteForCopy}"`);
                      onToast(t("toast_reference_copied"), "success");
                    } catch {
                      onToast(t("toast_copy_failed"), "error");
                    }
                  }}
                >
                  <Copy className="size-4" /> {t("copy_ref")}
                </Button>
              </div>

              {showPdf && isPdf && (
                <iframe src={fileUrl} title={`PDF ${pdfPage}`} className="h-96 w-full rounded-lg border bg-white" />
              )}
            </div>
          )}
        </ScrollArea>
      </SheetContent>
    </Sheet>
  );
}
