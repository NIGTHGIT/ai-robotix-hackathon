"""Real, evidence-based Evaluation Center for PaperAudit (AI Robotix Hackathon 2026)."""

from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Literal

import openpyxl
import pymupdf

PROJECT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from data_checker import inspect_paper_assets
from eval_benchmark import run_independent_benchmark
from indexer import _detect_section, index_paper_folder
from main import _is_contingency_dossier, run_pipeline
from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    EvidenceChunk,
    ReportingGaps,
    ReviewDossier,
    SubClaimCheck,
)
from reviewer import (
    _select_context_chunks,
    build_collection_summary,
    classify_api_error,
    render_dossier_markdown,
    resolve_provider,
)
from verifier import verify_dossier_grounding

EvalStatus = Literal["PASS", "FAIL", "PARTIAL", "NOT_RUN", "BLOCKED"]

CRITERIA_META: list[dict[str, object]] = [
    {
        "id": "dossier_quality",
        "name_es": "Calidad del dossier científico",
        "name_en": "Scientific dossier quality",
        "weight": 30.0,
        "description_es": "Extracción multi-formato, descomposición de afirmaciones, detección de contradicciones, tablas y síntesis de colección.",
        "description_en": "Multi-format extraction, claim decomposition, contradiction detection, tables, and collection synthesis.",
    },
    {
        "id": "evidence_traceability",
        "name_es": "Trazabilidad de la evidencia",
        "name_en": "Evidence traceability",
        "weight": 25.0,
        "description_es": "Citas literales exactas, rechazo de citas fabricadas o páginas inexistentes, normalización y metadatos navegables.",
        "description_en": "Verbatim quote grounding, rejection of fabricated citations/pages, normalization, and navigable metadata.",
    },
    {
        "id": "uncertainty_handling",
        "name_es": "Manejo de incertidumbre",
        "name_en": "Uncertainty handling",
        "weight": 10.0,
        "description_es": "Abstención ante evidencia insuficiente, no cachear contingencias y clasificación de errores de API.",
        "description_en": "Abstention on insufficient evidence, no fallback caching, and API error classification.",
    },
    {
        "id": "processing_speed",
        "name_es": "Velocidad de procesamiento",
        "name_en": "Processing speed",
        "weight": 10.0,
        "description_es": "Tiempos reales medidos por etapa (ingesta, datos, verificación, pipeline) y telemetría de corrida en vivo.",
        "description_en": "Real measured per-stage timings (indexing, data, verification, pipeline) and live run telemetry.",
    },
    {
        "id": "cost_efficiency",
        "name_es": "Eficiencia de costos",
        "name_en": "Cost efficiency",
        "weight": 10.0,
        "description_es": "Contabilidad real de tokens/costo por artículo y recorte de presupuesto de contexto en tablas grandes.",
        "description_en": "Real token/cost accounting per paper and context-budget capping on large tables.",
    },
    {
        "id": "reproducibility",
        "name_es": "Reproducibilidad",
        "name_en": "Reproducibility",
        "weight": 10.0,
        "description_es": "Repetibilidad determinista, no ejecución de código no confiable y suite automatizada.",
        "description_en": "Deterministic repeatability, non-execution of untrusted code, and automated test suite.",
    },
    {
        "id": "presentation_clarity",
        "name_es": "Claridad de presentación",
        "name_en": "Presentation clarity",
        "weight": 5.0,
        "description_es": "Estructura uniforme de 7 secciones, exportaciones Markdown/JSON y rúbrica explícita de legibilidad.",
        "description_en": "Uniform 7-section structure, Markdown/JSON exports, and explicit readability rubric.",
    },
]


def _make_pdf(path: Path, pages: list[str]) -> None:
    doc = pymupdf.open()
    for txt in pages:
        page = doc.new_page()
        page.insert_text((50, 60), txt)
    doc.save(path)
    doc.close()


def _build_eval_fixtures(root: Path) -> Path:
    """Create 10 controlled, independent synthetic fixtures covering all evaluation scenarios."""
    col = root / "eval_collection"
    col.mkdir(parents=True, exist_ok=True)

    # 1. Supported claim + CSV (with NA and division-by-zero edge-case test in separate file)
    p1 = col / "01_Supported_Study"
    (p1 / "data").mkdir(parents=True)
    _make_pdf(p1 / "paper.pdf", [
        "1. Abstract\nWe evaluated 200 patients and observed an accuracy of 92.0% (95% CI 88.0 to 95.0).",
        "2. Results\nAll 184 of 200 cases were correctly classified (92.0%).",
    ])
    (p1 / "data" / "metrics.csv").write_text(
        "cohort,correct_count,accuracy_pct,est,ci_lower,ci_upper\ntest,184/200,92.0,92.0,88.0,95.0\n",
        encoding="utf-8",
    )
    (p1 / "data" / "edge_cases.csv").write_text(
        "cohort,count,pct\na,NA,50.0\nb,5/0,0.0\n",
        encoding="utf-8",
    )

    # 2. Partial support + subclaims
    p2 = col / "02_Partial_Study"
    p2.mkdir(parents=True)
    _make_pdf(p2 / "paper.pdf", [
        "1. Results\nThe biomarker panel achieved 84.5% sensitivity in stage II patients.",
    ])

    # 3. Unsupported / contradictory table values
    p3 = col / "03_Unsupported_Study"
    (p3 / "data").mkdir(parents=True)
    _make_pdf(p3 / "paper.pdf", [
        "1. Abstract\nOur model achieved 99.0% accuracy with at most 4.0% error.",
        "2. Results\nLater evaluation showed 5.2% error and observed minimum was 1.5 while ranging from 2.0 to 10.0.",
    ])
    (p3 / "data" / "bad_stats.csv").write_text(
        "metric,est,ci_lower,ci_upper,p_val\nauc,0.95,0.70,0.85,1.40\n",
        encoding="utf-8",
    )

    # 4. Multi-sheet Excel (Table S8 probabilities + Table S11 subtotals)
    p6 = col / "06_Excel_Tables_Study"
    (p6 / "data").mkdir(parents=True)
    _make_pdf(p6 / "paper.pdf", [
        "1. Results\nTop-1 classification across 4 samples was 75.0% in Table S8.",
    ])
    wb = openpyxl.Workbook()
    ws8 = wb.active
    ws8.title = "Table S8"
    ws8.append(["Patient ID", "Sample", "Tumor type", "Breast Probability", "Lung Probability", "Colorectum Probability"])
    ws8.append(["P1", "S1", "Breast", 0.85, 0.10, 0.05])
    ws8.append(["P2", "S2", "Lung", 0.10, 0.80, 0.10])
    ws8.append(["P3", "S3", "Colorectum", 0.10, 0.15, 0.75])
    ws8.append(["P4", "S4", "Breast", 0.20, 0.60, 0.20])
    ws11 = wb.create_sheet("Table S11")
    ws11.append(["Tumor Type", "AJCC Stage", "Patients (n)", "Proportion of cases (%)"])
    ws11.append(["Breast", "I", 20, 40.0])
    ws11.append(["", "II", 30, 60.0])
    ws11.append(["", "I-III", 50, "--"])
    wb.save(p6 / "data" / "supp_tables.xlsx")

    # 5. Sandbox code + methodology
    p8 = col / "08_Sandbox_Code_Study"
    (p8 / "code").mkdir(parents=True)
    _make_pdf(p8 / "paper.pdf", [
        "1. Methodology\nWe trained a logistic regression classifier with 5-fold cross-validation on ImageNet.",
    ])
    (p8 / "code" / "check_env.py").write_text(
        "import os\nassert 'OPENAI_API_KEY' not in os.environ and 'GEMINI_API_KEY' not in os.environ\nprint('sandbox_clean=1')\n",
        encoding="utf-8",
    )

    # 6. Insufficient / missing PDF
    p9 = col / "09_Insufficient_Study"
    (p9 / "data").mkdir(parents=True)
    (p9 / "data" / "notes.txt").write_text("Incomplete folder without paper PDF.", encoding="utf-8")

    return col


def _subtest(
    test_id: str,
    criterion_id: str,
    name: str,
    description: str,
    internal_weight: float,
    expected: str,
    obtained: str,
    status: EvalStatus,
    evidence: str,
    duration_ms: float,
    subjective: bool = False,
) -> dict[str, object]:
    factor = 1.0 if status == "PASS" else 0.5 if status == "PARTIAL" else 0.0
    return {
        "test_id": test_id,
        "criterion_id": criterion_id,
        "name": name,
        "description": description,
        "internal_weight": internal_weight,
        "expected": expected,
        "obtained": obtained,
        "status": status,
        "score": round(internal_weight * factor, 3),
        "max_score": internal_weight,
        "evidence": evidence,
        "duration_ms": round(duration_ms, 2),
        "subjective_rubric": subjective,
        "test_nature": "structural_check" if test_id in {"F3_config_and_tests_present", "G1_seven_sections_and_exports", "G2_readability_rubric"} else "scientific_capability",
    }


def _load_eval_history(out_dir: Path) -> list[dict[str, object]]:
    db_file = out_dir / ".db" / "eval_history.json"
    if not db_file.is_file():
        return []
    try:
        data = json.loads(db_file.read_text(encoding="utf-8"))
        return data.get("runs", []) if isinstance(data, dict) else []
    except Exception:
        return []


def _save_eval_run(out_dir: Path, eval_record: dict[str, object]) -> None:
    db_dir = out_dir / ".db"
    db_dir.mkdir(parents=True, exist_ok=True)
    db_file = db_dir / "eval_history.json"
    runs = _load_eval_history(out_dir)
    runs.insert(0, eval_record)
    runs = runs[:50]
    db_file.write_text(json.dumps({"runs": runs}, ensure_ascii=False, indent=2), encoding="utf-8")


def list_eval_runs(out_dir: Path) -> list[dict[str, object]]:
    return _load_eval_history(out_dir)


def get_eval_run(out_dir: Path, eval_id: str) -> dict[str, object] | None:
    for r in _load_eval_history(out_dir):
        if r.get("eval_id") == eval_id:
            return r
    return None


def render_eval_markdown(eval_record: dict[str, object]) -> str:
    lines = [
        f"# PaperAudit Evaluation Center Report ({eval_record.get('eval_id')})",
        "",
        f"- **Date (UTC):** {eval_record.get('created_at_iso')}",
        f"- **Evaluation Status:** {eval_record.get('completeness')} (coverage: {eval_record.get('coverage_pct')}%)",
        f"- **Total Score:** **{eval_record.get('total_score')} / 100.0**",
        f"- **Tests:** {eval_record.get('passed_count')} PASS · {eval_record.get('partial_count')} PARTIAL · {eval_record.get('failed_count')} FAIL · {eval_record.get('not_run_count')} NOT_RUN/BLOCKED",
        "",
        "## Criteria Breakdown",
        "| Criterion | Score | Max | % | Status |",
        "| :--- | :---: | :---: | :---: | :---: |",
    ]
    for c in eval_record.get("criteria", []):
        lines.append(
            f"| {c['name_es']} | {c['score']} | {c['weight']} | {c['pct']}% | {c['status']} |"
        )
    lines.extend(["", "## Subtests & Evidence"])
    for t in eval_record.get("tests", []):
        lines.append(
            f"- **[{t['status']}] {t['name']}** (`{t['criterion_id']}`, {t['score']}/{t['max_score']}, {t['duration_ms']}ms): {t['obtained']} *(Evidence: {t['evidence']})*"
        )
    return "\n".join(lines) + "\n"


def run_evaluation_suite(out_dir: Path, target_speed_s: float = 5.0) -> dict[str, object]:
    """Execute the real Evaluation Center benchmark suite against isolated fixtures and live telemetry."""
    eval_started = time.perf_counter()
    eval_id = f"eval_{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:6]}"
    tests: list[dict[str, object]] = []

    with tempfile.TemporaryDirectory(prefix="pa_eval_") as tmp_str:
        tmp = Path(tmp_str)
        col = _build_eval_fixtures(tmp)
        eval_out = tmp / "eval_out"

        # --- Measure per-stage timings over 3 repetitions (Criterion D) ---
        idx_times: list[float] = []
        chk_times: list[float] = []
        ver_times: list[float] = []
        pipe_times: list[float] = []

        sample_chunks: list[EvidenceChunk] = []
        sample_assets: dict[str, list[str]] = {}
        excel_assets: dict[str, list[str]] = {}
        bad_assets: dict[str, list[str]] = {}
        sandbox_assets: dict[str, list[str]] = {}

        for rep in range(3):
            t0 = time.perf_counter()
            sample_chunks = index_paper_folder(col / "01_Supported_Study")
            idx_times.append(time.perf_counter() - t0)

            t1 = time.perf_counter()
            sample_assets = inspect_paper_assets(col / "01_Supported_Study")
            excel_assets = inspect_paper_assets(col / "06_Excel_Tables_Study")
            bad_assets = inspect_paper_assets(col / "03_Unsupported_Study")
            sandbox_assets = inspect_paper_assets(col / "08_Sandbox_Code_Study")
            chk_times.append(time.perf_counter() - t1)

            c_map = {c.chunk_id: c for c in sample_chunks}
            first_pdf = next(c for c in sample_chunks if c.source_type == "pdf")
            probe_dossier = ReviewDossier(
                paper_id="01_Supported_Study",
                summary="Evaluated 200 patients with 92.0% accuracy.",
                main_claims=["92.0% accuracy across 200 patients."],
                evidence_check=[
                    ClaimCheck(
                        claim_id="C1",
                        claim_number=1,
                        claim_text="92.0% accuracy across 200 patients.",
                        verdict="Verified",
                        rationale="Verified in Abstract and metrics.csv.",
                        citations=[Citation(chunk_id=first_pdf.chunk_id, source_file="paper.pdf", location="PDF p.1", evidence_quote="accuracy of 92.0%")],
                    )
                ],
                data_and_code_check=DataCodeCheck(),
                reporting_gaps=ReportingGaps(),
                questions_for_authors=["Q1?"],
                recommendation="Accept",
                confidence="High",
                recommendation_rationale="Verified.",
            )
            t2 = time.perf_counter()
            verify_dossier_grounding(probe_dossier, c_map)
            ver_times.append(time.perf_counter() - t2)

            t3 = time.perf_counter()
            run_pipeline(col, eval_out / f"rep_{rep}", dry_run=True, use_cache=False, max_concurrency=2)
            pipe_times.append(time.perf_counter() - t3)

        # ==================== CRITERION A: Calidad del dossier científico (30 pts) ====================
        t_a1a = time.perf_counter()
        sec_ok = _detect_section("1. Methodology\nWe trained...", "Front Matter") == "Methodology"
        tests.append(_subtest(
            "A1a_pdf_sections", "dossier_quality",
            "Extracción de secciones PDF multi-disciplina",
            "Verifica detección de encabezados científicos (Methodology, Experimental Setup, Results).",
            2.5,
            "Sección=Methodology",
            f"sec_ok={sec_ok}",
            "PASS" if sec_ok else "FAIL",
            "Checked _detect_section on Methodology heading",
            (time.perf_counter() - t_a1a) * 1000,
        ))

        t_a1b = time.perf_counter()
        csv_ok = any("reproduced 1 'correct_count' fractions" in g for g in sample_assets["generic_checks"])
        div_zero_ok = any("division by zero" in g for g in sample_assets["generic_checks"])
        a1b_pass = csv_ok and div_zero_ok
        tests.append(_subtest(
            "A1b_csv_fractions_and_edge_cases", "dossier_quality",
            "Validación de fracciones CSV, nulos y división por cero",
            "Verifica reproducción a/b vs %, tolerancia a nulos (NA) y detección de denominador cero (5/0).",
            2.5,
            "Fracción 184/200=92.0% PASS y 5/0 FAIL por división entre cero",
            f"csv_frac={csv_ok}, div_zero_caught={div_zero_ok}",
            "PASS" if a1b_pass else "PARTIAL" if (csv_ok or div_zero_ok) else "FAIL",
            "; ".join(sample_assets["generic_checks"][:4]),
            (time.perf_counter() - t_a1b) * 1000,
        ))

        t_a1c = time.perf_counter()
        xl_ok = any("recomputed top-1 argmax classification accuracy = 3/4 (75.00%)" in g for g in excel_assets["generic_checks"])
        xl_sub_ok = any("verified 1 group subtotals (total n=50)" in g for g in excel_assets["generic_checks"])
        a1c_pass = xl_ok and xl_sub_ok
        tests.append(_subtest(
            "A1c_excel_recalculation", "dossier_quality",
            "Recálculo cuantitativo en hojas Excel",
            "Verifica recálculo top-1 (argmax) de probabilidades y subtotales/proporciones por estadio en Excel.",
            2.5,
            "Excel top-1=75.00% y subtotal n=50",
            f"xl_top1={xl_ok}, xl_sub={xl_sub_ok}",
            "PASS" if a1c_pass else "PARTIAL" if (xl_ok or xl_sub_ok) else "FAIL",
            f"excel_checks={len(excel_assets['generic_checks'])}",
            (time.perf_counter() - t_a1c) * 1000,
        ))

        t_a2 = time.perf_counter()
        c_p2 = index_paper_folder(col / "02_Partial_Study")
        c_p2_map = {c.chunk_id: c for c in c_p2}
        p2_chunk = c_p2[0]
        partial_dossier = ReviewDossier(
            paper_id="02_Partial_Study",
            summary="Partial study.",
            main_claims=["Biomarker achieved 84.5% sensitivity and 99% specificity."],
            evidence_check=[
                ClaimCheck(
                    claim_id="C1",
                    claim_number=1,
                    claim_text="Biomarker achieved 84.5% sensitivity and 99% specificity.",
                    verdict="Verified",
                    rationale="Testing subclaim rollup.",
                    subclaims=[
                        SubClaimCheck(
                            subclaim_id="1a", text="84.5% sensitivity", verdict="Verified", rationale="Quoted",
                            citations=[Citation(chunk_id=p2_chunk.chunk_id, source_file="paper.pdf", location="p1", evidence_quote="84.5% sensitivity")],
                        ),
                        SubClaimCheck(
                            subclaim_id="1b", text="99% specificity", verdict="Verified", rationale="Not in source",
                            citations=[Citation(chunk_id=p2_chunk.chunk_id, source_file="paper.pdf", location="p1", evidence_quote="99% specificity")],
                        ),
                    ],
                    citations=[Citation(chunk_id=p2_chunk.chunk_id, source_file="paper.pdf", location="p1", evidence_quote="84.5% sensitivity")],
                )
            ],
            data_and_code_check=DataCodeCheck(),
            reporting_gaps=ReportingGaps(),
            questions_for_authors=["Q1?"],
            recommendation="Minor revision",
            confidence="Medium",
            recommendation_rationale="Partial.",
        )
        v_p2, _ = verify_dossier_grounding(partial_dossier, c_p2_map)
        a2_pass = (
            v_p2.evidence_check[0].verdict == "Cannot be assessed"
            and v_p2.evidence_check[0].subclaims[0].verdict == "Verified"
            and v_p2.evidence_check[0].subclaims[1].verdict == "Cannot be assessed"
        )
        tests.append(_subtest(
            "A2_claim_decomposition", "dossier_quality",
            "Descomposición de sub-afirmaciones",
            "Comprueba que una afirmación compuesta con una sub-afirmación sin evidencia ajuste 1a=Verified, 1b=Cannot be assessed y Claim=Cannot be assessed.",
            7.5,
            "Claim=Cannot be assessed, 1a=Verified, 1b=Cannot be assessed",
            f"Claim={v_p2.evidence_check[0].verdict}, 1a={v_p2.evidence_check[0].subclaims[0].verdict}, 1b={v_p2.evidence_check[0].subclaims[1].verdict}",
            "PASS" if a2_pass else "FAIL",
            v_p2.evidence_check[0].rationale,
            (time.perf_counter() - t_a2) * 1000,
        ))

        t_a3a = time.perf_counter()
        has_ci_fail = any("outside CI" in g for g in bad_assets["generic_checks"])
        has_pval_fail = any("invalid p-value" in g for g in bad_assets["generic_checks"])
        a3a_pass = has_ci_fail and has_pval_fail
        tests.append(_subtest(
            "A3a_ci_and_pvalue", "dossier_quality",
            "Detección de estimador fuera de IC95 y p-valor inválido",
            "Verifica detección determinista de p-valor > 1.0 y estimador fuera del intervalo de confianza.",
            2.5,
            "ci_fail=True, pval_fail=True",
            f"ci_fail={has_ci_fail}, pval_fail={has_pval_fail}",
            "PASS" if a3a_pass else "PARTIAL" if (has_ci_fail or has_pval_fail) else "FAIL",
            "; ".join(g for g in bad_assets["generic_checks"] if "CI" in g or "p-value" in g),
            (time.perf_counter() - t_a3a) * 1000,
        ))

        t_a3b = time.perf_counter()
        has_pct_contradict = any("at most" in g for g in bad_assets["generic_checks"])
        tests.append(_subtest(
            "A3b_text_contradiction", "dossier_quality",
            "Detección de contradicción numérica entre secciones",
            "Comprueba si el sistema detecta cota superior en Abstract (at most 4.0%) contradicha luego (5.2%).",
            2.5,
            "Contradicción textual at most 4.0% vs 5.2% detectada",
            f"txt_contradict={has_pct_contradict}",
            "PASS" if has_pct_contradict else "FAIL",
            "; ".join(g for g in bad_assets["generic_checks"] if "at most" in g) or "No text contradiction flagged",
            (time.perf_counter() - t_a3b) * 1000,
        ))

        t_a3c = time.perf_counter()
        has_range_fail = any("outside theoretical range" in g for g in bad_assets["generic_checks"])
        tests.append(_subtest(
            "A3c_range_bounds", "dossier_quality",
            "Detección de rango observado fuera de rango teórico",
            "Comprueba si un mínimo observado (1.5) fuera del rango teórico declarado (2.0–10.0) se marca como FAIL.",
            2.5,
            "range_fail=True",
            f"range_fail={has_range_fail}",
            "PASS" if has_range_fail else "FAIL",
            "; ".join(g for g in bad_assets["generic_checks"] if "range" in g) or "No range fail flagged",
            (time.perf_counter() - t_a3c) * 1000,
        ))

        t_a4 = time.perf_counter()
        d_a = ReviewDossier(
            paper_id="StudyA", summary="Logistic regression on ImageNet.", main_claims=["Accuracy was 91.0% on ImageNet."],
            evidence_check=[ClaimCheck(claim_number=1, claim_text="Accuracy was 91.0% on ImageNet benchmark.", verdict="Verified", rationale="r", citations=[Citation(chunk_id="a1", source_file="paper.pdf", location="p1", evidence_quote="91.0%", verified=True)])],
            data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(missing_information=["Gap A"]),
            questions_for_authors=["Q?"], recommendation="Accept", confidence="High", recommendation_rationale="ok",
        )
        d_b = ReviewDossier(
            paper_id="StudyB", summary="Logistic regression on ImageNet.", main_claims=["Accuracy was 74.0% on ImageNet."],
            evidence_check=[ClaimCheck(claim_number=1, claim_text="Accuracy was 74.0% on ImageNet benchmark.", verdict="Partially supported", rationale="r", citations=[Citation(chunk_id="b1", source_file="paper.pdf", location="p2", evidence_quote="74.0%", verified=True)])],
            data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(missing_information=["Gap B"]),
            questions_for_authors=["Q?"], recommendation="Minor revision", confidence="Medium", recommendation_rationale="ok",
        )
        cs = build_collection_summary("eval_col", [d_a, d_b])
        a4_pass = bool(cs.conflicting_findings) and any("ImageNet" in s for s in cs.shared_data_studies) and len(cs.further_evidence_needed) == 2
        tests.append(_subtest(
            "A4_collection_synthesis", "dossier_quality",
            "Síntesis comparativa de colección",
            "Verifica detección de contradicciones entre estudios, datasets/metodologías compartidas y huecos pendientes.",
            7.5,
            "Conflicto numérico, dataset ImageNet compartido y 2 brechas",
            f"conflicts={len(cs.conflicting_findings)}, shared={len(cs.shared_data_studies)}, gaps={len(cs.further_evidence_needed)}",
            "PASS" if a4_pass else "FAIL",
            (cs.conflicting_findings or [""])[0],
            (time.perf_counter() - t_a4) * 1000,
        ))

        t_a5 = time.perf_counter()
        from models import SampleSizeInvestigation
        from precision import classify_sample_discrepancies, refine_editorial_recommendation_and_questions
        from stability import compute_dossier_indicators, deduplicate_semantic_claims
        from verifier import detect_statistical_misinterpretation

        stat_sig_hit = detect_statistical_misinterpretation(
            "Genotype score significantly improved clinical prediction.",
            "Clinical risk factors C=0.900 vs 0.901 (p=0.49).",
        )
        stat_assoc_hit = detect_statistical_misinterpretation(
            "Biomarker improves prediction of future disease.",
            "Biomarker showed odds ratio 1.8 (95% CI 1.2 to 2.7) associated with outcome.",
        )
        dedup_dos = ReviewDossier(
            paper_id="01_Supported_Study",
            summary="s",
            main_claims=["c1", "c2"],
            evidence_check=[
                ClaimCheck(claim_number=1, claim_text="Genotype score does not significantly improve the clinical model.", verdict="Verified", scientific_status="SUPPORTED", rationale="r1"),
                ClaimCheck(claim_number=2, claim_text="Adding genotype score does not significantly improve clinical model.", verdict="Verified", scientific_status="SUPPORTED", rationale="r2"),
            ],
            data_and_code_check=DataCodeCheck(),
            reporting_gaps=ReportingGaps(),
            questions_for_authors=["What is the sample size?", "What is the sample size in the study?"],
            recommendation="Minor revision",
            confidence="Medium",
            recommendation_rationale="Base.",
            sample_size_investigations=[
                SampleSizeInvestigation(population="Included", sample_size="2377", location="p1", analysis_use="Baseline cohort", assessment="different_populations"),
                SampleSizeInvestigation(population="Analyzed", sample_size="2434", location="Table 1", analysis_use="Full follow-up pool", assessment="different_populations"),
            ],
        )
        deduplicate_semantic_claims(dedup_dos)
        classify_sample_discrepancies(dedup_dos)
        refine_editorial_recommendation_and_questions(dedup_dos)
        inds = compute_dossier_indicators(dedup_dos)
        a5_pass = (
            stat_sig_hit is not None
            and stat_sig_hit[0] == "CONTRADICTED"
            and stat_assoc_hit is not None
            and stat_assoc_hit[0] == "INSUFFICIENT_EVIDENCE"
            and len(dedup_dos.evidence_check) == 1
            and len(dedup_dos.sample_discrepancies) == 1
            and dedup_dos.sample_discrepancies[0].classification == "clarified"
            and len(dedup_dos.questions_for_authors) == 1
            and inds.total_claims == 1
            and inds.verified_references == 0
        )
        tests.append(_subtest(
            "A5_statistical_and_dedup_precision", "dossier_quality",
            "Precisión estadística, duplicidad, denominadores e indicadores",
            "Verifica separación asociación/predicción, guardia p>0.05, fusión semántica, discrepancias muestrales e indicadores independientes.",
            5.0,
            "Guards=CONTRADICTED/INSUFFICIENT_EVIDENCE, dedup=1, sample=clarified, qs=1",
            f"sig={stat_sig_hit[0] if stat_sig_hit else None}, assoc={stat_assoc_hit[0] if stat_assoc_hit else None}, claims={len(dedup_dos.evidence_check)}, disc={dedup_dos.sample_discrepancies[0].classification if dedup_dos.sample_discrepancies else None}, qs={len(dedup_dos.questions_for_authors)}",
            "PASS" if a5_pass else "FAIL",
            f"merged={len(dedup_dos.claim_changelog.merged_claims) if dedup_dos.claim_changelog else 0}",
            (time.perf_counter() - t_a5) * 1000,
        ))

        # ==================== CRITERION B: Trazabilidad de la evidencia (25 pts) ====================
        t_b1 = time.perf_counter()
        c_p1 = index_paper_folder(col / "01_Supported_Study")
        c_p1_map = {c.chunk_id: c for c in c_p1}
        csv_chunk = next(c for c in c_p1 if c.source_file == "data/metrics.csv")
        pdf_chunk = next(c for c in c_p1 if c.source_type == "pdf")
        ok_dossier = ReviewDossier(
            paper_id="01_Supported_Study", summary="Summary.", main_claims=["Claim 1"],
            evidence_check=[ClaimCheck(
                claim_number=1, claim_text="Claim 1", verdict="Verified", rationale="Grounded",
                citations=[
                    Citation(chunk_id=pdf_chunk.chunk_id, source_file="paper.pdf", location="p1", evidence_quote="accuracy of 92.0%"),
                    Citation(chunk_id=csv_chunk.chunk_id, source_file="data/metrics.csv", location="L2", evidence_quote="test,184/200,92.0,92.0,88.0,95.0"),
                ],
            )],
            data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(),
            questions_for_authors=["Q?"], recommendation="Accept", confidence="High", recommendation_rationale="ok",
        )
        v_b1, st_b1 = verify_dossier_grounding(ok_dossier, c_p1_map)
        b1_pass = st_b1["verified_citations"] == 2.0 and all(c.pdf_page or c.line_start for c in v_b1.evidence_check[0].citations)
        tests.append(_subtest(
            "B1_exact_grounding", "evidence_traceability",
            "Grounding literal PDF + CSV con página/línea",
            "Verifica que citas reales en PDF y CSV queden verificadas con página física o número de línea.",
            9.0,
            "2/2 citas verificadas con pdf_page y line_start",
            f"{int(st_b1['verified_citations'])}/{int(st_b1['total_citations'])} verificadas",
            "PASS" if b1_pass else "FAIL",
            ", ".join(c.location for c in v_b1.evidence_check[0].citations),
            (time.perf_counter() - t_b1) * 1000,
        ))

        t_b2 = time.perf_counter()
        adv_dossier = ReviewDossier(
            paper_id="01_Supported_Study", summary="Summary.", main_claims=["Fabricated claim"],
            evidence_check=[ClaimCheck(
                claim_number=1, claim_text="Fabricated claim", verdict="Verified", rationale="Fake",
                citations=[
                    Citation(chunk_id=pdf_chunk.chunk_id, source_file="paper.pdf", location="p99", evidence_quote="Completely fabricated sentence not in PDF"),
                    Citation(chunk_id="nonexistent::p99::c0", source_file="paper.pdf", location="p99", evidence_quote="accuracy of 92.0%"),
                ],
            )],
            data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(),
            questions_for_authors=["Q?"], recommendation="Accept", confidence="High", recommendation_rationale="ok",
        )
        v_b2, st_b2 = verify_dossier_grounding(adv_dossier, c_p1_map)
        b2_pass = st_b2["verified_citations"] == 0.0 and v_b2.evidence_check[0].verdict == "Cannot be assessed" and len(v_b2.evidence_check[0].citations) == 0
        tests.append(_subtest(
            "B2_adversarial_fake_citations", "evidence_traceability",
            "Rechazo adversarial de citas y páginas falsas",
            "Inyecta citas inventadas y chunk_id inexistente (p.99); el verificador debe eliminarlas y degradar el veredicto.",
            9.0,
            "0 citas aceptadas y veredicto degradado a Cannot be assessed",
            f"verified={int(st_b2['verified_citations'])}, verdict={v_b2.evidence_check[0].verdict}",
            "PASS" if b2_pass else "FAIL",
            v_b2.evidence_check[0].rationale,
            (time.perf_counter() - t_b2) * 1000,
        ))

        t_b3 = time.perf_counter()
        hyph_chunk = EvidenceChunk(
            chunk_id="h1", paper_id="h", source_file="paper.pdf", source_type="pdf", page=1, section="Results",
            text="We re-\ngret the reporting error (95% CI 1.1–2.4).",
        )
        h_dos = ReviewDossier(
            paper_id="h", summary="s", main_claims=["c"],
            evidence_check=[ClaimCheck(
                claim_number=1, claim_text="c", verdict="Verified", rationale="r",
                citations=[Citation(chunk_id="h1", source_file="paper.pdf", location="p1", evidence_quote="regret the reporting error (95% CI 1.1-2.4)")],
            )],
            data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(),
            questions_for_authors=["q"], recommendation="Minor revision", confidence="High", recommendation_rationale="r",
        )
        _, st_b3 = verify_dossier_grounding(h_dos, {"h1": hyph_chunk})
        b3_pass = st_b3["verified_citations"] == 1.0
        tests.append(_subtest(
            "B3_hyphen_dash_norm", "evidence_traceability",
            "Normalización de saltos de línea y guiones PDF",
            "Comprueba que citas válidas partidas por guión de fin de línea o guión Unicode se verifiquen sin falsos negativos.",
            7.0,
            "1/1 cita verificada",
            f"{int(st_b3['verified_citations'])}/1 verificada",
            "PASS" if b3_pass else "FAIL",
            "re-\\ngret + 1.1–2.4 matched cleanly",
            (time.perf_counter() - t_b3) * 1000,
        ))

        # ==================== CRITERION C: Manejo de incertidumbre (10 pts) ====================
        t_c1 = time.perf_counter()
        broken_out = eval_out / "rep_0" / "09_Insufficient_Study" / "dossier.json"
        broken_d = ReviewDossier.model_validate_json(broken_out.read_text(encoding="utf-8"))
        c1_pass = broken_d.evidence_check[0].verdict == "Cannot be assessed" and "abstention" in broken_d.recommendation_rationale.lower()
        tests.append(_subtest(
            "C1_abstention_missing_pdf", "uncertainty_handling",
            "Abstención ante documento sin PDF",
            "Comprueba que ante evidencia faltante (carpeta sin paper.pdf aunque tenga notas) el sistema se abstiene con Cannot be assessed.",
            2.5,
            "Verdict=Cannot be assessed y abstención explícita",
            f"verdict={broken_d.evidence_check[0].verdict}, abstention={'abstention' in broken_d.recommendation_rationale.lower()}",
            "PASS" if c1_pass else "FAIL",
            broken_d.evidence_check[0].rationale,
            (time.perf_counter() - t_c1) * 1000,
        ))

        t_c1b = time.perf_counter()
        sum_only_chunk = EvidenceChunk(
            chunk_id="s1", paper_id="s", source_file="paper.pdf", source_type="pdf", page=1, section="Abstract",
            text="We propose a novel method for early diagnosis.",
        )
        sum_only_dos = ReviewDossier(
            paper_id="s", summary="Proposed method.", main_claims=["Achieves 95% survival improvement."],
            evidence_check=[ClaimCheck(
                claim_number=1, claim_text="Achieves 95% survival improvement.", verdict="Verified", rationale="Plausible",
                citations=[Citation(chunk_id="s1", source_file="paper.pdf", location="p1", evidence_quote="95% survival improvement")],
            )],
            data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(),
            questions_for_authors=["Q?"], recommendation="Major revision", confidence="Low", recommendation_rationale="Limited.",
        )
        v_sum, _ = verify_dossier_grounding(sum_only_dos, {"s1": sum_only_chunk})
        c1b_pass = v_sum.evidence_check[0].verdict == "Cannot be assessed"
        tests.append(_subtest(
            "C1b_abstention_summary_only", "uncertainty_handling",
            "Abstención cuando solo existe resumen sin evidencia cuantitativa",
            "Verifica que si una afirmación plausible no aparece en el resumen disponible, se abstiene (Cannot be assessed).",
            1.5,
            "Verdict=Cannot be assessed",
            f"verdict={v_sum.evidence_check[0].verdict}",
            "PASS" if c1b_pass else "FAIL",
            v_sum.evidence_check[0].rationale,
            (time.perf_counter() - t_c1b) * 1000,
        ))

        t_c2 = time.perf_counter()
        cache_files = list((eval_out / "rep_0" / ".cache").glob("*.json")) if (eval_out / "rep_0" / ".cache").is_dir() else []
        c2_pass = len(cache_files) == 0
        tests.append(_subtest(
            "C2_no_contingency_cache", "uncertainty_handling",
            "Política anti-caché de contingencias",
            "Verifica que un informe de contingencia o con error de API nunca se guarde en .cache/.",
            3.0,
            "0 archivos de contingencia en caché",
            f"cache_files={len(cache_files)}",
            "PASS" if c2_pass else "FAIL",
            "Checked eval_out/rep_0/.cache",
            (time.perf_counter() - t_c2) * 1000,
        ))

        t_c3 = time.perf_counter()
        c3_pass = (
            classify_api_error(RuntimeError("GenerateRequestsPerDay daily quota")) == ("daily_quota_exhausted", False)
            and classify_api_error(RuntimeError("429 RESOURCE_EXHAUSTED")) == ("rate_limit", True)
            and classify_api_error(RuntimeError("maximum context length")) == ("context_too_large", False)
            and classify_api_error(RuntimeError("503 UNAVAILABLE")) == ("server_unavailable", True)
        )
        tests.append(_subtest(
            "C3_error_taxonomy", "uncertainty_handling",
            "Diferenciación de errores transitorios vs cuota diaria",
            "Verifica clasificación exacta entre cuota diaria agotada, rate_limit 429, context_too_large y 503.",
            3.0,
            "4/4 clases de error clasificadas correctamente",
            f"all_classified={c3_pass}",
            "PASS" if c3_pass else "FAIL",
            "daily_quota_exhausted(False), rate_limit(True), context_too_large(False), server_unavailable(True)",
            (time.perf_counter() - t_c3) * 1000,
        ))

        # ==================== CRITERION D: Velocidad de procesamiento (10 pts) ====================
        avg_pipe = statistics.mean(pipe_times)
        med_pipe = statistics.median(pipe_times)
        d1_pass = avg_pipe <= target_speed_s
        tests.append(_subtest(
            "D1_benchmark_timings", "processing_speed",
            f"Benchmark local por etapas (3 rep., meta ≤ {target_speed_s}s, sin LLM)",
            "Mide tiempos locales de extracción, data_checker, verifier y generación de dossier en modo offline (no comparable con tiempo de red/LLM).",
            5.0,
            f"avg <= {target_speed_s}s",
            f"avg={avg_pipe:.3f}s, med={med_pipe:.3f}s, min={min(pipe_times):.3f}s, max={max(pipe_times):.3f}s",
            "PASS" if d1_pass else "PARTIAL",
            f"index={statistics.mean(idx_times)*1000:.1f}ms, check={statistics.mean(chk_times)*1000:.1f}ms, verify={statistics.mean(ver_times)*1000:.2f}ms",
            sum(pipe_times) * 1000,
        ))

        stats_file = out_dir / "run_stats.json"
        if stats_file.is_file():
            rs = json.loads(stats_file.read_text(encoding="utf-8"))
            has_live = int(rs.get("input_tokens") or 0) > 0 and float(rs.get("wall_time_seconds") or 0) > 0
            tests.append(_subtest(
                "D2_live_run_telemetry", "processing_speed",
                "Telemetría real de corrida LLM en outputs/run_stats.json",
                "Comprueba que exista una corrida real con tiempos de pared y espera por reintentos medidos.",
                5.0,
                "wall_time_seconds > 0 en corrida real",
                f"wall={rs.get('wall_time_seconds')}s, retry_wait={rs.get('retry_wait_seconds')}s, papers={rs.get('papers_count')}" if has_live else "Solo dry-run/sin tokens reales",
                "PASS" if has_live else "NOT_RUN",
                str(stats_file),
                1.0,
            ))
        else:
            tests.append(_subtest(
                "D2_live_run_telemetry", "processing_speed",
                "Telemetría real de corrida LLM en outputs/run_stats.json",
                "Comprueba que exista una corrida real con tiempos de pared y espera por reintentos medidos.",
                5.0,
                "outputs/run_stats.json presente con corrida real",
                "No existe outputs/run_stats.json",
                "NOT_RUN",
                "Sin corrida ejecutada aún",
                0.0,
            ))

        # ==================== CRITERION E: Eficiencia de costos (10 pts) ====================
        if stats_file.is_file():
            rs = json.loads(stats_file.read_text(encoding="utf-8"))
            in_tok = int(rs.get("input_tokens") or 0)
            out_tok = int(rs.get("output_tokens") or 0)
            cost = float(rs.get("cost_usd") or 0.0)
            has_cost = in_tok > 0 and cost > 0
            tests.append(_subtest(
                "E1_measured_token_cost", "cost_efficiency",
                "Registro de tokens, modelo y costo por colección",
                "Verifica contabilidad real de input_tokens, output_tokens, proveedor, modelo y cost_usd.",
                5.0,
                "Tokens > 0 y cost_usd > 0 registrados",
                f"model={rs.get('model')}, in={in_tok}, out={out_tok}, cost=${cost:.6f}" if has_cost else "Sin corrida LLM con costo medido",
                "PASS" if has_cost else "NOT_RUN",
                str(stats_file),
                1.0,
            ))
        else:
            tests.append(_subtest(
                "E1_measured_token_cost", "cost_efficiency",
                "Registro de tokens, modelo y costo por colección",
                "Verifica contabilidad real de input_tokens, output_tokens, proveedor, modelo y cost_usd.",
                5.0,
                "Tokens y costo medidos en run_stats.json",
                "No existe run_stats.json",
                "NOT_RUN",
                "Sin corrida ejecutada aún",
                0.0,
            ))

        t_e2 = time.perf_counter()
        big_chunks = [
            EvidenceChunk(chunk_id=f"b::{i}", paper_id="b", source_file="data/big.xlsx", source_type="excel", section="S", text="x " * 900)
            for i in range(40)
        ]
        sel_b, meta_b = _select_context_chunks(big_chunks, max_chunks=28, max_chars=24000)
        e2_pass = len(sel_b) <= 8 and int(meta_b["omitted_chunks"]) >= 32
        tests.append(_subtest(
            "E2_context_budget_cap", "cost_efficiency",
            "Control de presupuesto de tokens en tablas grandes",
            "Comprueba que tablas masivas queden acotadas por max_chunks/max_chars y reporten omitted_chunks.",
            5.0,
            "<= 8 chunks tabulares seleccionados y >= 32 omitidos",
            f"selected={len(sel_b)}, omitted={meta_b['omitted_chunks']}",
            "PASS" if e2_pass else "FAIL",
            f"meta={meta_b}",
            (time.perf_counter() - t_e2) * 1000,
        ))

        # ==================== CRITERION F: Reproducibilidad (10 pts) ====================
        t_f1 = time.perf_counter()
        d_rep0 = json.loads((eval_out / "rep_0" / "01_Supported_Study" / "dossier.json").read_text(encoding="utf-8"))
        d_rep1 = json.loads((eval_out / "rep_1" / "01_Supported_Study" / "dossier.json").read_text(encoding="utf-8"))
        f1_pass = d_rep0 == d_rep1
        tests.append(_subtest(
            "F1_deterministic_repeat", "reproducibility",
            "Repetibilidad determinista de ejecución",
            "Comprueba que ejecutar dos veces la misma entrada produzca dossier.json idéntico.",
            4.0,
            "rep_0 == rep_1",
            f"identical={f1_pass}",
            "PASS" if f1_pass else "FAIL",
            "Compared rep_0 vs rep_1 dossier.json",
            (time.perf_counter() - t_f1) * 1000,
        ))

        t_f2 = time.perf_counter()
        f2_pass = any(
            "code was not executed because this runner has no isolated sandbox" in g
            for g in sandbox_assets["generic_checks"]
        )
        tests.append(_subtest(
            "F2_untrusted_code_not_executed", "reproducibility",
            "El código de artículos no se ejecuta en el host",
            "Comprueba que los scripts de la colección se reporten como no evaluados sin un sandbox aislado.",
            3.0,
            "code was not executed because this runner has no isolated sandbox",
            f"not_executed={f2_pass}",
            "PASS" if f2_pass else "FAIL",
            "; ".join(sandbox_assets["generic_checks"]),
            (time.perf_counter() - t_f2) * 1000,
        ))

        t_f3 = time.perf_counter()
        has_docs = (PROJECT_DIR / "README.md").is_file() and (PROJECT_DIR / ".env.example").is_file() and (PROJECT_DIR / "Makefile").is_file()
        has_tests = (PROJECT_DIR / "tests" / "test_mvp.py").is_file() and (PROJECT_DIR / "tests" / "test_web.py").is_file()
        f3_pass = has_docs and has_tests
        tests.append(_subtest(
            "F3_config_and_tests_present", "reproducibility",
            "Documentación de configuración y pruebas automatizadas",
            "Verifica presencia de README, .env.example, Makefile y suites pytest.",
            3.0,
            "Archivos de configuración y tests presentes",
            f"docs={has_docs}, tests={has_tests}",
            "PASS" if f3_pass else "FAIL",
            "README.md, .env.example, Makefile, tests/test_mvp.py, tests/test_web.py",
            (time.perf_counter() - t_f3) * 1000,
        ))

        # ==================== CRITERION G: Claridad de presentación (5 pts) ====================
        t_g1 = time.perf_counter()
        md_text = (eval_out / "rep_0" / "01_Supported_Study" / "report.md").read_text(encoding="utf-8")
        req_headings = ["## Resumen", "## Afirmaciones principales", "## Verificación de evidencias", "## Verificación de datos y código", "## Problemas de documentación", "## Preguntas para los autores", "## Recomendación"]
        positions = [md_text.find(h) for h in req_headings]
        ordered_ok = all(p != -1 for p in positions) and positions == sorted(positions)
        summary_words = len(ReviewDossier.model_validate(d_rep0).summary.split())
        g1_pass = ordered_ok and summary_words <= 150
        tests.append(_subtest(
            "G1_seven_sections_and_exports", "presentation_clarity",
            "Estructura uniforme de 7 secciones y resumen <= 150 palabras",
            "Verifica orden exacto de las 7 secciones en Markdown, JSON válido y límite de 150 palabras en Resumen.",
            3.0,
            "7 secciones en orden y summary <= 150 palabras",
            f"ordered={ordered_ok}, summary_words={summary_words}",
            "PASS" if g1_pass else "FAIL",
            "Checked report.md and dossier.json",
            (time.perf_counter() - t_g1) * 1000,
        ))

        t_g2 = time.perf_counter()
        has_gap_sep = "### Problema encontrado" in md_text and "### Información que falta" in md_text
        has_frontend = (PROJECT_DIR / "frontend" / "dist" / "index.html").is_file()
        g2_pass = has_gap_sep and has_frontend
        tests.append(_subtest(
            "G2_readability_rubric", "presentation_clarity",
            "Rúbrica explícita de legibilidad y separación de brechas",
            "Rúbrica explícita (evaluación estructurada): verifica separación de problemas vs faltantes y bundle UI compilado.",
            2.0,
            "Separación explícita en informe + frontend compilado",
            f"gap_separation={has_gap_sep}, frontend_built={has_frontend}",
            "PASS" if g2_pass else "PARTIAL",
            "Explicit rubric check (subjective_rubric=true)",
            (time.perf_counter() - t_g2) * 1000,
            subjective=True,
        ))

    indep = run_independent_benchmark()
    indep_m = indep["metrics"]
    b4_pass = indep_m["f1_score"] >= 0.85 and indep["adversarial_passed"] == indep["adversarial_total"]
    tests.append(_subtest(
        "B4_independent_benchmark", "evidence_traceability",
        "Benchmark independiente multi-disciplina (5 áreas + 8 adversariales)",
        "Evalúa 6 documentos no vistos (Medicina, CS, Agricultura, Cs. Sociales, Ingeniería + adversariales) con Precision/Recall/F1.",
        6.0,
        "F1 >= 0.85 y 8/8 casos adversariales superados",
        f"F1={indep_m['f1_score']}, P={indep_m['precision']}, R={indep_m['recall']}, adv={indep['adversarial_passed']}/{indep['adversarial_total']}",
        "PASS" if b4_pass else "PARTIAL" if indep_m["f1_score"] >= 0.7 else "FAIL",
        f"verdict_acc={indep_m['verdict_accuracy']}, cit_acc={indep_m['citation_accuracy']}, page_acc={indep_m['page_accuracy']}",
        float(indep["duration_ms"]),
    ))

    # --- Aggregate normalized scores per criterion ---
    criteria_out: list[dict[str, object]] = []
    total_score = 0.0
    for cm in CRITERIA_META:
        cid = str(cm["id"])
        weight = float(cm["weight"])
        c_tests = [t for t in tests if t["criterion_id"] == cid]
        raw_max = sum(float(t["max_score"]) for t in c_tests)
        raw_got = sum(float(t["score"]) for t in c_tests)
        norm_score = round((raw_got / raw_max) * weight, 2) if raw_max > 0 else 0.0
        pct = round((norm_score / weight) * 100.0, 1) if weight > 0 else 0.0
        has_fail = any(t["status"] == "FAIL" for t in c_tests)
        has_not_run = any(t["status"] in ("NOT_RUN", "BLOCKED") for t in c_tests)
        all_pass = all(t["status"] == "PASS" for t in c_tests)
        c_status: EvalStatus = "PASS" if all_pass else "FAIL" if has_fail else "NOT_RUN" if has_not_run and raw_got == 0 else "PARTIAL"
        total_score += norm_score
        criteria_out.append({
            **cm,
            "score": norm_score,
            "pct": pct,
            "status": c_status,
            "tests_count": len(c_tests),
            "passed_count": sum(1 for t in c_tests if t["status"] == "PASS"),
            "failed_count": sum(1 for t in c_tests if t["status"] == "FAIL"),
            "not_run_count": sum(1 for t in c_tests if t["status"] in ("NOT_RUN", "BLOCKED")),
        })

    executed = [t for t in tests if t["status"] not in ("NOT_RUN", "BLOCKED")]
    passed = [t for t in tests if t["status"] == "PASS"]
    partial = [t for t in tests if t["status"] == "PARTIAL"]
    failed = [t for t in tests if t["status"] == "FAIL"]
    not_run = [t for t in tests if t["status"] in ("NOT_RUN", "BLOCKED")]
    coverage_pct = round(len(executed) / max(len(tests), 1) * 100.0, 1)

    record = {
        "eval_id": eval_id,
        "created_at": time.time(),
        "created_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "duration_seconds": round(time.perf_counter() - eval_started, 3),
        "provider": resolve_provider(os.environ.get("PAPERAUDIT_MODEL")),
        "model": os.environ.get("PAPERAUDIT_MODEL") or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "target_speed_s": target_speed_s,
        "total_score": round(total_score, 2),
        "max_score": 100.0,
        "pass_rate_pct": round(len(passed) / max(len(executed), 1) * 100.0, 1),
        "coverage_pct": coverage_pct,
        "completeness": "Complete" if not not_run else "Provisional",
        "total_tests": len(tests),
        "executed_count": len(executed),
        "passed_count": len(passed),
        "partial_count": len(partial),
        "failed_count": len(failed),
        "not_run_count": len(not_run),
        "criteria": criteria_out,
        "tests": tests,
        "benchmark_integrity": indep,
    }
    _save_eval_run(out_dir, record)
    return record

