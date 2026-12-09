import type { ReactNode } from "react";
import {
  AlertTriangle,
  BadgeCheck,
  CheckCircle2,
  CircleHelp,
  FileSearch,
  GitCompare,
  ListChecks,
  Scale,
  ShieldCheck,
} from "lucide-react";
import type {
  Citation,
  EconomicAnalysisItem,
  EvidenceRecovery,
  Finding,
  MetricComparison,
  ReviewDossier,
  SampleSizeInvestigation,
  VerificationRecord,
} from "../types";
import type { TFunc } from "../i18n";
import { safeArray } from "../lib/format";
import { cn } from "@/lib/utils";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

interface Props {
  paper: ReviewDossier;
  t: TFunc;
  onInspect: (citations: Citation[], idx: number) => void;
}

const TONES = {
  emerald: "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  rose: "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300",
  amber: "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  blue: "border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-300",
  violet: "border-violet-500/30 bg-violet-500/10 text-violet-700 dark:text-violet-300",
  cyan: "border-cyan-500/30 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300",
  slate: "border-slate-500/30 bg-slate-500/10 text-slate-700 dark:text-slate-300",
} as const;

type Tone = keyof typeof TONES;

function toneForStatus(status: string): Tone {
  if (["satisfactory", "consistent", "supported", "verified", "evidence_found", "located_relevant"].includes(status)) return "emerald";
  if (["discrepancy", "confirmed_error", "confirmed_contradiction", "not_supported", "contradicted", "contradicts_claim"].includes(status)) return "rose";
  if (["not_performed", "execution_error", "not_reproducible"].includes(status)) return "slate";
  if (["not_comparable", "different_populations", "not_equivalent", "partially_supported", "apparent_discrepancy"].includes(status)) return "amber";
  if (["evidence_found"].includes(status)) return "emerald";
  return "blue";
}

function toneForCategory(category: string): Tone {
  if (category === "structural") return "blue";
  if (category === "quantitative") return "cyan";
  if (category === "methodological") return "violet";
  if (category === "computational") return "emerald";
  return "slate";
}

function MiniStat({ icon: Icon, label, value, tone }: { icon: typeof BadgeCheck; label: string; value: string; tone: Tone }) {
  return (
    <div className="rounded-xl border border-border/60 bg-background/35 p-2.5">
      <div className="flex items-center gap-1.5 text-[9px] font-semibold tracking-[0.1em] text-muted-foreground uppercase">
        <span className={cn("flex size-5 items-center justify-center rounded-md border", TONES[tone])}>
          <Icon className="size-3" aria-hidden="true" />
        </span>
        <span className="truncate">{label}</span>
      </div>
      <div className="mt-1 text-lg font-bold tracking-tight">{value}</div>
    </div>
  );
}

function CitationChips({ citations, t, onInspect }: { citations?: Citation[]; t: TFunc; onInspect: (c: Citation[], idx: number) => void }) {
  const list = safeArray(citations);
  if (!list.length) return <span className="text-[11px] text-muted-foreground">{t("precision_no_citations")}</span>;
  return (
    <div className="flex flex-wrap gap-1.5">
      {list.map((cit, idx) => (
        <Button
          key={`${cit.chunk_id}-${idx}`}
          type="button"
          variant="outline"
          size="sm"
          onClick={() => onInspect(list, idx)}
          title={`${cit.source_file} · ${cit.location}`}
          className={cn(
            "h-auto max-w-full gap-1 rounded-full px-2 py-0.5 text-[10px] font-normal",
            cit.verified
              ? "border-emerald-500/30 bg-emerald-500/[0.06] text-emerald-700 hover:bg-emerald-500/10 dark:text-emerald-300"
              : "border-amber-500/30 bg-amber-500/[0.06] text-amber-700 hover:bg-amber-500/10 dark:text-amber-300",
          )}
        >
          {cit.verified ? <CheckCircle2 className="size-3 shrink-0" aria-hidden="true" /> : <CircleHelp className="size-3 shrink-0" aria-hidden="true" />}
          <span className="truncate">{cit.source_file} · {cit.location}</span>
        </Button>
      ))}
    </div>
  );
}

function LedgerRecord({ record, t }: { record: VerificationRecord; t: TFunc }) {
  return (
    <div className="rounded-lg border border-border/60 bg-background/30 p-2.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="outline" className={cn("rounded-full font-mono text-[9px] font-normal", TONES[toneForStatus(record.status)])}>
          {record.status}
        </Badge>
        <Badge variant="outline" className={cn("rounded-full text-[9px] font-normal", TONES[toneForCategory(record.category)])}>
          {record.category}
        </Badge>
        <span className="font-mono text-[9px] text-muted-foreground">{record.check_id}</span>
      </div>
      <p className="mt-1 text-xs leading-relaxed">{record.description}</p>
      {(record.method || record.source || record.details) && (
        <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-[10px] text-muted-foreground">
          {record.method && <><dt className="font-semibold">{t("precision_method")}</dt><dd>{record.method}</dd></>}
          {record.source && <><dt className="font-semibold">{t("precision_source")}</dt><dd>{record.source}</dd></>}
          {record.details && <><dt className="font-semibold">{t("precision_details")}</dt><dd>{record.details}</dd></>}
        </dl>
      )}
    </div>
  );
}

function FindingCard({ finding, t, onInspect }: { finding: Finding; t: TFunc; onInspect: (c: Citation[], idx: number) => void }) {
  return (
    <div className="rounded-lg border border-border/60 bg-background/30 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="outline" className={cn("rounded-full text-[10px] font-normal", TONES[toneForStatus(finding.finding_type)])}>
          {finding.finding_type}
        </Badge>
        <Badge variant="outline" className="rounded-full text-[10px] font-normal">
          {t("precision_severity")}: {finding.severity}
        </Badge>
        <Badge variant="outline" className="rounded-full text-[10px] font-normal">
          {t("precision_confidence")}: {finding.confidence}
        </Badge>
        {finding.finding_id && <span className="font-mono text-[9px] text-muted-foreground">{finding.finding_id}</span>}
      </div>
      <p className="mt-1.5 text-sm font-medium leading-relaxed">{finding.statement}</p>
      {finding.explanation && <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{finding.explanation}</p>}
      {(finding.evidence_source || safeArray(finding.locations).length > 0) && (
        <p className="mt-1 text-[10px] text-muted-foreground">
          {finding.evidence_source}
          {finding.evidence_source && safeArray(finding.locations).length > 0 ? " · " : ""}
          {safeArray(finding.locations).join(", ")}
        </p>
      )}
      {finding.recommended_action && (
        <p className="mt-1 text-[11px]">
          <span className="font-semibold">{t("precision_action")}:</span> {finding.recommended_action}
        </p>
      )}
      <div className="mt-2">
        <CitationChips citations={finding.citations} t={t} onInspect={onInspect} />
      </div>
    </div>
  );
}

function MetricComparisonCard({ comparison, t, onInspect }: { comparison: MetricComparison; t: TFunc; onInspect: (c: Citation[], idx: number) => void }) {
  const spec = (label: string, value?: string, detail?: string) => (
    <div className="rounded-lg border border-border/60 bg-muted/20 p-2.5">
      <div className="text-[9px] font-semibold tracking-wider text-muted-foreground uppercase">{label}</div>
      <div className="mt-0.5 font-mono text-xs font-semibold">{value || "—"}</div>
      {detail && <div className="mt-0.5 text-[10px] text-muted-foreground">{detail}</div>}
    </div>
  );
  return (
    <div className="rounded-lg border border-border/60 bg-background/30 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="outline" className={cn("rounded-full text-[10px] font-normal", TONES[toneForStatus(comparison.comparability)])}>
          {t("precision_comparability")}: {comparison.comparability}
        </Badge>
        <Badge variant="outline" className={cn("rounded-full text-[10px] font-normal", TONES[toneForStatus(comparison.status)])}>
          {comparison.status}
        </Badge>
        {comparison.comparison_id && <span className="font-mono text-[9px] text-muted-foreground">{comparison.comparison_id}</span>}
      </div>
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        {spec(t("data_table_published"), comparison.published?.value, [comparison.published?.metric_name, comparison.published?.definition].filter(Boolean).join(" · "))}
        {spec(t("data_table_recomputed"), comparison.recomputed?.value, [comparison.recomputed?.metric_name, comparison.recomputed?.definition].filter(Boolean).join(" · "))}
      </div>
      {comparison.explanation && <p className="mt-2 text-xs leading-relaxed">{comparison.explanation}</p>}
      {comparison.comparability_reason && <p className="mt-1 text-[11px] text-muted-foreground">{comparison.comparability_reason}</p>}
      {safeArray(comparison.differences).length > 0 && (
        <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-[11px] text-muted-foreground">
          {safeArray(comparison.differences).map((d, i) => <li key={i}>{d}</li>)}
        </ul>
      )}
      <div className="mt-2">
        <CitationChips citations={comparison.citations} t={t} onInspect={onInspect} />
      </div>
    </div>
  );
}

function SampleCard({ item, t, onInspect }: { item: SampleSizeInvestigation; t: TFunc; onInspect: (c: Citation[], idx: number) => void }) {
  const row = (label: string, value?: string) => value ? (
    <div className="flex gap-1.5 text-[11px]">
      <span className="shrink-0 font-semibold text-muted-foreground">{label}:</span>
      <span>{value}</span>
    </div>
  ) : null;
  return (
    <div className="rounded-lg border border-border/60 bg-background/30 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="outline" className={cn("rounded-full text-[10px] font-normal", TONES[toneForStatus(item.assessment)])}>
          {item.assessment}
        </Badge>
        {item.investigation_id && <span className="font-mono text-[9px] text-muted-foreground">{item.investigation_id}</span>}
      </div>
      <div className="mt-1.5 space-y-0.5">
        {row(t("precision_population"), item.population)}
        {row(t("precision_sample_size"), [item.sample_size, item.location].filter(Boolean).join(" · "))}
        {row(t("precision_analysis_use"), item.analysis_use)}
        {row(t("precision_exclusions"), item.exclusions)}
        {row(t("precision_subcohort"), item.subcohort)}
      </div>
      {item.explanation && <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">{item.explanation}</p>}
      <div className="mt-2">
        <CitationChips citations={item.citations} t={t} onInspect={onInspect} />
      </div>
    </div>
  );
}

function EconomicCard({ item, t, onInspect }: { item: EconomicAnalysisItem; t: TFunc; onInspect: (c: Citation[], idx: number) => void }) {
  return (
    <div className="rounded-lg border border-border/60 bg-background/30 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="outline" className="rounded-full text-[10px] font-normal">{item.claimed_type}</Badge>
        <Badge variant="outline" className={cn("rounded-full text-[10px] font-normal", TONES[toneForStatus(item.assessment)])}>
          {t("precision_assessment")}: {item.assessment}
        </Badge>
        {item.analysis_id && <span className="font-mono text-[9px] text-muted-foreground">{item.analysis_id}</span>}
      </div>
      {item.evidence_quote && (
        <blockquote className="mt-1.5 border-l-2 border-primary/30 pl-2.5 text-xs leading-relaxed text-muted-foreground">
          “{item.evidence_quote}”
        </blockquote>
      )}
      {safeArray(item.components_present).length > 0 && (
        <p className="mt-1.5 text-[11px]">
          <span className="font-semibold">{t("precision_components")}:</span> {safeArray(item.components_present).join(", ")}
        </p>
      )}
      {item.explanation && <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{item.explanation}</p>}
      <div className="mt-2">
        <CitationChips citations={item.citations} t={t} onInspect={onInspect} />
      </div>
    </div>
  );
}

function RecoveryCard({ item, t, onInspect }: { item: EvidenceRecovery; t: TFunc; onInspect: (c: Citation[], idx: number) => void }) {
  return (
    <div className="rounded-lg border border-border/60 bg-background/30 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="outline" className={cn("rounded-full text-[10px] font-normal", TONES[toneForStatus(item.outcome)])}>
          {t("precision_outcome")}: {item.outcome}
        </Badge>
        {item.claim_id && <span className="font-mono text-[9px] text-muted-foreground">{item.claim_id}</span>}
      </div>
      {item.claim_text && <p className="mt-1.5 text-sm font-medium leading-relaxed">{item.claim_text}</p>}
      <div className="mt-1 flex flex-wrap gap-2 text-[11px] text-muted-foreground">
        <span><span className="font-semibold">{t("precision_before")}:</span> {item.verdict_before}</span>
        <span><span className="font-semibold">{t("precision_after")}:</span> {item.verdict_after}</span>
      </div>
      {safeArray(item.searched_scope).length > 0 && (
        <p className="mt-1 text-[11px] text-muted-foreground">
          <span className="font-semibold">{t("precision_scope")}:</span> {safeArray(item.searched_scope).join(", ")}
        </p>
      )}
      {item.explanation && <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{item.explanation}</p>}
      <div className="mt-2">
        <CitationChips citations={item.candidate_citations} t={t} onInspect={onInspect} />
      </div>
    </div>
  );
}

function Section({
  value,
  title,
  count,
  icon: Icon,
  children,
}: {
  value: string;
  title: string;
  count: number;
  icon: typeof BadgeCheck;
  children: ReactNode;
}) {
  return (
    <AccordionItem value={value} className="rounded-xl border border-border/60 bg-muted/10 px-3">
      <AccordionTrigger className="py-2.5 text-xs hover:no-underline">
        <span className="flex items-center gap-2">
          <Icon className="size-3.5 text-primary" aria-hidden="true" />
          <span className="font-semibold">{title}</span>
          <Badge variant="secondary" className="h-5 px-1.5 font-mono text-[9px]">{count}</Badge>
        </span>
      </AccordionTrigger>
      <AccordionContent className="pb-3">{children}</AccordionContent>
    </AccordionItem>
  );
}

export function PrecisionPanel({ paper, t, onInspect }: Props) {
  const register = paper.verification_register;
  const summary = register?.summary;
  const findings = safeArray(paper.findings);
  const comparisons = safeArray(paper.metric_comparisons);
  const samples = safeArray(paper.sample_size_investigations);
  const economics = safeArray(paper.economic_analysis);
  const recovery = safeArray(paper.evidence_recovery);
  const records = safeArray(register?.records);

  if (!summary && !findings.length && !comparisons.length && !samples.length && !economics.length && !recovery.length) {
    return null;
  }

  const executed = summary?.executed ?? 0;
  const total = summary?.total ?? records.length;
  const recoveryFound = recovery.filter((r) => r.outcome === "evidence_found").length;

  return (
    <Card id="precision-panel" className="gap-3 py-4 scroll-mt-20">
      <CardHeader className="px-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-xl border border-primary/25 bg-primary/10 text-primary">
              <ShieldCheck className="size-4" aria-hidden="true" />
            </span>
            <div>
              <CardTitle className="text-base">{t("precision_title")}</CardTitle>
              <CardDescription>{t("precision_sub")}</CardDescription>
            </div>
          </div>
          <Badge variant="outline" className="rounded-full font-mono text-[10px]">
            {t("precision_verifications")}: {executed}/{total}
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-3 px-5">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          <MiniStat icon={BadgeCheck} label={t("precision_verifications")} value={`${executed}/${total}`} tone="blue" />
          <MiniStat icon={AlertTriangle} label={t("precision_discrepancies")} value={String(summary?.discrepancies ?? 0)} tone="rose" />
          <MiniStat icon={CircleHelp} label={t("precision_inconclusive")} value={String(summary?.inconclusive ?? 0)} tone="amber" />
          <MiniStat icon={ListChecks} label={t("precision_findings")} value={String(findings.length)} tone="violet" />
          <MiniStat icon={GitCompare} label={t("precision_comparisons")} value={String(comparisons.length)} tone="cyan" />
          <MiniStat icon={FileSearch} label={t("precision_recovery")} value={`${recoveryFound}/${recovery.length}`} tone="emerald" />
        </div>

        {summary && (
          <div className="flex flex-wrap gap-1.5">
            <Badge variant="outline" className={cn("rounded-full text-[10px] font-normal", TONES.emerald)}>
              {t("precision_satisfactory")}: {summary.satisfactory}
            </Badge>
            <Badge variant="outline" className={cn("rounded-full text-[10px] font-normal", TONES.slate)}>
              {t("precision_not_performed")}: {summary.not_performed}
            </Badge>
            <Badge variant="outline" className={cn("rounded-full text-[10px] font-normal", TONES.rose)}>
              {t("precision_execution_errors")}: {summary.execution_errors}
            </Badge>
          </div>
        )}

        <Accordion type="multiple" className="space-y-1.5">
          <Section value="ledger" title={t("precision_ledger")} count={records.length} icon={BadgeCheck}>
            {summary && (
              <div className="mb-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
                {(["structural", "quantitative", "methodological", "computational"] as const).map((category) => {
                  const counts = summary.by_category?.[category] || {};
                  const categoryTotal = Object.values(counts).reduce((sum, n) => sum + n, 0);
                  return (
                    <div key={category} className="rounded-lg border border-border/60 bg-background/30 p-2">
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-[9px] font-semibold tracking-wider text-muted-foreground uppercase">{category}</span>
                        <Badge variant="secondary" className="h-4 px-1 font-mono text-[9px]">{categoryTotal}</Badge>
                      </div>
                      <div className="mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-[9px] text-muted-foreground">
                        {Object.entries(counts).map(([status, n]) => <span key={status}>{status}: {n}</span>)}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
            {records.length ? (
              <div className="max-h-80 space-y-1.5 overflow-y-auto pr-1">
                {records.map((record) => <LedgerRecord key={record.check_id} record={record} t={t} />)}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">{t("precision_empty")}</p>
            )}
          </Section>

          <Section value="findings" title={t("precision_findings")} count={findings.length} icon={ListChecks}>
            {findings.length ? (
              <div className="space-y-2">
                {findings.map((finding, idx) => <FindingCard key={finding.finding_id || idx} finding={finding} t={t} onInspect={onInspect} />)}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">{t("precision_empty")}</p>
            )}
          </Section>

          <Section value="comparisons" title={t("precision_metrics")} count={comparisons.length} icon={GitCompare}>
            {comparisons.length ? (
              <div className="space-y-2">
                {comparisons.map((comparison, idx) => <MetricComparisonCard key={comparison.comparison_id || idx} comparison={comparison} t={t} onInspect={onInspect} />)}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">{t("precision_empty")}</p>
            )}
          </Section>

          <Section value="samples" title={t("precision_samples")} count={samples.length} icon={Scale}>
            {samples.length ? (
              <div className="space-y-2">
                {samples.map((item, idx) => <SampleCard key={item.investigation_id || idx} item={item} t={t} onInspect={onInspect} />)}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">{t("precision_empty")}</p>
            )}
          </Section>

          <Section value="economics" title={t("precision_economics")} count={economics.length} icon={Scale}>
            {economics.length ? (
              <div className="space-y-2">
                {economics.map((item, idx) => <EconomicCard key={item.analysis_id || idx} item={item} t={t} onInspect={onInspect} />)}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">{t("precision_empty")}</p>
            )}
          </Section>

          <Section value="recovery" title={t("precision_recovery")} count={recovery.length} icon={FileSearch}>
            {recovery.length ? (
              <div className="space-y-2">
                {recovery.map((item, idx) => <RecoveryCard key={item.claim_id || idx} item={item} t={t} onInspect={onInspect} />)}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">{t("precision_empty")}</p>
            )}
          </Section>
        </Accordion>
      </CardContent>
    </Card>
  );
}
