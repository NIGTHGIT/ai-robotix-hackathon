import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Download,
  FileText,
  Loader2,
  Play,
  Printer,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import type { Lang } from "@/i18n";
import type { OnToast } from "@/types";
import { apiFetch } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

export interface EvalSubtest {
  test_id: string;
  criterion_id: string;
  name: string;
  description: string;
  internal_weight: number;
  expected: string;
  obtained: string;
  status: "PASS" | "FAIL" | "PARTIAL" | "NOT_RUN" | "BLOCKED";
  score: number;
  max_score: number;
  evidence: string;
  duration_ms: number;
  subjective_rubric?: boolean;
  test_nature?: "scientific_capability" | "structural_check";
}

export interface StabilityMetrics {
  runs_count: number;
  run_ids?: string[];
  papers_count: number;
  papers?: string[];
  claim_set_jaccard: number;
  verdict_agreement: number;
  citation_agreement: number;
  evidence_location_accuracy: number;
  recommendation_agreement: number;
  confidence_variance: number;
  cost_variation?: { min: number; max: number; mean: number; stdev: number };
  time_variation?: { min: number; max: number; mean: number; stdev: number };
  recurring_errors?: Record<string, number>;
}

export interface StabilityComparisonPaper {
  paper_id: string;
  recommendation_a?: string;
  recommendation_b?: string;
  recommendation_changed?: boolean;
  confidence_a?: string;
  confidence_b?: string;
  confidence_changed?: boolean;
  jaccard?: number;
  verdict_agreement?: number;
  citation_agreement?: number;
  matched?: Array<{
    claim_id: string;
    similarity: number;
    claim_a: string;
    claim_b: string;
    verdict_a: string;
    verdict_b: string;
    pages_a: number[];
    pages_b: number[];
    wording_changed: boolean;
    verdict_changed: boolean;
    evidence_changed: boolean;
    page_changed: boolean;
    explanation: string;
  }>;
  new_claims?: Array<{ claim_id: string; claim_text: string; verdict: string; explanation: string }>;
  disappeared_claims?: Array<{ claim_id: string; claim_text: string; verdict: string; explanation: string }>;
}

export interface StabilityPayload {
  metrics: StabilityMetrics;
  available_runs: Array<{ run_id: string; title?: string; mode?: string }>;
  comparison: {
    run_a_id: string;
    run_b_id: string;
    papers_compared: number;
    claim_set_jaccard: number;
    verdict_agreement: number;
    citation_agreement: number;
    recommendation_agreement: number;
    confidence_changes: number;
    per_paper: StabilityComparisonPaper[];
  } | null;
}

export interface BenchmarkVariabilityEntry {
  mean: number;
  stdev: number;
  min: number;
  max: number;
}

export interface BenchmarkRecord {
  benchmark_id: string;
  created_at: string;
  engine_version: string;
  git_commit: string;
  model: string;
  provider: string;
  prompt_version: string;
  documents_hash: string;
  run_config?: { repeats?: number; dry_run?: boolean };
  repetitions: Array<{
    run_id: string;
    elapsed_seconds?: number;
    input_tokens?: number;
    output_tokens?: number;
    cost_usd?: number;
    questions_count?: number;
    claim_metrics?: { total?: number; verified?: number; cannot_be_assessed?: number };
  }>;
  variability: {
    cost_usd?: BenchmarkVariabilityEntry;
    elapsed_seconds?: BenchmarkVariabilityEntry;
    verified_claims?: BenchmarkVariabilityEntry;
    cannot_be_assessed?: BenchmarkVariabilityEntry;
    grounding_rate?: BenchmarkVariabilityEntry;
    questions_count?: BenchmarkVariabilityEntry;
    verdict_consistency?: number | null;
    subclaim_stability?: number | null;
    evidence_stability?: number | null;
    recommendation_agreement?: number | null;
    confidence_variance?: number | null;
  };
  errors?: Array<{ repetition: number; error: string }>;
}

export interface BenchmarkComparison {
  comparable: boolean;
  blockers: string[];
  same_documents: boolean;
  same_configuration: boolean;
  code_changed: boolean;
  engine_a?: string;
  engine_b?: string;
  deltas: Record<string, {
    a_mean: number;
    b_mean: number;
    delta: number;
    observed_variability: number;
    exceeds_variability: boolean;
    direction: string;
  }>;
  interpretation: string;
}

export interface BenchmarkPayload {
  available: boolean;
  benchmarks: BenchmarkRecord[];
  comparison: BenchmarkComparison | null;
  measurement_note?: string;
}

export interface BenchmarkIntegrity {
  version: string;
  date: string;
  duration_ms: number;
  documents_evaluated: number;
  unseen_pct: number;
  disciplines: string[];
  reference_claims_count: number;
  manually_verified_citations: number;
  adversarial_total: number;
  adversarial_passed: number;
  adversarial_cases: { case: string; passed: boolean; verdict: string }[];
  metrics: {
    precision: number;
    recall: number;
    f1_score: number;
    verdict_accuracy: number;
    citation_accuracy: number;
    page_accuracy: number;
    abstention_accuracy: number;
    confusion: { tp: number; fp: number; tn: number; fn: number };
  };
}

interface AuditMetricsPayload {
  available: boolean;
  metrics: {
    mode?: string;
    papers_completed?: number;
    papers_count?: number;
    elapsed_seconds?: number;
    cost_usd?: number;
    claim_metrics?: {
      total?: number;
      verified?: number;
      partially_supported?: number;
      contradicted?: number;
      cannot_be_assessed?: number;
      verdicts?: Record<string, number>;
      scientific_status?: Record<string, number>;
    };
    evidence_validation?: Record<string, number>;
    citation_validation?: Record<string, { numerator: number; denominator: number }>;
    quantitative_validation?: Record<string, { numerator: number; denominator: number }>;
    consistency_validation?: {
      contradictions_detected: number;
      contradictions_resolved: number;
      contradictions_pending: number;
      summary_consistent: { numerator: number; denominator: number };
      recommendation_consistent: { numerator: number; denominator: number };
      confidence_calibrated: { numerator: number; denominator: number };
      pre_publication_blocking_errors: number;
      pre_publication_passed: { numerator: number; denominator: number };
    };
    verification_level_metrics?: Record<string, { papers_with_level: number; performed: number; not_performed: number }>;
    provenance_metrics?: {
      executions_total: number;
      executions_linked: number;
      quantitative_checks: number;
      checks_with_execution: number;
      operations: Record<string, number>;
    };
    control_applicability_metrics?: Record<string, number>;
    evidence_match_metrics?: {
      literal: number;
      terms: number;
      bm25: number;
      semantic: number;
      none: number;
      rejected: number;
      rejection_reasons: Record<string, number>;
    };
    per_paper?: Record<string, {
      verified_citations?: number;
      total_citations?: number;
      claim_metrics?: {
        total?: number;
        verified?: number;
        partially_supported?: number;
        contradicted?: number;
        cannot_be_assessed?: number;
        verdicts?: Record<string, number>;
        scientific_status?: Record<string, number>;
      };
      verification_levels?: Record<string, { performed: boolean; status: string }>;
      reference_metrics?: {
        total?: number;
        located?: number;
        literal?: number;
        grounded?: number;
        direct_support?: number;
      };
      quantitative_outcomes?: Record<string, number>;
    }>;
    quantitative_outcomes?: Record<string, number>;
  };
}

export interface EvalCriterion {
  id: string;
  name_es: string;
  name_en: string;
  weight: number;
  description_es: string;
  description_en: string;
  score: number;
  pct: number;
  status: string;
  tests_count: number;
  passed_count: number;
  failed_count: number;
  not_run_count: number;
}

export interface EvalRunRecord {
  eval_id: string;
  created_at: number;
  created_at_iso: string;
  duration_seconds: number;
  provider: string;
  model: string;
  target_speed_s: number;
  total_score: number;
  max_score: number;
  pass_rate_pct: number;
  coverage_pct: number;
  completeness: "Complete" | "Provisional";
  total_tests: number;
  executed_count: number;
  passed_count: number;
  partial_count: number;
  failed_count: number;
  not_run_count: number;
  criteria: EvalCriterion[];
  tests: EvalSubtest[];
  benchmark_integrity?: BenchmarkIntegrity;
}

interface Props {
  lang: Lang;
  onToast: OnToast;
}

function statusBadge(status: string) {
  if (status === "PASS") return <Badge className="bg-emerald-600 text-white">PASS</Badge>;
  if (status === "PARTIAL") return <Badge className="bg-amber-600 text-white">PARTIAL</Badge>;
  if (status === "FAIL") return <Badge variant="destructive">FAIL</Badge>;
  return <Badge variant="secondary">{status}</Badge>;
}

function RadarChart({ criteria, lang }: { criteria: EvalCriterion[]; lang: Lang }) {
  const size = 290;
  const cx = size / 2;
  const cy = size / 2;
  const r = 98;
  const n = criteria.length || 7;
  const pts = criteria.map((c, i) => {
    const angle = (Math.PI * 2 * i) / n - Math.PI / 2;
    const ratio = Math.max(0, Math.min(1, (c.pct || 0) / 100));
    const x = cx + Math.cos(angle) * r * ratio;
    const y = cy + Math.sin(angle) * r * ratio;
    const lx = cx + Math.cos(angle) * (r + 22);
    const ly = cy + Math.sin(angle) * (r + 22);
    return { x, y, lx, ly, angle, c };
  });

  const rings = [0.25, 0.5, 0.75, 1.0];
  return (
    <svg viewBox={`0 0 ${size} ${size}`} className="mx-auto w-full max-w-[300px]" role="img" aria-label="Radar chart of 7 evaluation criteria">
      {rings.map((ring) => {
        const ringPts = Array.from({ length: n }, (_, i) => {
          const a = (Math.PI * 2 * i) / n - Math.PI / 2;
          return `${cx + Math.cos(a) * r * ring},${cy + Math.sin(a) * r * ring}`;
        }).join(" ");
        return <polygon key={ring} points={ringPts} fill="none" stroke="currentColor" className="text-border" strokeWidth="1" />;
      })}
      {pts.map((p, i) => {
        const ax = cx + Math.cos(p.angle) * r;
        const ay = cy + Math.sin(p.angle) * r;
        const shortName = (lang === "es" ? p.c.name_es : p.c.name_en).split(" ").slice(0, 2).join(" ");
        return (
          <g key={i}>
            <line x1={cx} y1={cy} x2={ax} y2={ay} stroke="currentColor" className="text-border" strokeWidth="1" />
            <text
              x={p.lx}
              y={p.ly}
              textAnchor="middle"
              dominantBaseline="middle"
              className="fill-muted-foreground text-[9px] font-medium"
            >
              {shortName}
            </text>
          </g>
        );
      })}
      <polygon
        points={pts.map((p) => `${p.x},${p.y}`).join(" ")}
        fill="currentColor"
        className="text-primary/25 stroke-primary"
        strokeWidth="2"
      />
      {pts.map((p, i) => (
        <circle key={i} cx={p.x} cy={p.y} r="3.5" className="fill-primary" />
      ))}
    </svg>
  );
}

function TrendChart({ runs }: { runs: EvalRunRecord[] }) {
  const ordered = [...runs].slice(0, 10).reverse();
  if (ordered.length < 2) {
    return (
      <p className="text-xs text-muted-foreground">
        Ejecuta al menos 2 evaluaciones para visualizar la evolución histórica de puntuación.
      </p>
    );
  }
  const w = 360;
  const h = 110;
  const pad = 18;
  const pts = ordered.map((r, i) => {
    const x = pad + (i / (ordered.length - 1)) * (w - pad * 2);
    const y = h - pad - (Math.max(0, Math.min(100, r.total_score)) / 100) * (h - pad * 2);
    return { x, y, r };
  });
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-full max-w-md" role="img" aria-label="Score history chart">
      <line x1={pad} y1={h - pad} x2={w - pad} y2={h - pad} stroke="currentColor" className="text-border" />
      <polyline
        fill="none"
        stroke="currentColor"
        className="text-primary"
        strokeWidth="2"
        points={pts.map((p) => `${p.x},${p.y}`).join(" ")}
      />
      {pts.map((p) => (
        <g key={p.r.eval_id}>
          <circle cx={p.x} cy={p.y} r="3.5" className="fill-primary" />
          <text x={p.x} y={p.y - 8} textAnchor="middle" className="fill-foreground text-[9px] font-semibold">
            {p.r.total_score}
          </text>
        </g>
      ))}
    </svg>
  );
}

export function EvaluationCenterView({ lang, onToast }: Props) {
  const [runs, setRuns] = useState<EvalRunRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [running, setRunning] = useState(false);
  const [loading, setLoading] = useState(true);
  const [targetSpeed, setTargetSpeed] = useState("5.0");
  const [critFilter, setCritFilter] = useState("ALL");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [activeCriterionId, setActiveCriterionId] = useState<string>("dossier_quality");
  const [auditMetrics, setAuditMetrics] = useState<AuditMetricsPayload | null>(null);
  const [benchmarks, setBenchmarks] = useState<BenchmarkPayload | null>(null);

  const loadHistory = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiFetch("/api/eval/history");
      if (res.ok) {
        const j = await res.json();
        const list: EvalRunRecord[] = j.runs || [];
        setRuns(list);
        if (list.length && !selectedId) setSelectedId(list[0].eval_id);
      }
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Error loading evaluation history", "error");
    } finally {
      setLoading(false);
    }
  }, [onToast, selectedId]);

  const [stability, setStability] = useState<StabilityPayload | null>(null);
  const [perfData, setPerfData] = useState<{
    runs: Array<{ run_id: string; mode?: string; elapsed_seconds: number; cost_usd: number; input_tokens: number; output_tokens: number; retries?: number; retry_wait_seconds?: number; llm_calls?: number }>;
    cache_entries: number;
    peak_memory_mb: number;
    baseline_seq_seconds: number;
    optimized_cached_seconds: number;
  } | null>(null);
  const [perfBench, setPerfBench] = useState<{ sequential_seconds: number; parallel_seconds: number; speedup_pct: number } | null>(null);
  const [perfRunning, setPerfRunning] = useState(false);
  const [runA, setRunA] = useState<string>("");
  const [runB, setRunB] = useState<string>("");
  const [benchRunning, setBenchRunning] = useState(false);

  const loadStability = useCallback(async (a?: string, b?: string) => {
    try {
      const qs = new URLSearchParams();
      if (a) qs.set("run_a", a);
      if (b) qs.set("run_b", b);
      const q = qs.toString() ? `?${qs.toString()}` : "";
      const res = await apiFetch(`/api/eval/stability${q}`);
      if (res.ok) {
        const j: StabilityPayload = await res.json();
        setStability(j);
        if (!a && j.comparison?.run_a_id) setRunA(j.comparison.run_a_id);
        if (!b && j.comparison?.run_b_id) setRunB(j.comparison.run_b_id);
      }
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void loadHistory();
    void loadStability();
    apiFetch("/api/eval/audit-metrics")
      .then((r) => (r.ok ? r.json() : null))
      .then((j: AuditMetricsPayload | null) => { if (j) setAuditMetrics(j); })
      .catch(() => {});
    apiFetch("/api/eval/performance")
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => { if (j) setPerfData(j); })
      .catch(() => {});
    apiFetch("/api/benchmarks")
      .then((r) => (r.ok ? r.json() : null))
      .then((j: BenchmarkPayload | null) => { if (j) setBenchmarks(j); })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const runPerfBench = async () => {
    setPerfRunning(true);
    try {
      const res = await apiFetch("/api/eval/performance/benchmark", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const j = await res.json();
      if (res.ok && j.ok) {
        setPerfBench(j);
        onToast(`Benchmark Seq ${j.sequential_seconds}s vs Par ${j.parallel_seconds}s (${j.speedup_pct}% más rápido)`, "success");
      }
    } catch {
      onToast("Error running performance benchmark", "error");
    } finally {
      setPerfRunning(false);
    }
  };

  const runStabilityBench = async () => {
    setBenchRunning(true);
    try {
      const res = await apiFetch("/api/eval/stability/benchmark", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ repeats: 5 }),
      });
      const j = await res.json();
      if (!res.ok) {
        onToast(j.error || "Stability benchmark failed", "error");
        return;
      }
      onToast(
        `Benchmark 5x: Jaccard ${(j.benchmark.claim_set_jaccard * 100).toFixed(1)}% · Veredictos ${(j.benchmark.verdict_agreement * 100).toFixed(1)}%`,
        "success",
      );
      await loadStability(runA, runB);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Error", "error");
    } finally {
      setBenchRunning(false);
    }
  };

  const runEval = async () => {
    setRunning(true);
    try {
      const res = await apiFetch("/api/eval/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target_speed_s: Number(targetSpeed) || 5.0 }),
      });
      const j = await res.json();
      if (!res.ok) {
        onToast(j.error || "Evaluation failed", "error");
        return;
      }
      const rec: EvalRunRecord = j.evaluation;
      setRuns((prev) => [rec, ...prev]);
      setSelectedId(rec.eval_id);
      onToast(
        lang === "es"
          ? `Evaluación completada: ${rec.total_score}/100 (${rec.completeness})`
          : `Evaluation finished: ${rec.total_score}/100 (${rec.completeness})`,
        "success",
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Error running evaluation", "error");
    } finally {
      setRunning(false);
    }
  };

  const activeRun = useMemo(
    () => runs.find((r) => r.eval_id === selectedId) || runs[0] || null,
    [runs, selectedId],
  );

  const filteredTests = useMemo(() => {
    if (!activeRun) return [];
    return activeRun.tests.filter((t) => {
      if (critFilter !== "ALL" && t.criterion_id !== critFilter) return false;
      if (statusFilter !== "ALL" && t.status !== statusFilter) return false;
      return true;
    });
  }, [activeRun, critFilter, statusFilter]);

  const activeCriterion = useMemo(() => {
    if (!activeRun) return null;
    return activeRun.criteria.find((c) => c.id === activeCriterionId) || activeRun.criteria[0] || null;
  }, [activeRun, activeCriterionId]);

  const criterionTests = useMemo(() => {
    if (!activeRun || !activeCriterion) return [];
    return activeRun.tests.filter((t) => t.criterion_id === activeCriterion.id);
  }, [activeRun, activeCriterion]);

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <CardTitle className="text-xl">Evaluation Center</CardTitle>
              {activeRun && (
                <Badge variant={activeRun.completeness === "Complete" ? "default" : "outline"}>
                  {activeRun.completeness} ({activeRun.coverage_pct}%)
                </Badge>
              )}
            </div>
            <CardDescription>
              {lang === "es"
                ? "Evaluación real y verificable según la rúbrica oficial del AI Robotix Hackathon 2026 (100 puntos)."
                : "Real evidence-based benchmark against official AI Robotix Hackathon 2026 weights (100 points)."}
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2 no-print">
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <span>{lang === "es" ? "Meta velocidad (s):" : "Speed target (s):"}</span>
              <Input
                type="number"
                step="0.5"
                min="0.5"
                value={targetSpeed}
                onChange={(e) => setTargetSpeed(e.target.value)}
                className="h-8 w-20 text-xs"
              />
            </label>
            <Button onClick={runEval} disabled={running}>
              {running ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />}
              {running ? (lang === "es" ? "Ejecutando..." : "Running...") : (lang === "es" ? "Ejecutar evaluación" : "Run evaluation")}
            </Button>
            {activeRun && (
              <>
                <Button variant="outline" size="sm" asChild>
                  <a href={`/api/eval/export/${encodeURIComponent(activeRun.eval_id)}.json`}>
                    <Download className="size-3.5" /> JSON
                  </a>
                </Button>
                <Button variant="outline" size="sm" asChild>
                  <a href={`/api/eval/export/${encodeURIComponent(activeRun.eval_id)}.md`}>
                    <FileText className="size-3.5" /> MD
                  </a>
                </Button>
                <Button variant="outline" size="sm" onClick={() => window.print()}>
                  <Printer className="size-3.5" /> PDF
                </Button>
              </>
            )}
          </div>
        </CardHeader>
      </Card>

      {auditMetrics?.available && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{lang === "es" ? "Métricas de la última auditoría" : "Latest audit metrics"}</CardTitle>
            <CardDescription>
              {lang === "es"
                ? `Ejecución ${auditMetrics.metrics.mode || "desconocida"}; ${auditMetrics.metrics.papers_completed ?? 0}/${auditMetrics.metrics.papers_count ?? 0} artículos; ${auditMetrics.metrics.elapsed_seconds ?? 0}s; $${(auditMetrics.metrics.cost_usd ?? 0).toFixed(4)}.`
                : `Run ${auditMetrics.metrics.mode || "unknown"}; ${auditMetrics.metrics.papers_completed ?? 0}/${auditMetrics.metrics.papers_count ?? 0} papers; ${auditMetrics.metrics.elapsed_seconds ?? 0}s; $${(auditMetrics.metrics.cost_usd ?? 0).toFixed(4)}.`}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {[
                [lang === "es" ? "Afirmaciones" : "Claims", `${auditMetrics.metrics.claim_metrics?.total ?? 0}`, `${lang === "es" ? "verificadas" : "verified"}: ${auditMetrics.metrics.claim_metrics?.verified ?? 0} · ${lang === "es" ? "contradichas" : "contradicted"}: ${auditMetrics.metrics.claim_metrics?.contradicted ?? 0} · ${lang === "es" ? "no evaluables" : "not assessable"}: ${auditMetrics.metrics.claim_metrics?.cannot_be_assessed ?? 0}`],
                [lang === "es" ? "Estado científico interno" : "Internal scientific status", `${auditMetrics.metrics.claim_metrics?.scientific_status?.partially_supported ?? auditMetrics.metrics.claim_metrics?.partially_supported ?? 0} ${lang === "es" ? "parciales" : "partial"}`, `${lang === "es" ? "respaldadas" : "supported"}: ${auditMetrics.metrics.claim_metrics?.scientific_status?.supported ?? 0} · ${lang === "es" ? "insuficientes" : "insufficient"}: ${auditMetrics.metrics.claim_metrics?.scientific_status?.insufficient_evidence ?? 0} · ${lang === "es" ? "no evaluables" : "not assessable"}: ${auditMetrics.metrics.claim_metrics?.scientific_status?.not_assessable ?? 0}`],
                [lang === "es" ? "Citas localizadas literalmente" : "Literally located citations", `${Object.values(auditMetrics.metrics.per_paper || {}).reduce((sum, p) => sum + (p.verified_citations || 0), 0)} / ${Object.values(auditMetrics.metrics.per_paper || {}).reduce((sum, p) => sum + (p.total_citations || 0), 0)}`, lang === "es" ? "ubicación y texto; no equivale a respaldo científico" : "location and text; not scientific support"],
                [lang === "es" ? "Candidatos de evidencia" : "Evidence candidates", `${auditMetrics.metrics.evidence_validation?.total_candidates ?? 0}`, `${lang === "es" ? "ubicación" : "location"}: ${auditMetrics.metrics.evidence_validation?.location_verified ?? 0} · ${lang === "es" ? "texto" : "text"}: ${auditMetrics.metrics.evidence_validation?.text_verified ?? 0} · ${lang === "es" ? "relación" : "relation"}: ${auditMetrics.metrics.evidence_validation?.relevance_verified ?? 0}`],
                [lang === "es" ? "Reproducción computacional" : "Computational reproduction", `${auditMetrics.metrics.verification_level_metrics?.computational_reproduction?.performed ?? 0} / ${auditMetrics.metrics.verification_level_metrics?.computational_reproduction?.papers_with_level ?? 0}`, lang === "es" ? "artículos con ejecución de código reportada" : "papers reporting code execution"],
              ].map(([title, value, detail]) => (
                <div key={title} className="rounded-lg border p-3">
                  <div className="text-xs text-muted-foreground">{title}</div>
                  <div className="mt-1 text-xl font-semibold">{value}</div>
                  <div className="mt-1 text-[11px] leading-snug text-muted-foreground">{detail}</div>
                </div>
              ))}
            </div>
            {auditMetrics.metrics.citation_validation && (
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
                {Object.entries(auditMetrics.metrics.citation_validation).map(([key, metric]) => (
                  <div key={key} className="rounded-md border p-2 text-xs">
                    <div className="text-muted-foreground">{key.replaceAll("_", " ")}</div>
                    <div className="font-semibold">{metric.numerator} / {metric.denominator}</div>
                  </div>
                ))}
              </div>
            )}
            {auditMetrics.metrics.quantitative_validation && (
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {Object.entries(auditMetrics.metrics.quantitative_validation).map(([key, metric]) => (
                  <div key={key} className="rounded-md border p-2 text-xs">
                    <div className="text-muted-foreground">{key.replaceAll("_", " ")}</div>
                    <div className="font-semibold">{metric.numerator} / {metric.denominator}</div>
                  </div>
                ))}
              </div>
            )}
            {auditMetrics.metrics.consistency_validation && (
              <div className="space-y-2">
                <div className="text-xs font-medium text-muted-foreground">
                  {lang === "es"
                    ? "Consistencia lógica, calibración y puerta previa a publicación"
                    : "Logical consistency, confidence calibration & pre-publication gate"}
                </div>
                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                  {[
                    [
                      lang === "es" ? "Contradicciones detectadas" : "Contradictions detected",
                      `${auditMetrics.metrics.consistency_validation.contradictions_detected}`,
                      lang === "es"
                        ? `resueltas: ${auditMetrics.metrics.consistency_validation.contradictions_resolved} · pendientes: ${auditMetrics.metrics.consistency_validation.contradictions_pending}`
                        : `resolved: ${auditMetrics.metrics.consistency_validation.contradictions_resolved} · pending: ${auditMetrics.metrics.consistency_validation.contradictions_pending}`,
                    ],
                    [
                      lang === "es" ? "Consistencia del resumen" : "Summary consistency",
                      `${auditMetrics.metrics.consistency_validation.summary_consistent.numerator} / ${auditMetrics.metrics.consistency_validation.summary_consistent.denominator}`,
                      lang === "es" ? "dossiers sin contradicción resumen-afirmaciones" : "dossiers without summary-claim contradictions",
                    ],
                    [
                      lang === "es" ? "Consistencia recomendación / confianza" : "Recommendation / confidence",
                      `${auditMetrics.metrics.consistency_validation.recommendation_consistent.numerator}/${auditMetrics.metrics.consistency_validation.recommendation_consistent.denominator} · ${auditMetrics.metrics.consistency_validation.confidence_calibrated.numerator}/${auditMetrics.metrics.consistency_validation.confidence_calibrated.denominator}`,
                      lang === "es" ? "justificación alineada · confianza calibrada" : "rationale aligned · confidence calibrated",
                    ],
                    [
                      lang === "es" ? "Puerta previa a publicación" : "Pre-publication gate",
                      `${auditMetrics.metrics.consistency_validation.pre_publication_passed.numerator} / ${auditMetrics.metrics.consistency_validation.pre_publication_passed.denominator}`,
                      lang === "es"
                        ? `errores bloqueantes: ${auditMetrics.metrics.consistency_validation.pre_publication_blocking_errors}`
                        : `blocking errors: ${auditMetrics.metrics.consistency_validation.pre_publication_blocking_errors}`,
                    ],
                  ].map(([title, value, detail]) => (
                    <div key={title} className="rounded-md border p-2 text-xs">
                      <div className="text-muted-foreground">{title}</div>
                      <div className="font-semibold">{value}</div>
                      <div className="text-[11px] text-muted-foreground">{detail}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
            {(auditMetrics.metrics.provenance_metrics || auditMetrics.metrics.control_applicability_metrics || auditMetrics.metrics.evidence_match_metrics) && (
              <div className="space-y-2">
                <div className="text-xs font-medium text-muted-foreground">
                  {lang === "es" ? "Procedencia estructurada y aplicabilidad de controles" : "Structured provenance & control applicability"}
                </div>
                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                  {auditMetrics.metrics.provenance_metrics && (
                    <div className="rounded-md border p-2 text-xs">
                      <div className="text-muted-foreground">{lang === "es" ? "Ejecuciones deterministas" : "Deterministic executions"}</div>
                      <div className="font-semibold">{auditMetrics.metrics.provenance_metrics.executions_total}</div>
                      <div className="text-[11px] text-muted-foreground">
                        {lang === "es" ? "vinculadas" : "linked"}: {auditMetrics.metrics.provenance_metrics.executions_linked} · {lang === "es" ? "chequeos" : "checks"}: {auditMetrics.metrics.provenance_metrics.checks_with_execution}/{auditMetrics.metrics.provenance_metrics.quantitative_checks}
                      </div>
                    </div>
                  )}
                  {auditMetrics.metrics.control_applicability_metrics && (
                    <div className="rounded-md border p-2 text-xs">
                      <div className="text-muted-foreground">{lang === "es" ? "Controles Nivel 2" : "Level 2 controls"}</div>
                      <div className="font-semibold">
                        {auditMetrics.metrics.control_applicability_metrics.passed ?? 0} / {auditMetrics.metrics.control_applicability_metrics.applicable ?? 0}
                      </div>
                      <div className="text-[11px] text-muted-foreground">
                        {lang === "es" ? "fallidos" : "failed"}: {auditMetrics.metrics.control_applicability_metrics.failed ?? 0} · {lang === "es" ? "no aplicables" : "not applicable"}: {auditMetrics.metrics.control_applicability_metrics.not_applicable ?? 0}
                      </div>
                    </div>
                  )}
                  {auditMetrics.metrics.evidence_match_metrics && (
                    <div className="rounded-md border p-2 text-xs">
                      <div className="text-muted-foreground">{lang === "es" ? "Evidencias por coincidencia" : "Evidence by match type"}</div>
                      <div className="font-semibold">literal: {auditMetrics.metrics.evidence_match_metrics.literal} · bm25: {auditMetrics.metrics.evidence_match_metrics.bm25}</div>
                      <div className="text-[11px] text-muted-foreground">
                        {lang === "es" ? "semántica" : "semantic"}: {auditMetrics.metrics.evidence_match_metrics.semantic} · {lang === "es" ? "rechazadas" : "rejected"}: {auditMetrics.metrics.evidence_match_metrics.rejected}
                      </div>
                    </div>
                  )}
                  {auditMetrics.metrics.verification_level_metrics && (
                    <div className="rounded-md border p-2 text-xs">
                      <div className="text-muted-foreground">{lang === "es" ? "Niveles completados" : "Completed levels"}</div>
                      <div className="font-semibold">
                        L2 {auditMetrics.metrics.verification_level_metrics.quantitative_consistency?.performed ?? 0} · L3 {auditMetrics.metrics.verification_level_metrics.independent_recalculation?.performed ?? 0} · L4 {auditMetrics.metrics.verification_level_metrics.computational_reproduction?.performed ?? 0}
                      </div>
                      <div className="text-[11px] text-muted-foreground">{lang === "es" ? "artículos con nivel completado" : "papers with level completed"}</div>
                    </div>
                  )}
                  {auditMetrics.metrics.quantitative_outcomes && (
                    <div className="rounded-md border p-2 text-xs">
                      <div className="text-muted-foreground">{lang === "es" ? "Resultados cuantitativos" : "Quantitative outcomes"}</div>
                      <div className="font-semibold">
                        {auditMetrics.metrics.quantitative_outcomes.confirmed_discrepancy ?? 0} {lang === "es" ? "discrepancias confirmadas" : "confirmed discrepancies"}
                      </div>
                      <div className="text-[11px] text-muted-foreground">
                        {lang === "es" ? "no comparables" : "not comparable"}: {auditMetrics.metrics.quantitative_outcomes.not_comparable ?? 0} · {lang === "es" ? "insuficientes" : "insufficient"}: {auditMetrics.metrics.quantitative_outcomes.insufficient_information ?? 0} · {lang === "es" ? "no realizadas" : "not performed"}: {auditMetrics.metrics.quantitative_outcomes.not_performed ?? 0} · {lang === "es" ? "errores" : "errors"}: {auditMetrics.metrics.quantitative_outcomes.execution_error ?? 0}
                      </div>
                    </div>
                  )}
                  {(() => {
                    const refs = Object.values(auditMetrics.metrics.per_paper || {}).reduce(
                      (acc, paper) => {
                        const metrics = paper.reference_metrics || {};
                        acc.total += metrics.total ?? 0;
                        acc.located += metrics.located ?? 0;
                        acc.literal += metrics.literal ?? 0;
                        acc.grounded += metrics.grounded ?? 0;
                        acc.direct += metrics.direct_support ?? 0;
                        return acc;
                      },
                      { total: 0, located: 0, literal: 0, grounded: 0, direct: 0 },
                    );
                    return (
                      <div className="rounded-md border p-2 text-xs">
                        <div className="text-muted-foreground">{lang === "es" ? "Referencias" : "References"}</div>
                        <div className="font-semibold">{refs.grounded} / {refs.total} {lang === "es" ? "con grounding" : "grounded"}</div>
                        <div className="text-[11px] text-muted-foreground">{lang === "es" ? "localizadas" : "located"}: {refs.located} · {lang === "es" ? "literales" : "literal"}: {refs.literal} · {lang === "es" ? "respaldo directo" : "direct support"}: {refs.direct}</div>
                      </div>
                    );
                  })()}
                </div>
              </div>
            )}
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead><tr className="border-b text-left text-muted-foreground"><th className="py-2 pr-3">{lang === "es" ? "Artículo" : "Paper"}</th><th className="py-2 pr-3">{lang === "es" ? "Afirmaciones (total / no evaluables)" : "Claims (total / not assessable)"}</th><th className="py-2 pr-3">{lang === "es" ? "Citas verificadas literalmente / total" : "Literally verified citations / total"}</th></tr></thead>
                <tbody>{Object.entries(auditMetrics.metrics.per_paper || {}).map(([paperId, paper]) => (
                  <tr key={paperId} className="border-b last:border-0"><td className="py-2 pr-3 font-mono">{paperId}</td><td className="py-2 pr-3">{paper.claim_metrics?.total ?? 0} / {paper.claim_metrics?.cannot_be_assessed ?? 0}</td><td className="py-2 pr-3">{paper.verified_citations ?? 0} / {paper.total_citations ?? 0}</td></tr>
                ))}</tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{lang === "es" ? "Benchmark reproducible" : "Reproducible benchmark"}</CardTitle>
          <CardDescription>
            {benchmarks?.measurement_note
              || (lang === "es"
                ? "Repeticiones controladas sobre los mismos documentos y configuración. Tiempo y tokens medidos; costo estimado."
                : "Controlled repetitions over the same documents and configuration. Time and tokens measured; cost estimated.")}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {!benchmarks?.available ? (
            <p className="text-xs text-muted-foreground">
              {lang === "es"
                ? "Sin benchmarks registrados. Ejecuta `make benchmark COLLECTION=./collection REPEATS=3`."
                : "No benchmarks recorded. Run `make benchmark COLLECTION=./collection REPEATS=3`."}
            </p>
          ) : (
            <>
              {benchmarks.benchmarks.slice(0, 1).map((record) => (
                <div key={record.benchmark_id} className="space-y-2">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <Badge variant="outline">{record.engine_version}</Badge>
                    <Badge variant="outline">{record.model}</Badge>
                    <Badge variant="outline">{record.run_config?.repeats ?? record.repetitions.length} {lang === "es" ? "repeticiones" : "repetitions"}</Badge>
                    {record.run_config?.dry_run && <Badge variant="outline">dry-run</Badge>}
                    <span className="font-mono text-muted-foreground">{record.git_commit?.slice(0, 10) || "no commit"}</span>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b text-left text-muted-foreground">
                          <th className="py-2 pr-3">{lang === "es" ? "Métrica" : "Metric"}</th>
                          <th className="py-2 pr-3">{lang === "es" ? "Media" : "Mean"}</th>
                          <th className="py-2 pr-3">{lang === "es" ? "Desv." : "Stdev"}</th>
                          <th className="py-2 pr-3">Min</th>
                          <th className="py-2 pr-3">Max</th>
                        </tr>
                      </thead>
                      <tbody>
                        {([
                          { label: lang === "es" ? "Costo USD (estimado)" : "Cost USD (estimated)", stats: record.variability.cost_usd },
                          { label: lang === "es" ? "Tiempo s (medido)" : "Time s (measured)", stats: record.variability.elapsed_seconds },
                          { label: lang === "es" ? "Afirmaciones verificadas" : "Verified claims", stats: record.variability.verified_claims },
                          { label: lang === "es" ? "No evaluables" : "Not assessable", stats: record.variability.cannot_be_assessed },
                          { label: "Grounding", stats: record.variability.grounding_rate },
                          { label: lang === "es" ? "Preguntas" : "Questions", stats: record.variability.questions_count },
                        ] as Array<{ label: string; stats?: BenchmarkVariabilityEntry }>).map((row) => (
                          <tr key={row.label} className="border-b last:border-0">
                            <td className="py-1.5 pr-3">{row.label}</td>
                            <td className="py-1.5 pr-3 font-mono">{row.stats?.mean ?? "—"}</td>
                            <td className="py-1.5 pr-3 font-mono">{row.stats?.stdev ?? "—"}</td>
                            <td className="py-1.5 pr-3 font-mono">{row.stats?.min ?? "—"}</td>
                            <td className="py-1.5 pr-3 font-mono">{row.stats?.max ?? "—"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
                    <span>{lang === "es" ? "Consistencia de veredictos" : "Verdict consistency"}: <strong className="text-foreground">{record.variability.verdict_consistency ?? "—"}</strong></span>
                    <span>{lang === "es" ? "Estabilidad de subafirmaciones" : "Sub-claim stability"}: <strong className="text-foreground">{record.variability.subclaim_stability ?? "—"}</strong></span>
                    <span>{lang === "es" ? "Estabilidad de evidencias" : "Evidence stability"}: <strong className="text-foreground">{record.variability.evidence_stability ?? "—"}</strong></span>
                  </div>
                  {record.errors && record.errors.length > 0 && (
                    <div className="text-[11px] text-rose-600">{record.errors.map((error) => error.error).join("; ")}</div>
                  )}
                </div>
              ))}
              {benchmarks.comparison && (
                <div className="rounded-lg border p-3 text-xs">
                  <div className="mb-1 flex flex-wrap items-center gap-2">
                    <span className="font-semibold">{lang === "es" ? "Comparación de versiones" : "Version comparison"}</span>
                    <Badge
                      variant="outline"
                      className={benchmarks.comparison.comparable ? "border-emerald-500/40 text-emerald-700" : "border-amber-500/40 text-amber-700"}
                    >
                      {benchmarks.comparison.comparable ? (lang === "es" ? "comparable" : "comparable") : (lang === "es" ? "no comparable" : "not comparable")}
                    </Badge>
                    <span className="text-muted-foreground">{benchmarks.comparison.engine_a} → {benchmarks.comparison.engine_b}</span>
                    {benchmarks.comparison.code_changed && <Badge variant="outline">{lang === "es" ? "código distinto" : "code changed"}</Badge>}
                  </div>
                  <p className="text-muted-foreground">{benchmarks.comparison.interpretation}</p>
                  <div className="mt-2 overflow-x-auto">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b text-left text-muted-foreground">
                          <th className="py-1 pr-3">{lang === "es" ? "Métrica" : "Metric"}</th>
                          <th className="py-1 pr-3">A</th>
                          <th className="py-1 pr-3">B</th>
                          <th className="py-1 pr-3">Δ</th>
                          <th className="py-1 pr-3">{lang === "es" ? "Variabilidad" : "Variability"}</th>
                          <th className="py-1 pr-3">{lang === "es" ? "¿Supera el ruido?" : "Exceeds noise?"}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(benchmarks.comparison.deltas).map(([key, delta]) => (
                          <tr key={key} className="border-b last:border-0">
                            <td className="py-1 pr-3">{key}</td>
                            <td className="py-1 pr-3 font-mono">{delta.a_mean}</td>
                            <td className="py-1 pr-3 font-mono">{delta.b_mean}</td>
                            <td className={`py-1 pr-3 font-mono ${delta.direction === "better" ? "text-emerald-600" : delta.direction === "worse" ? "text-rose-600" : ""}`}>{delta.delta}</td>
                            <td className="py-1 pr-3 font-mono">{delta.observed_variability}</td>
                            <td className="py-1 pr-3">{delta.exceeds_variability ? (lang === "es" ? "sí" : "yes") : (lang === "es" ? "no (ruido)" : "no (noise)")}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </>
          )}
        </CardContent>
      </Card>

      {loading && !activeRun ? (
        <Card className="p-8 text-center text-sm text-muted-foreground">Cargando historial de evaluaciones...</Card>
      ) : !activeRun ? (
        <Card className="p-8 text-center">
          <p className="text-sm font-medium">Aún no hay evaluaciones ejecutadas.</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Haz clic en "Ejecutar evaluación" para correr la batería real sobre fixtures controlados y telemetría.
          </p>
        </Card>
      ) : (
        <>
          {/* Summary KPIs */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Card className="p-4">
              <div className="text-xs text-muted-foreground">Puntuación total</div>
              <div className="mt-1 text-2xl font-bold text-primary">{activeRun.total_score} <span className="text-xs font-normal text-muted-foreground">/ 100</span></div>
            </Card>
            <Card className="p-4">
              <div className="text-xs text-muted-foreground">% Aprobadas</div>
              <div className="mt-1 text-2xl font-bold">{activeRun.pass_rate_pct}%</div>
            </Card>
            <Card className="p-4">
              <div className="text-xs text-muted-foreground">Ejecutadas</div>
              <div className="mt-1 text-2xl font-bold">{activeRun.executed_count} / {activeRun.total_tests}</div>
            </Card>
            <Card className="p-4">
              <div className="text-xs text-muted-foreground">Fallidas</div>
              <div className="mt-1 text-2xl font-bold text-rose-600">{activeRun.failed_count}</div>
            </Card>
            <Card className="p-4">
              <div className="text-xs text-muted-foreground">No ejec. / Bloq.</div>
              <div className="mt-1 text-2xl font-bold text-amber-600">{activeRun.not_run_count}</div>
            </Card>
            <Card className="p-4">
              <div className="text-xs text-muted-foreground">Cobertura</div>
              <div className="mt-1 text-2xl font-bold">{activeRun.coverage_pct}%</div>
            </Card>
          </div>

          {/* Radar + Bar chart */}
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Gráfico Radar por Criterio</CardTitle>
                <CardDescription>Porcentaje alcanzado respecto al peso oficial de cada criterio.</CardDescription>
              </CardHeader>
              <CardContent>
                <RadarChart criteria={activeRun.criteria} lang={lang} />
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-base">Puntuación Obtenida vs Máxima</CardTitle>
                <CardDescription>Haz clic en un criterio para ver sus subpruebas y recomendaciones.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2.5">
                {activeRun.criteria.map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => setActiveCriterionId(c.id)}
                    className={`w-full rounded-lg border p-2.5 text-left transition-colors ${
                      activeCriterion?.id === c.id ? "border-primary bg-accent/50" : "hover:bg-muted/50"
                    }`}
                  >
                    <div className="flex items-center justify-between text-xs font-medium">
                      <span>{lang === "es" ? c.name_es : c.name_en}</span>
                      <span className="font-mono">{c.score} / {c.weight} ({c.pct}%)</span>
                    </div>
                    <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-muted">
                      <div className="h-full bg-primary transition-all" style={{ width: `${Math.min(100, c.pct)}%` }} />
                    </div>
                  </button>
                ))}
              </CardContent>
            </Card>
          </div>

          {/* Criterion Detail + History */}
          <div className="grid gap-4 lg:grid-cols-3">
            {activeCriterion && (
              <Card className="lg:col-span-2">
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <CardTitle className="text-base">
                      {lang === "es" ? activeCriterion.name_es : activeCriterion.name_en} ({activeCriterion.score} / {activeCriterion.weight} pts)
                    </CardTitle>
                    {statusBadge(activeCriterion.status)}
                  </div>
                  <CardDescription>{lang === "es" ? activeCriterion.description_es : activeCriterion.description_en}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {criterionTests.map((t) => (
                    <div key={t.test_id} className="rounded-lg border p-3 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold">{t.name}</span>
                        <div className="flex items-center gap-1.5">
                          {t.subjective_rubric && <Badge variant="outline">Rúbrica explícita</Badge>}
                          {statusBadge(t.status)}
                          <span className="font-mono">{t.score}/{t.max_score}</span>
                        </div>
                      </div>
                      <p className="mt-1 text-muted-foreground">{t.description}</p>
                      <div className="mt-1.5 grid gap-1 sm:grid-cols-2">
                        <div><strong>Esperado:</strong> {t.expected}</div>
                        <div><strong>Obtenido:</strong> {t.obtained}</div>
                      </div>
                      <div className="mt-1 text-[11px] text-muted-foreground"><strong>Evidencia:</strong> {t.evidence}</div>
                    </div>
                  ))}
                  {(activeCriterion.not_run_count > 0 || activeCriterion.failed_count > 0) && (
                    <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs">
                      <strong>Recomendación:</strong>{" "}
                      {activeCriterion.not_run_count > 0
                        ? "Ejecuta una auditoría real (con API key activa, sin --dry-run) para medir telemetría de tokens, costos y tiempos reales en outputs/run_stats.json."
                        : "Revisa las subpruebas fallidas arriba y corrige el módulo correspondiente antes de re-evaluar."}
                    </div>
                  )}
                </CardContent>
              </Card>
            )}

            <Card>
              <CardHeader>
                <CardTitle className="text-base">Historial y Evolución</CardTitle>
                <CardDescription>Persiste en outputs/.db/eval_history.json</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <TrendChart runs={runs} />
                <div className="max-h-64 space-y-1.5 overflow-y-auto">
                  {runs.map((r) => (
                    <button
                      key={r.eval_id}
                      type="button"
                      onClick={() => setSelectedId(r.eval_id)}
                      className={`flex w-full items-center justify-between rounded-lg border px-2.5 py-2 text-left text-xs ${
                        r.eval_id === activeRun.eval_id ? "border-primary bg-accent/50" : "hover:bg-muted/50"
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="truncate font-semibold">{r.eval_id}</div>
                        <div className="text-[11px] text-muted-foreground">{r.completeness} · {r.created_at_iso}</div>
                      </div>
                      <span className="ml-2 font-mono font-bold">{r.total_score}</span>
                    </button>
                  ))}
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Benchmark Integrity */}
          {activeRun.benchmark_integrity && (
            <Card>
              <CardHeader>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle className="text-base">Benchmark Integrity</CardTitle>
                    <CardDescription>
                      Benchmark independiente (documentos no vistos en desarrollo) · v{activeRun.benchmark_integrity.version} · {activeRun.benchmark_integrity.date}
                    </CardDescription>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <Badge variant="outline">Independiente: {activeRun.benchmark_integrity.unseen_pct}% no vistos</Badge>
                    <Badge variant="secondary">Adversariales: {activeRun.benchmark_integrity.adversarial_passed}/{activeRun.benchmark_integrity.adversarial_total}</Badge>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Documentos</div>
                    <div className="mt-0.5 text-lg font-bold">{activeRun.benchmark_integrity.documents_evaluated}</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Afirmaciones ref.</div>
                    <div className="mt-0.5 text-lg font-bold">{activeRun.benchmark_integrity.reference_claims_count}</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Citas ground-truth</div>
                    <div className="mt-0.5 text-lg font-bold">{activeRun.benchmark_integrity.manually_verified_citations}</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Precision</div>
                    <div className="mt-0.5 text-lg font-bold text-primary">{(activeRun.benchmark_integrity.metrics.precision * 100).toFixed(1)}%</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Recall</div>
                    <div className="mt-0.5 text-lg font-bold text-primary">{(activeRun.benchmark_integrity.metrics.recall * 100).toFixed(1)}%</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">F1-score</div>
                    <div className="mt-0.5 text-lg font-bold text-primary">{(activeRun.benchmark_integrity.metrics.f1_score * 100).toFixed(1)}%</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Abstención</div>
                    <div className="mt-0.5 text-lg font-bold">{(activeRun.benchmark_integrity.metrics.abstention_accuracy * 100).toFixed(1)}%</div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 text-xs">
                  <span className="font-semibold text-muted-foreground">Disciplinas:</span>
                  {activeRun.benchmark_integrity.disciplines.map((d) => (
                    <Badge key={d} variant="outline">{d}</Badge>
                  ))}
                </div>

                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                  {activeRun.benchmark_integrity.adversarial_cases.map((ac) => (
                    <div key={ac.case} className="rounded-lg border p-2.5 text-xs">
                      <div className="flex items-center justify-between gap-1">
                        <span className="font-medium">{ac.case}</span>
                        <Badge className={ac.passed ? "bg-emerald-600 text-white" : "bg-rose-600 text-white"}>
                          {ac.passed ? "PASS" : "FAIL"}
                        </Badge>
                      </div>
                      <div className="mt-1 text-[11px] text-muted-foreground">{ac.verdict}</div>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>
          )}

          {/* Stability Testing (Phase 9) */}
          {stability && (
            <Card>
              <CardHeader>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle className="flex items-center gap-2 text-base">
                      <Activity className="size-4 text-primary" />
                      Stability Testing
                    </CardTitle>
                    <CardDescription>
                      Consistencia entre ejecuciones reales ({stability.metrics.runs_count} ejecuciones, {stability.metrics.papers_count} artículos)
                    </CardDescription>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 no-print">
                    <Badge variant="outline">
                      Pruebas cubiertas: {activeRun.executed_count}/{activeRun.total_tests}
                    </Badge>
                    <Badge variant="outline">
                      Aprobadas: {activeRun.passed_count} · Fallidas: {activeRun.failed_count}
                    </Badge>
                    <Button size="sm" variant="outline" onClick={runStabilityBench} disabled={benchRunning} className="gap-1.5 text-xs">
                      {benchRunning ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}
                      {benchRunning ? "Ejecutando 5x..." : "Benchmark 5x"}
                    </Button>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-6">
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Ejecuciones</div>
                    <div className="mt-0.5 text-lg font-bold">{stability.metrics.runs_count}</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Jaccard Afirmaciones</div>
                    <div className="mt-0.5 text-lg font-bold text-primary">{(stability.metrics.claim_set_jaccard * 100).toFixed(1)}%</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Acuerdo Veredictos</div>
                    <div className="mt-0.5 text-lg font-bold text-primary">{(stability.metrics.verdict_agreement * 100).toFixed(1)}%</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Acuerdo Citas</div>
                    <div className="mt-0.5 text-lg font-bold">{(stability.metrics.citation_agreement * 100).toFixed(1)}%</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Precisión Ubicación</div>
                    <div className="mt-0.5 text-lg font-bold">{(stability.metrics.evidence_location_accuracy * 100).toFixed(1)}%</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Var. Confianza</div>
                    <div className="mt-0.5 text-lg font-bold">{stability.metrics.confidence_variance.toFixed(3)}</div>
                  </div>
                </div>

                {(stability.metrics.cost_variation || stability.metrics.time_variation) && (
                  <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                    {stability.metrics.cost_variation && (
                      <Badge variant="secondary">
                        Costo: ${stability.metrics.cost_variation.min.toFixed(4)} – ${stability.metrics.cost_variation.max.toFixed(4)} (σ=${stability.metrics.cost_variation.stdev.toFixed(4)})
                      </Badge>
                    )}
                    {stability.metrics.time_variation && (
                      <Badge variant="secondary">
                        Tiempo: {stability.metrics.time_variation.min}s – {stability.metrics.time_variation.max}s (σ={stability.metrics.time_variation.stdev}s)
                      </Badge>
                    )}
                    <Badge variant="secondary">
                      Acuerdo recomendación: {(stability.metrics.recommendation_agreement * 100).toFixed(0)}%
                    </Badge>
                    {stability.metrics.recurring_errors && Object.keys(stability.metrics.recurring_errors).length > 0 && (
                      <Badge variant="destructive">
                        Errores recurrentes: {Object.entries(stability.metrics.recurring_errors).map(([k, v]) => `${k} (${v})`).join(", ")}
                      </Badge>
                    )}
                  </div>
                )}

                {stability.available_runs.length >= 2 && (
                  <div className="space-y-3 rounded-xl border p-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="text-xs font-semibold">Comparar dos ejecuciones por artículo</div>
                      <div className="flex flex-wrap items-center gap-2 no-print">
                        <Select value={runA} onValueChange={(v) => { setRunA(v); void loadStability(v, runB); }}>
                          <SelectTrigger className="h-8 w-52 text-xs"><SelectValue placeholder="Ejecución A" /></SelectTrigger>
                          <SelectContent>
                            {stability.available_runs.map((r) => (
                              <SelectItem key={r.run_id} value={r.run_id}>{r.run_id}</SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                        <span className="text-xs text-muted-foreground">vs</span>
                        <Select value={runB} onValueChange={(v) => { setRunB(v); void loadStability(runA, v); }}>
                          <SelectTrigger className="h-8 w-52 text-xs"><SelectValue placeholder="Ejecución B" /></SelectTrigger>
                          <SelectContent>
                            {stability.available_runs.map((r) => (
                              <SelectItem key={r.run_id} value={r.run_id}>{r.run_id}</SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                    </div>

                    {stability.comparison && (
                      <div className="space-y-2">
                        {stability.comparison.per_paper.map((p) => (
                          <div key={p.paper_id} className="rounded-lg border bg-muted/20 p-3 text-xs">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <strong className="font-mono">{p.paper_id}</strong>
                              <div className="flex flex-wrap gap-1.5">
                                <Badge variant="outline">Jaccard {((p.jaccard || 0) * 100).toFixed(0)}%</Badge>
                                <Badge variant="outline">Veredictos {((p.verdict_agreement || 0) * 100).toFixed(0)}%</Badge>
                                {p.confidence_changed && (
                                  <Badge variant="secondary">Confianza: {p.confidence_a} → {p.confidence_b}</Badge>
                                )}
                                {(p.new_claims?.length || 0) > 0 && (
                                  <Badge variant="secondary">+{p.new_claims?.length} nuevas</Badge>
                                )}
                                {(p.disappeared_claims?.length || 0) > 0 && (
                                  <Badge variant="secondary">-{p.disappeared_claims?.length} desaparecidas</Badge>
                                )}
                              </div>
                            </div>
                            {p.matched && p.matched.some((m) => m.wording_changed || m.verdict_changed || m.evidence_changed || m.page_changed) && (
                              <ul className="mt-2 space-y-1 text-[11px] text-muted-foreground">
                                {p.matched
                                  .filter((m) => m.wording_changed || m.verdict_changed || m.evidence_changed || m.page_changed)
                                  .slice(0, 4)
                                  .map((m) => (
                                    <li key={m.claim_id}>
                                      <span className="font-mono text-foreground">{m.claim_id}</span>: {m.explanation}
                                    </li>
                                  ))}
                              </ul>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </CardContent>
            </Card>
          )}

          {/* Performance & Cost Optimization (Phase 7) */}
          {perfData && (
            <Card>
              <CardHeader>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle className="flex items-center gap-2 text-base">
                      <Activity className="size-4 text-primary" />
                      Rendimiento, Paralelismo y Caché
                    </CardTitle>
                    <CardDescription>
                      Telemetría de extracción, espera de proveedor, caché inteligente ({perfData.cache_entries} archivos) y memoria pico ({perfData.peak_memory_mb} MB)
                    </CardDescription>
                  </div>
                  <Button size="sm" variant="outline" onClick={runPerfBench} disabled={perfRunning} className="gap-1.5 text-xs no-print">
                    {perfRunning ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}
                    {perfRunning ? "Midiendo Seq vs Par..." : "Benchmark Seq vs Par"}
                  </Button>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Base secuencial (antes)</div>
                    <div className="mt-0.5 text-lg font-bold">{perfData.baseline_seq_seconds}s</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Paralelo con caché (después)</div>
                    <div className="mt-0.5 text-lg font-bold text-primary">{perfData.optimized_cached_seconds}s</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Entradas en caché</div>
                    <div className="mt-0.5 text-lg font-bold">{perfData.cache_entries}</div>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="text-[11px] text-muted-foreground">Memoria pico</div>
                    <div className="mt-0.5 text-lg font-bold">{perfData.peak_memory_mb} MB</div>
                  </div>
                </div>
                {perfBench && (
                  <div className="flex flex-wrap gap-2 text-xs">
                    <Badge variant="secondary">Secuencial en vivo: {perfBench.sequential_seconds}s</Badge>
                    <Badge variant="secondary">Paralelo (5x) en vivo: {perfBench.parallel_seconds}s</Badge>
                    <Badge className="bg-emerald-600 text-white">Aceleración: {perfBench.speedup_pct}%</Badge>
                  </div>
                )}
              </CardContent>
            </Card>
          )}

          {/* Full Tests Table */}
          <Card>
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
              <div>
                <CardTitle className="text-base">Panel completo de pruebas ({filteredTests.length})</CardTitle>
                <CardDescription>Última ejecución: {activeRun.created_at_iso} ({activeRun.duration_seconds}s)</CardDescription>
              </div>
              <div className="flex flex-wrap gap-2 no-print">
                <Select value={critFilter} onValueChange={setCritFilter}>
                  <SelectTrigger className="h-8 w-44 text-xs"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ALL">Todos los criterios</SelectItem>
                    {activeRun.criteria.map((c) => (
                      <SelectItem key={c.id} value={c.id}>{lang === "es" ? c.name_es : c.name_en}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Select value={statusFilter} onValueChange={setStatusFilter}>
                  <SelectTrigger className="h-8 w-36 text-xs"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ALL">Todos los estados</SelectItem>
                    <SelectItem value="PASS">PASS</SelectItem>
                    <SelectItem value="PARTIAL">PARTIAL</SelectItem>
                    <SelectItem value="FAIL">FAIL</SelectItem>
                    <SelectItem value="NOT_RUN">NOT_RUN</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b bg-muted/40">
                  <tr>
                    <th className="px-3 py-2 font-semibold">Prueba</th>
                    <th className="px-3 py-2 font-semibold">Criterio</th>
                    <th className="px-3 py-2 font-semibold">Resultado</th>
                    <th className="px-3 py-2 font-semibold">Puntuación</th>
                    <th className="px-3 py-2 font-semibold">Duración</th>
                    <th className="px-3 py-2 font-semibold">Evidencia</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {filteredTests.map((t) => (
                    <tr key={t.test_id} className="hover:bg-muted/30">
                      <td className="px-3 py-2 font-medium">
                        <div className="flex items-center gap-1.5">
                          {t.status === "PASS" ? <CheckCircle2 className="size-3.5 text-emerald-600 shrink-0" /> :
                           t.status === "FAIL" ? <XCircle className="size-3.5 text-rose-600 shrink-0" /> :
                           t.status === "PARTIAL" ? <AlertTriangle className="size-3.5 text-amber-600 shrink-0" /> :
                           <Activity className="size-3.5 text-muted-foreground shrink-0" />}
                          <span>{t.name}</span>
                        </div>
                      </td>
                      <td className="px-3 py-2 text-muted-foreground">{t.criterion_id}</td>
                      <td className="px-3 py-2">{statusBadge(t.status)}</td>
                      <td className="px-3 py-2 font-mono">{t.score} / {t.max_score}</td>
                      <td className="px-3 py-2 font-mono">{t.duration_ms} ms</td>
                      <td className="max-w-xs truncate px-3 py-2 text-muted-foreground" title={`${t.obtained} | ${t.evidence}`}>
                        {t.obtained}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="mt-3 flex items-center gap-2 text-[11px] text-muted-foreground">
                <ShieldCheck className="size-3.5 text-primary" />
                <span>NOT_RUN y BLOCKED reciben 0 puntos. Las pruebas marcadas como Rúbrica explícita evalúan estructura y legibilidad documentada.</span>
              </div>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}

