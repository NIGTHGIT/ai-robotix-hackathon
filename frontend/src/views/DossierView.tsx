import { useEffect, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, ArrowLeft, Copy, Download, Link2, MousePointerClick } from "lucide-react";
import type { Citation, ReviewDossier } from "../types";
import type { TFunc } from "../i18n";
import { ConfidenceBadge, ContingencyBadge, StatusBadge } from "../components/Badge";
import { safeArray } from "../lib/format";
import { shortTitle } from "./CollectionView";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";

interface Props {
  paper: ReviewDossier;
  t: TFunc;
  onBack: () => void;
  onInspect: (citations: Citation[], idx: number) => void;
  onToast: (msg: string, kind?: "info" | "success" | "error") => void;
  /** Technical failure from run metrics; overrides the dossier flag when present. */
  contingency?: boolean;
  errorCause?: string | null;
}

interface PaperMeta {
  title?: string;
  doi?: string;
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

function SectionCard({ id, title, children, className }: { id: string; title: string; children: ReactNode; className?: string }) {
  return (
    <Card id={id} className={`dossier-sec gap-3 py-5 ${className || ""}`}>
      <CardHeader className="px-5">
        <CardTitle className="text-base">{title}</CardTitle>
      </CardHeader>
      <CardContent className="px-5">{children}</CardContent>
    </Card>
  );
}

export function DossierView({ paper, t, onBack, onInspect, onToast, contingency, errorCause }: Props) {
  const [activeSec, setActiveSec] = useState("sec-1");
  const [focusedClaim, setFocusedClaim] = useState(0);
  const [meta, setMeta] = useState<PaperMeta | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const checks = safeArray(paper.evidence_check);
  const isContingency = Boolean(contingency || paper.audit_status === "contingency");

  useEffect(() => {
    let active = true;
    fetch(`/api/paper/${encodeURIComponent(paper.paper_id)}/meta`)
      .then((res) => (res.ok ? res.json() : null))
      .then((json) => { if (active && json) setMeta(json); })
      .catch(() => { /* metadata is optional */ });
    return () => { active = false; };
  }, [paper.paper_id]);

  useEffect(() => {
    const root = bodyRef.current;
    if (!root) return;
    const obs = new IntersectionObserver(
      (entries) => {
        entries.forEach((en) => {
          if (en.isIntersecting) setActiveSec(en.target.id);
        });
      },
      { rootMargin: "-20% 0px -65% 0px" },
    );
    root.querySelectorAll(".dossier-sec").forEach((el) => obs.observe(el));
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
    ["sec-7", `7. ${isContingency ? t("status_contingency") : t("sec_rec")}`],
  ];

  const dc = paper.data_and_code_check || { verified: [], failed: [], could_not_run: [] };
  const rg = paper.reporting_gaps || { documented_problems: [], missing_information: [] };

  const copy = async (text: string, okMsg: string) => {
    const ok = await copyText(text);
    onToast(ok ? okMsg : t("toast_copy_failed"), ok ? "success" : "error");
  };

  const title = meta?.title || shortTitle(paper.paper_id);

  return (
    <div className="space-y-4">
      <Card className="gap-3 py-5">
        <CardContent className="px-5">
          <Button variant="link" size="sm" onClick={onBack} className="h-auto px-0 text-xs">
            <ArrowLeft className="size-3.5" /> {t("back_collection")}
          </Button>
          <div className="mt-1 flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0">
              <h1 className="text-xl font-bold break-words">{title}</h1>
              <div className="mt-0.5 font-mono text-xs text-muted-foreground">{paper.paper_id}</div>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {isContingency ? (
                  <>
                    <ContingencyBadge t={t} title={errorCause || undefined} />
                    <Badge variant="secondary" className="rounded-full font-normal">{t("contingency_recommendation")}</Badge>
                  </>
                ) : (
                  <>
                    <StatusBadge label={paper.recommendation} t={t} kind="recommendation" />
                    <ConfidenceBadge value={paper.confidence} t={t} />
                  </>
                )}
                <Badge variant="outline" className="gap-1 rounded-full font-normal text-muted-foreground">
                  <span className="font-semibold">{t("doi_label")}:</span> {meta?.doi || t("doi_missing")}
                </Badge>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" asChild>
                <a href={`/api/export/${encodeURIComponent(paper.paper_id)}.md`}><Download className="size-4" /> {t("download_md")}</a>
              </Button>
              <Button variant="outline" size="sm" asChild>
                <a href={`/api/export/${encodeURIComponent(paper.paper_id)}.json`}><Download className="size-4" /> {t("download_json")}</a>
              </Button>
              <Button variant="outline" size="sm" onClick={() => copy(location.href, t("toast_link_copied"))}>
                <Link2 className="size-4" /> {t("copy_link")}
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {isContingency && (
        <Alert variant="warning">
          <AlertTriangle className="size-4" aria-hidden="true" />
          <AlertTitle>{t("contingency_title")}</AlertTitle>
          <AlertDescription>
            <p>{errorCause ? t("contingency_body", { cause: errorCause }) : t("contingency_no_cause")}</p>
            <p className="mt-1 font-medium">{t("contingency_rerun")}</p>
          </AlertDescription>
        </Alert>
      )}

      <div className="grid gap-4 lg:grid-cols-[220px_1fr]">
        <aside className="lg:sticky lg:top-20 lg:self-start" aria-label={t("toc_label")}>
          <Card className="gap-0 py-2">
            <nav className="flex gap-1 overflow-x-auto px-2 lg:block lg:space-y-0.5">
              {sections.map(([id, label]) => (
                <a
                  key={id}
                  href={`#${id}`}
                  aria-current={activeSec === id ? "true" : undefined}
                  onClick={(e) => {
                    e.preventDefault();
                    document.getElementById(id)?.scrollIntoView({ behavior: "smooth" });
                  }}
                  className={`block shrink-0 rounded-md border-l-2 px-3 py-1.5 text-xs whitespace-nowrap transition-colors ${
                    activeSec === id
                      ? "border-primary bg-accent font-semibold text-accent-foreground"
                      : "border-transparent text-muted-foreground hover:bg-muted hover:text-foreground"
                  }`}
                >
                  {label}
                </a>
              ))}
            </nav>
          </Card>
        </aside>

        <div ref={bodyRef} className="min-w-0 space-y-4">
          <SectionCard id="sec-1" title={`1. ${t("sec_summary")}`}>
            <p className="text-sm leading-relaxed text-muted-foreground">{paper.summary || t("no_data")}</p>
          </SectionCard>

          <SectionCard id="sec-2" title={`2. ${t("sec_claims")}`}>
            {safeArray(paper.main_claims).length ? (
              <ol className="list-decimal space-y-1.5 pl-5 text-sm">
                {safeArray(paper.main_claims).map((c, i) => <li key={i}>{c}</li>)}
              </ol>
            ) : (
              <p className="text-sm text-muted-foreground">{t("no_claims")}</p>
            )}
          </SectionCard>

          <SectionCard id="sec-3" title={`3. ${t("sec_evidence")}`}>
            <div className="mb-3 flex items-start gap-2 rounded-lg bg-muted/50 px-3 py-2 text-xs text-muted-foreground">
              <MousePointerClick className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" /> {t("inspector_hint")}
            </div>
            {checks.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("no_data")}</p>
            ) : (
              <div className="space-y-3">
                {checks.map((c, idx) => (
                  <article
                    key={`${c.claim_number}-${idx}`}
                    id={`claim-card-${idx}`}
                    aria-label={t("claim_label", { n: c.claim_number })}
                    className={`rounded-lg border p-4 transition-shadow ${
                      focusedClaim === idx ? "border-primary ring-2 ring-primary/20" : ""
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-bold">{c.claim_id ? `${c.claim_id} · ` : ""}{t("claim_label", { n: c.claim_number })}</span>
                      <StatusBadge label={c.verdict} t={t} kind="verdict" />
                    </div>
                    <p className="mt-1.5 text-sm font-medium">{c.claim_text}</p>
                    <p className="mt-1 text-xs text-muted-foreground">{c.rationale}</p>
                    {safeArray(c.subclaims).length > 0 && (
                      <div className="mt-3 space-y-2 border-l-2 border-primary/30 pl-3">
                        {safeArray(c.subclaims).map((sub) => (
                          <div key={sub.subclaim_id} className="rounded-md bg-muted/40 p-2.5 text-xs">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="font-semibold">{sub.subclaim_id}: {sub.text}</span>
                              <StatusBadge label={sub.verdict} t={t} kind="verdict" />
                            </div>
                            <p className="mt-1 text-muted-foreground">{sub.rationale}</p>
                            {safeArray(sub.citations).length > 0 && (
                              <div className="mt-1.5 flex flex-wrap gap-1">
                                {safeArray(sub.citations).map((scit, sIdx) => (
                                  <Button
                                    key={`${scit.chunk_id}-${sIdx}`}
                                    type="button"
                                    variant="outline"
                                    size="sm"
                                    onClick={() => onInspect(safeArray(sub.citations), sIdx)}
                                    className="h-auto rounded-full px-2 py-0.5 text-[11px]"
                                  >
                                    {scit.verified ? "✓" : "?"} {scit.source_file} · {scit.location}
                                  </Button>
                                ))}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                    {c.verdict === "Cannot be assessed" && (
                      <div className="mt-2 rounded-md border bg-muted/50 px-3 py-2 text-xs text-muted-foreground">
                        ⓘ {t("cannot_explain_specific")}
                      </div>
                    )}
                    <div className="mt-2.5 flex flex-wrap gap-1.5">
                      {safeArray(c.citations).length === 0 ? (
                        <span className="text-xs text-muted-foreground">{t("no_citations")}</span>
                      ) : (
                        safeArray(c.citations).map((cit, cIdx) => (
                          <Button
                            key={`${cit.chunk_id}-${cIdx}`}
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => onInspect(safeArray(c.citations), cIdx)}
                            title={`${cit.source_file} · ${cit.location}`}
                            className="h-auto max-w-full gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium"
                          >
                            <span aria-hidden="true">{cit.verified ? "✓" : "?"}</span>
                            <span className="truncate">{cit.source_file} · {cit.location}</span>
                          </Button>
                        ))
                      )}
                    </div>
                  </article>
                ))}
              </div>
            )}
          </SectionCard>

          <SectionCard id="sec-4" title={`4. ${t("sec_data")}`}>
            <div className="space-y-3 text-sm">
              {[
                { label: t("verified_lbl"), items: safeArray(dc.verified), tone: "text-emerald-700 dark:text-emerald-300" },
                { label: t("failed_lbl"), items: safeArray(dc.failed), tone: "text-rose-700 dark:text-rose-300" },
                { label: t("not_run_lbl"), items: safeArray(dc.could_not_run), tone: "text-muted-foreground" },
              ].map(({ label, items, tone }) => (
                <div key={label}>
                  <div className="flex items-center gap-2">
                    <strong>{label}</strong>
                    <Badge variant="secondary" className="h-5 px-1.5 text-[10px]">{items.length}</Badge>
                  </div>
                  <ul className={`mt-1 list-disc pl-5 ${tone}`}>
                    {items.map((x, i) => <li key={i}>{x}</li>)}
                    {!items.length && <li className="list-none text-muted-foreground">{t("no_data")}</li>}
                  </ul>
                </div>
              ))}
              {safeArray(dc.quantitative_checks).length > 0 && (
                <div className="mt-3 overflow-x-auto rounded-lg border">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b bg-muted/50">
                      <tr>
                        <th className="px-3 py-2 font-semibold">Métrica / Afirmación</th>
                        <th className="px-3 py-2 font-semibold">Recalculado</th>
                        <th className="px-3 py-2 font-semibold">Publicado</th>
                        <th className="px-3 py-2 font-semibold">Diferencia</th>
                        <th className="px-3 py-2 font-semibold">Estado</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y">
                      {safeArray(dc.quantitative_checks).map((qc, i) => (
                        <tr key={i}>
                          <td className="px-3 py-2 font-medium">{qc.claim_or_metric}<div className="text-[11px] font-normal text-muted-foreground">{qc.data_used}</div></td>
                          <td className="px-3 py-2">{qc.recomputed_result}</td>
                          <td className="px-3 py-2">{qc.published_result}</td>
                          <td className="px-3 py-2">{qc.difference}</td>
                          <td className="px-3 py-2"><Badge variant="outline">{qc.status}</Badge></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </SectionCard>

          <SectionCard id="sec-5" title={`5. ${t("sec_gaps")}`}>
            <div className="grid gap-4 md:grid-cols-2">
              {[
                { label: t("problems_found"), items: safeArray(rg.documented_problems) },
                { label: t("missing_info"), items: safeArray(rg.missing_information) },
              ].map(({ label, items }) => (
                <div key={label} className="rounded-lg border p-3.5 text-sm">
                  <strong className="text-xs tracking-wider uppercase">{label}</strong>
                  <ul className="mt-2 list-disc space-y-1 pl-4 text-muted-foreground">
                    {items.map((x, i) => <li key={i}>{x}</li>)}
                    {!items.length && <li className="list-none">{t("no_data")}</li>}
                  </ul>
                </div>
              ))}
            </div>
            {safeArray(rg.possible_inconsistencies).length > 0 && (
              <div className="mt-4 space-y-2">
                <strong className="text-xs tracking-wider uppercase">Posibles inconsistencias y poblaciones analíticas</strong>
                {safeArray(rg.possible_inconsistencies).map((inc, i) => (
                  <div key={i} className="rounded-lg border p-3 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="outline">{inc.category}</Badge>
                      <Badge variant="secondary">{inc.severity}</Badge>
                      <span className="font-semibold">{inc.description}</span>
                    </div>
                    <p className="mt-1 text-muted-foreground">{inc.explanation}</p>
                    <p className="mt-1 text-[11px] text-muted-foreground">Fuente: {inc.evidence_source} · {safeArray(inc.locations).join(", ")}</p>
                  </div>
                ))}
              </div>
            )}
            {safeArray(rg.experimental_design_limitations).length > 0 && (
              <div className="mt-4 rounded-lg border p-3.5 text-sm">
                <strong className="text-xs tracking-wider uppercase">Limitaciones del diseño experimental</strong>
                <ul className="mt-2 list-disc space-y-1 pl-4 text-muted-foreground">
                  {safeArray(rg.experimental_design_limitations).map((x, i) => <li key={i}>{x}</li>)}
                </ul>
              </div>
            )}
          </SectionCard>

          <SectionCard id="sec-6" title={`6. ${t("sec_questions")}`}>
            <div className="mb-2 flex justify-end">
              <Button variant="outline" size="sm" onClick={() => copy(safeArray(paper.questions_for_authors).join("\n"), t("toast_questions_copied"))}>
                <Copy className="size-4" /> {t("copy_questions")}
              </Button>
            </div>
            {safeArray(paper.questions_for_authors).length ? (
              <ul className="list-disc space-y-1 pl-5 text-sm">
                {safeArray(paper.questions_for_authors).map((q, i) => <li key={i}>{q}</li>)}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">{t("no_questions")}</p>
            )}
          </SectionCard>

          <SectionCard id="sec-7" title={`7. ${isContingency ? t("status_contingency") : t("sec_rec")}`}>
            {isContingency ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <ContingencyBadge t={t} title={errorCause || undefined} />
                  <Badge variant="secondary" className="rounded-full font-normal">{t("contingency_recommendation")}</Badge>
                </div>
                <p className="mt-3 text-sm text-muted-foreground">
                  {errorCause ? t("contingency_body", { cause: errorCause }) : t("contingency_no_cause")}
                </p>
                <Separator className="my-3" />
                <h3 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">{t("contingency_technical_detail")}</h3>
                <p className="mt-1 text-sm">{paper.recommendation_rationale || t("no_data")}</p>
              </>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge label={paper.recommendation} t={t} kind="recommendation" />
                  <ConfidenceBadge value={paper.confidence} t={t} />
                </div>
                <Separator className="my-3" />
                <h3 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">{t("rec_rationale")}</h3>
                <p className="mt-1 text-sm">{paper.recommendation_rationale || t("no_data")}</p>
                {(safeArray(paper.strengths).length > 0 || safeArray(paper.weaknesses).length > 0 || safeArray(paper.audit_limitations).length > 0) && (
                  <div className="mt-4 grid gap-3 md:grid-cols-3 text-xs">
                    {safeArray(paper.strengths).length > 0 && (
                      <div className="rounded-lg border p-3"><strong>Fortalezas</strong><ul className="mt-1.5 list-disc space-y-1 pl-4 text-muted-foreground">{safeArray(paper.strengths).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
                    )}
                    {safeArray(paper.weaknesses).length > 0 && (
                      <div className="rounded-lg border p-3"><strong>Debilidades</strong><ul className="mt-1.5 list-disc space-y-1 pl-4 text-muted-foreground">{safeArray(paper.weaknesses).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
                    )}
                    {safeArray(paper.audit_limitations).length > 0 && (
                      <div className="rounded-lg border p-3"><strong>Limitaciones de la auditoría</strong><ul className="mt-1.5 list-disc space-y-1 pl-4 text-muted-foreground">{safeArray(paper.audit_limitations).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
                    )}
                  </div>
                )}
              </>
            )}
          </SectionCard>
        </div>
      </div>
    </div>
  );
}
