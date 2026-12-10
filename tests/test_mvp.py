"""Unit and integration tests for the AI Robotix Scientific Paper Reviewer MVP."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

MEIGS_SOURCE = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "AI_Robotix_Hackathon_Papers"
    / "01_Meigs_2008_Type_2_Diabetes"
)

from models import Citation, ClaimCheck, DataCodeCheck, EvidenceChunk, ReportingGaps, ReviewDossier
from verifier import verify_dossier_grounding


def test_verifier_drops_fabricated_citations_and_downgrades() -> None:
    chunk = EvidenceChunk(
        chunk_id="paper1::paper.pdf::p1::c0",
        paper_id="paper1",
        source_file="paper.pdf",
        source_type="pdf",
        page=1,
        section="Results",
        text="We observed a 42% improvement in survival across 120 patients (p < 0.01).",
    )
    chunks_by_id = {chunk.chunk_id: chunk}

    dossier = ReviewDossier(
        paper_id="paper1",
        summary="Test summary.",
        main_claims=["Claim A", "Claim B"],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Claim A",
                verdict="Verified",
                rationale="Matches results.",
                citations=[
                    Citation(
                        chunk_id="paper1::paper.pdf::p1::c0",
                        source_file="paper.pdf",
                        location="page 1, Results",
                        evidence_quote="42% improvement in survival across 120 patients",
                    )
                ],
            ),
            ClaimCheck(
                claim_number=2,
                claim_text="Claim B",
                verdict="Verified",
                rationale="Fabricated quote.",
                citations=[
                    Citation(
                        chunk_id="paper1::paper.pdf::p1::c0",
                        source_file="paper.pdf",
                        location="page 1, Results",
                        evidence_quote="99% cure rate in mice with zero side effects",
                    )
                ],
            ),
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="Test.",
    )

    verified, stats = verify_dossier_grounding(dossier, chunks_by_id)
    assert verified.evidence_check[0].verdict == "Verified"
    assert len(verified.evidence_check[0].citations) == 1
    assert verified.evidence_check[0].citations[0].verified is True

    # Claim B had a fabricated quote -> dropped and downgraded to Cannot be assessed
    assert verified.evidence_check[1].verdict == "Cannot be assessed"
    assert len(verified.evidence_check[1].citations) == 0
    assert stats["verified_citations"] == 1.0
    assert stats["total_citations"] == 2.0



def test_verifier_rejects_approximate_quote_even_when_most_words_match() -> None:
    from verifier import verify_quote_in_chunk

    chunk = EvidenceChunk(
        chunk_id="paper::paper.pdf::p1::c0",
        paper_id="paper",
        source_file="paper.pdf",
        source_type="pdf",
        page=1,
        text="The observed result was 41 cases among 605 participants.",
    )
    assert verify_quote_in_chunk("The observed result was 41 cases among 605 patients.", chunk) is False
    assert verify_quote_in_chunk("The observed result was 41 cases among 605 participant.", chunk) is False
    assert verify_quote_in_chunk("observed result was 41 cases among 605 participants", chunk) is True
    assert verify_quote_in_chunk("41 cases", chunk) is True


@pytest.mark.skipif(not MEIGS_SOURCE.exists(), reason="Competition data not present in clean checkout")
def test_meigs_golden_checks_and_citations(tmp_path: Path) -> None:
    from main import run_pipeline

    collection = tmp_path / "collection"
    paper = collection / MEIGS_SOURCE.name
    paper.mkdir(parents=True)
    for original in MEIGS_SOURCE.rglob("*"):
        if original.is_dir():
            (paper / original.relative_to(MEIGS_SOURCE)).mkdir(parents=True, exist_ok=True)
        elif original.is_file():
            target = paper / original.relative_to(MEIGS_SOURCE)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(original)
    meta = run_pipeline(collection, tmp_path / "outputs", dry_run=True)
    assert meta["papers_count"] == 1
    assert "01_Meigs_2008_Type_2_Diabetes" in meta["per_paper"]
    paper_out = tmp_path / "outputs" / "01_Meigs_2008_Type_2_Diabetes"
    assert (paper_out / "report.md").is_file()
    assert (paper_out / "report.json").is_file()
    import json
    dossier = json.loads((paper_out / "report.json").read_text())
    generation = dossier.get("generation_metadata", {})
    assert {"git_commit", "generated_at_utc", "command", "model", "engine_version", "input_hash"} <= set(generation)
    text = "\n".join(dossier["data_and_code_check"]["verified"] + dossier["data_and_code_check"]["failed"])
    assert "positive_LRs=[0.62, 1.04, 1.73]" in text
    assert "incident_diabetes_cases=255" in text
    # An undeclared table denominator is recorded once as a non-comparable
    # metric comparison, never as a confirmed discrepancy.
    assert any(
        "denominador" in json.dumps(m).lower()
        and m.get("comparability") != "equivalent"
        for m in dossier["metric_comparisons"]
    )
    assert "4.1%" in text
    # Corrections are permitted material inside the folder and are now indexed.
    assert "correction.pdf" in (paper_out / "chunks.jsonl").read_text(encoding="utf-8")
    assert all(cit["verified"] for check in dossier["evidence_check"] for cit in check["citations"])
    # The paper text never references a supplementary appendix: a README-only
    # mention must not produce an availability warning.
    assert not any("Supplementary appendix" in x for x in dossier["data_and_code_check"]["could_not_run"])
    assert any("controlled access" in x.lower() for x in dossier["data_and_code_check"]["could_not_run"])


def test_pipeline_writes_fallback_for_broken_paper(tmp_path: Path) -> None:
    from main import run_pipeline

    collection = tmp_path / "input"
    broken = collection / "broken-paper"
    broken.mkdir(parents=True)
    (broken / "paper.pdf").write_bytes(b"not a pdf")
    run_pipeline(collection, tmp_path / "out", dry_run=True)
    assert (tmp_path / "out" / "broken-paper" / "report.md").exists()
    import json
    dossier = json.loads((tmp_path / "out" / "broken-paper" / "report.json").read_text())
    assert dossier["evidence_check"][0]["verdict"] == "Cannot be assessed"


def test_generic_data_checker_reports_untrusted_code_as_unassessed(tmp_path: Path) -> None:
    from data_checker import inspect_paper_assets

    paper = tmp_path / "synthetic_paper"
    (paper / "data").mkdir(parents=True)
    (paper / "code").mkdir(parents=True)
    (paper / "data" / "metrics.csv").write_text(
        "group,cases,total,pct_rate,or_est,ci_lower,ci_upper\n"
        "A,10,100,142.0,1.50,1.60,2.10\n"
        "B,30,100,30.0,1.10,0.90,1.40\n",
        encoding="utf-8",
    )
    (paper / "code" / "reproduce.py").write_text("print('reproduced=ok')\n", encoding="utf-8")

    report = inspect_paper_assets(paper)
    joined = "\n".join(report["generic_checks"])
    assert "out-of-range percentage 142.0" in joined
    assert "outside CI [1.6, 2.1]" in joined
    assert "chi2=" in joined
    assert "code/reproduce.py: code was not executed" in joined


def test_prohibited_assessment_paths_and_titles_are_recognized(tmp_path: Path) -> None:
    from indexer import is_prohibited_assessment_file

    # Corrections/errata inside the paper folder are part of the paper package
    # (hackathon rule 5a) and must be indexed; only third-party assessments are excluded.
    assert not is_prohibited_assessment_file(Path("supplements/correction.pdf"))
    assert is_prohibited_assessment_file(Path("reviews/peer_review.txt"))
    assert is_prohibited_assessment_file(Path("analysis/reanalysis.R"))
    assert not is_prohibited_assessment_file(Path("supplements/table_s1.xlsx"))

    generic_name = tmp_path / "notes.md"
    generic_name.write_text("# Peer review report\nReviewer comments follow.", encoding="utf-8")
    assert is_prohibited_assessment_file(Path("notes.md"), file_path=generic_name)

    ordinary_supplement = tmp_path / "supplement.md"
    ordinary_supplement.write_text("# Supplementary methods\nAdditional methods and data.", encoding="utf-8")
    assert not is_prohibited_assessment_file(Path("supplement.md"), file_path=ordinary_supplement)


def test_summary_clamp_and_disk_cache(tmp_path: Path) -> None:
    from main import _clamp_summary_150_words, run_pipeline

    long_summary = " ".join(["word"] * 200)
    clamped = _clamp_summary_150_words(long_summary)
    assert len(clamped.split()) <= 150

    collection = tmp_path / "coll"
    paper = collection / "p1"
    paper.mkdir(parents=True)
    (paper / "README.md").write_text("Simple study with 50 participants.", encoding="utf-8")

    out_dir = tmp_path / "out"
    meta1 = run_pipeline(collection, out_dir, dry_run=True, use_cache=True)
    meta2 = run_pipeline(collection, out_dir, dry_run=True, use_cache=True)
    assert meta1["cache_hits"] == 0
    assert meta2["cache_hits"] == 1
    assert set(meta1["claim_metrics"]) == {
        "total", "verified", "partially_supported", "contradicted", "cannot_be_assessed",
        "verdicts", "scientific_status",
    }
    verdicts = meta1["claim_metrics"]["verdicts"]
    statuses = meta1["claim_metrics"]["scientific_status"]
    assert sum(verdicts.values()) == meta1["claim_metrics"]["total"]
    assert sum(statuses.values()) == meta1["claim_metrics"]["total"]
    assert set(meta1["evidence_validation"]) == {
        "total_candidates", "candidate_found", "location_verified", "text_verified",
        "relevance_verified", "supports_claim", "rejected",
    }
    assert set(meta1["verification_level_metrics"]) == {
        "documental_validation",
        "quantitative_consistency",
        "independent_recalculation",
        "computational_reproduction",
    }
    assert (out_dir / "run_stats.json").is_file()
    assert (out_dir / "collection_summary.md").is_file()


def test_generic_fraction_and_simplex_checks(tmp_path: Path) -> None:
    from data_checker import inspect_paper_assets

    paper = tmp_path / "frac_paper"
    (paper / "data").mkdir(parents=True)
    (paper / "data" / "genes.csv").write_text(
        "gene,mut_count,mut_pct,allele_frequency\n"
        "TP53,37/105,35,0.50\n"
        "KRAS,10/100,45,0.49\n",
        encoding="utf-8",
    )
    report = inspect_paper_assets(paper)
    joined = "\n".join(report["generic_checks"])
    assert "disagrees with mut_pct=45.0%" in joined
    assert "sums to 0.990" in joined


def test_missing_api_key_raises_without_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from main import run_pipeline

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        run_pipeline(tmp_path, tmp_path / "out", dry_run=False)


def test_synthetic_end_to_end_pdf_csv_code(tmp_path: Path) -> None:
    import json
    import pymupdf
    from main import run_pipeline

    col = tmp_path / "collection"
    p = col / "Synthetic_ML_Paper"
    (p / "data").mkdir(parents=True)
    (p / "code").mkdir(parents=True)

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Abstract\nWe evaluate a classifier on 100 samples with 92.0% accuracy.")
    doc.save(p / "paper.pdf")
    doc.close()

    (p / "data" / "results.csv").write_text("split,cases,total\ntest,92,100\ntrain,95,100\n", encoding="utf-8")
    (p / "code" / "eval.py").write_text("print('acc=0.92')\n", encoding="utf-8")

    out = tmp_path / "outputs"
    meta = run_pipeline(col, out, dry_run=True)
    assert meta["papers_count"] == 1
    assert "Synthetic_ML_Paper" in meta["per_paper"]
    assert "input_tokens" in meta["per_paper"]["Synthetic_ML_Paper"]
    assert "verified_citations" in meta["per_paper"]["Synthetic_ML_Paper"]
    assert (out / "Synthetic_ML_Paper" / "report.md").is_file()
    assert (out / "collection_summary.md").is_file()
    assert (out / "run_stats.json").is_file()
    rep = json.loads((out / "Synthetic_ML_Paper" / "report.json").read_text())
    assert rep["evidence_check"][0]["citations"][0]["verified"] is True
    assert any("code was not executed" in x for x in rep["data_and_code_check"]["could_not_run"])
    assert not any("acc=0.92" in x for x in rep["data_and_code_check"]["verified"])


def test_error_classification_context_budget_and_no_fallback_cache(tmp_path: Path) -> None:
    from main import _process_single_paper
    from models import EvidenceChunk
    from reviewer import _select_context_chunks, classify_api_error

    assert classify_api_error(RuntimeError("429 RESOURCE_EXHAUSTED")) == ("rate_limit", True)
    assert classify_api_error(RuntimeError("GenerateRequestsPerDay daily quota exceeded")) == ("daily_quota_exhausted", False)
    assert classify_api_error(RuntimeError("maximum context length exceeded")) == ("context_too_large", False)
    assert classify_api_error(RuntimeError("503 UNAVAILABLE")) == ("server_unavailable", True)

    many_chunks = [
        EvidenceChunk(
            chunk_id=f"p::big.csv::c{i}",
            paper_id="p",
            source_file="data/big.csv",
            source_type="csv",
            section="table",
            text="col1,col2\n" + ("1,2\n" * 200),
        )
        for i in range(25)
    ]
    sel, cmeta = _select_context_chunks(many_chunks, max_chunks=24, max_chars=8000)
    assert len(sel) <= 10
    assert cmeta["omitted_chunks"] >= 15

    # Broken paper without PDF produces fallback dossier and must NOT be cached
    broken_col = tmp_path / "col" / "Broken_Paper"
    broken_col.mkdir(parents=True)
    out_dir = tmp_path / "out"
    dossier, _, _, usage = _process_single_paper(broken_col, out_dir, "dry-run", use_dry_run=True, use_cache=True)
    assert "fallback" not in dossier.recommendation_rationale.lower() or not list((out_dir / ".cache").glob("*.json"))
    assert "wall_time_seconds" not in usage  # per-paper usage dict has retries/omitted_chunks
    assert "retries" in usage


def test_resolve_provider_openai_and_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    from reviewer import resolve_provider

    monkeypatch.delenv("PAPERAUDIT_PROVIDER", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-test")
    assert resolve_provider("gpt-4.1-mini") == "openai"
    assert resolve_provider("gemini-3.5-flash-lite") == "gemini"
    # The model name alone identifies OpenAI even before the per-request key is
    # injected into the environment (web UI labels the run before that point).
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert resolve_provider("gpt-4.1-mini") == "openai"
    assert resolve_provider("openai/gpt-4o") == "openai"
    assert resolve_provider("gemini-3.5-flash-lite") == "gemini"
    monkeypatch.setenv("PAPERAUDIT_PROVIDER", "openai")
    assert resolve_provider("anything") == "openai"


def test_subclaim_grounding_and_excel_quantitative_checks(tmp_path: Path) -> None:
    import openpyxl
    from data_checker import inspect_paper_assets
    from models import Citation, ClaimCheck, DataCodeCheck, EvidenceChunk, ReportingGaps, ReviewDossier, SubClaimCheck
    from verifier import verify_dossier_grounding

    p = tmp_path / "Paper_X"
    (p / "data").mkdir(parents=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Table S8"
    ws.append(["Patient ID", "Sample", "Tumor type", "Breast Probability", "Lung Probability", "Colorectum Probability"])
    ws.append(["P1", "S1", "Breast", 0.8, 0.1, 0.1])
    ws.append(["P2", "S2", "Lung", 0.1, 0.7, 0.2])
    ws.append(["P3", "S3", "Colorectum", 0.2, 0.2, 0.6])
    wb.save(p / "data" / "tables.xlsx")

    assets = inspect_paper_assets(p)
    assert any("recomputed top-1 argmax classification accuracy = 3/3 (100.00%)" in g for g in assets["generic_checks"])

    chunks = {
        "c1": EvidenceChunk(
            chunk_id="c1",
            paper_id="Paper_X",
            source_file="paper.pdf",
            source_type="pdf",
            page=2,
            section="Results",
            text="The combined test achieved 100% accuracy in this synthetic sample.",
        )
    }
    dossier = ReviewDossier(
        paper_id="Paper_X",
        summary="Summary.",
        main_claims=["Claim 1"],
        evidence_check=[
            ClaimCheck(
                claim_id="C1",
                claim_number=1,
                claim_text="Claim 1",
                verdict="Verified",
                rationale="Supported.",
                subclaims=[
                    SubClaimCheck(
                        subclaim_id="1a",
                        text="Subclaim supported",
                        verdict="Verified",
                        rationale="Quoted",
                        citations=[Citation(chunk_id="c1", source_file="paper.pdf", location="p2", evidence_quote="achieved 100% accuracy")],
                    ),
                    SubClaimCheck(
                        subclaim_id="1b",
                        text="Subclaim ungrounded",
                        verdict="Verified",
                        rationale="Invented",
                        citations=[Citation(chunk_id="c1", source_file="paper.pdf", location="p2", evidence_quote="never appears")],
                    ),
                ],
                citations=[Citation(chunk_id="c1", source_file="paper.pdf", location="p2", evidence_quote="achieved 100% accuracy")],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["Q1?"],
        recommendation="Minor revision",
        confidence="High",
        recommendation_rationale="Rationale.",
    )
    verified, stats = verify_dossier_grounding(dossier, chunks)
    assert verified.evidence_check[0].subclaims[0].verdict == "Verified"
    assert verified.evidence_check[0].subclaims[1].verdict == "Cannot be assessed"
    assert verified.evidence_check[0].verdict == "Cannot be assessed"
    assert stats["verified_citations"] == 2.0


def test_global_collection_synthesis_sections_and_all_verdicts() -> None:
    from indexer import _detect_section
    from models import Citation, ClaimCheck, DataCodeCheck, ReportingGaps, ReviewDossier
    from reviewer import build_collection_summary

    assert _detect_section("2. Experimental Setup\nWe trained on ImageNet.", "Front Matter") == "Experimental Setup"
    assert _detect_section("Statistical Analysis\nLogistic regression was used.", "Front Matter") == "Statistical Analysis"

    d1 = ReviewDossier(
        paper_id="ML_Paper_A",
        summary="Evaluates logistic regression and cross-validation on ImageNet and UK Biobank.",
        main_claims=["Model reaches 91.2% accuracy on ImageNet benchmark."],
        evidence_check=[
            ClaimCheck(
                claim_id="C1",
                claim_number=1,
                claim_text="Model reaches 91.2% accuracy on ImageNet validation benchmark.",
                verdict="Verified",
                rationale="Verified on ImageNet.",
                citations=[Citation(chunk_id="a::c1", source_file="paper.pdf", location="p.2", evidence_quote="91.2%", verified=True)],
            ),
            ClaimCheck(
                claim_id="C2",
                claim_number=2,
                claim_text="Unreported ablation claim.",
                verdict="Contradicted",
                rationale="Contradicted by Table 2.",
                citations=[Citation(chunk_id="a::c2", source_file="paper.pdf", location="p.4", evidence_quote="Table 2", verified=True)],
            ),
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(missing_information=["Training hyperparameters omitted."]),
        questions_for_authors=["Share hyperparameters?"],
        recommendation="Minor revision",
        confidence="High",
        recommendation_rationale="Solid.",
    )
    d2 = ReviewDossier(
        paper_id="Bio_Paper_B",
        summary="Re-evaluates logistic regression and cross-validation on ImageNet and UK Biobank.",
        main_claims=["Model reaches 78.4% accuracy on ImageNet benchmark."],
        evidence_check=[
            ClaimCheck(
                claim_id="C1",
                claim_number=1,
                claim_text="Model reaches 78.4% accuracy on ImageNet validation benchmark.",
                verdict="Cannot be assessed",
                rationale="Depends on split.",
                citations=[Citation(chunk_id="b::c1", source_file="paper.pdf", location="p.3", evidence_quote="78.4%", verified=True)],
            ),
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(missing_information=["Code not provided."]),
        questions_for_authors=["Share code?"],
        recommendation="Major revision",
        confidence="Medium",
        recommendation_rationale="Needs code.",
    )

    cs = build_collection_summary("multi_domain", [d1, d2])
    assert any("91.2%" in x and "78.4%" in x for x in cs.conflicting_findings)
    assert any("ImageNet" in x for x in cs.shared_data_studies)
    assert any("logistic regression" in x for x in cs.shared_data_studies)
    assert len(cs.further_evidence_needed) == 2


def test_irrelevant_quote_rejection_and_independent_benchmark() -> None:
    from eval_benchmark import run_independent_benchmark
    from models import Citation, ClaimCheck, DataCodeCheck, EvidenceChunk, ReportingGaps, ReviewDossier
    from verifier import verify_dossier_grounding

    ch = EvidenceChunk(
        chunk_id="doc::p1::c0",
        paper_id="doc",
        source_file="paper.pdf",
        source_type="pdf",
        page=1,
        section="Acknowledgments",
        text="Funding was provided by National Grant 42.",
    )
    dos = ReviewDossier(
        paper_id="doc",
        summary="s",
        main_claims=["Treatment reduced cardiovascular mortality by 35%."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Treatment reduced cardiovascular mortality by 35%.",
                verdict="Verified",
                rationale="Irrelevant citation test",
                citations=[
                    Citation(
                        chunk_id="doc::p1::c0",
                        source_file="paper.pdf",
                        location="p1",
                        evidence_quote="Funding was provided by National Grant 42.",
                    )
                ],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["Q?"],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="r",
    )
    verified, stats = verify_dossier_grounding(dos, {"doc::p1::c0": ch})
    assert stats["verified_citations"] == 0.0
    assert verified.evidence_check[0].verdict == "Cannot be assessed"

    indep = run_independent_benchmark()
    assert indep["documents_evaluated"] == 6
    assert indep["adversarial_passed"] == indep["adversarial_total"]
    assert indep["metrics"]["f1_score"] >= 0.85



def test_enum_normalization_accepts_llm_variants() -> None:
    from models import ClaimCheck, QuantitativeCheck, ReviewDossier, DataCodeCheck, ReportingGaps

    qc = QuantitativeCheck(
        claim_or_metric="metric",
        data_used="table.csv",
        procedure="recompute",
        recomputed_result="41",
        published_result="41",
        difference="0",
        conclusion="Matches",
        status="problem",  # type: ignore[arg-type]
    )
    assert qc.status == "discrepancy"

    claim = ClaimCheck(claim_number=1, claim_text="C", verdict="PARTIALLY SUPPORTED", rationale="R")  # type: ignore[arg-type]
    assert claim.verdict == "Cannot be assessed"

    dossier = ReviewDossier(
        paper_id="p",
        summary="S",
        main_claims=[],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="minor revision",  # type: ignore[arg-type]
        confidence="moderate",  # type: ignore[arg-type]
        recommendation_rationale="R",
    )
    assert dossier.recommendation == "Minor revision"
    assert dossier.confidence == "Medium"
    assert dossier.audit_status == "complete"


def test_zero_citations_have_unknown_grounding() -> None:
    from models import DataCodeCheck, ReportingGaps, ReviewDossier
    from verifier import verify_dossier_grounding

    dossier = ReviewDossier(
        paper_id="p",
        summary="S",
        main_claims=[],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="R",
    )
    _, stats = verify_dossier_grounding(dossier, {})
    assert stats["total_citations"] == 0
    assert stats["grounding_rate"] is None


def test_contingency_dossier_is_not_rendered_as_a_recommendation() -> None:
    from main import _is_contingency_dossier
    from models import DataCodeCheck, ReportingGaps, ReviewDossier
    from reviewer import render_dossier_markdown

    dossier = ReviewDossier(
        paper_id="p",
        summary="Audit failed before evidence review.",
        main_claims=[],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Major revision",
        confidence="Low",
        recommendation_rationale="Low-confidence fallback because ingestion/review failed (schema_validation; retries=0).",
        audit_status="contingency",
    )
    assert _is_contingency_dossier(dossier) is True
    markdown = render_dossier_markdown(dossier)
    assert "No evaluable" in markdown
    assert "**Major revision**" not in markdown


def test_schema_validation_error_is_retryable() -> None:
    from pydantic import ValidationError
    from reviewer import classify_api_error

    error = ValidationError.from_exception_data(
        "ReviewDossier",
        [
            {
                "type": "literal_error",
                "loc": ("data_and_code_check", "quantitative_checks", 1, "status"),
                "input": "problem",
                "ctx": {"expected": "'verified', 'discrepancy' or 'not_reproducible'"},
            }
        ],
    )
    assert classify_api_error(error) == ("schema_validation", True)


def _fake_chat_completion(payloads: list[dict], calls: list[object]):
    """Build a urlopen replacement that returns the given chat-completion payloads in order."""

    class _Response:
        def __init__(self, payload: dict) -> None:
            self._payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def read(self) -> bytes:
            import json as _json

            return _json.dumps(self._payload).encode("utf-8")

    def _urlopen(req, timeout=0):  # noqa: ANN001, ANN202
        import json as _json

        calls.append(req)
        index = min(len(calls) - 1, len(payloads) - 1)
        content = _json.dumps(payloads[index])
        return _Response(
            {
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7},
            }
        )

    return _urlopen


_VALID_DOSSIER = {
    "paper_id": "p",
    "summary": "S",
    "main_claims": [],
    "evidence_check": [],
    "data_and_code_check": {"verified": [], "failed": [], "could_not_run": [], "quantitative_checks": []},
    "reporting_gaps": {"documented_problems": [], "missing_information": []},
    "questions_for_authors": [],
    "recommendation": "Minor revision",
    "confidence": "Medium",
    "recommendation_rationale": "R",
}


def test_openai_invalid_schema_is_repaired_and_tokens_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    from models import ReviewDossier
    from reviewer import _openai_chat_json

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("PAPERAUDIT_MAX_RETRIES", "1")
    monkeypatch.setattr("reviewer.time.sleep", lambda *_: None)

    invalid = dict(_VALID_DOSSIER)
    invalid.pop("summary")
    calls: list[object] = []
    monkeypatch.setattr("urllib.request.urlopen", _fake_chat_completion([invalid, dict(_VALID_DOSSIER)], calls))

    telemetry: dict[str, object] = {
        "retries": 0,
        "retry_wait_seconds": 0.0,
        "rate_limit_429_count": 0,
        "last_error_cause": None,
        "omitted_chunks": 0,
    }
    dossier, in_tok, out_tok = _openai_chat_json("prompt", ReviewDossier, "gpt-4.1-mini", telemetry, 100)

    assert isinstance(dossier, ReviewDossier)
    assert len(calls) == 2
    assert telemetry["retries"] == 1
    assert telemetry["last_error_cause"] == "schema_validation"
    assert in_tok == 11 and out_tok == 7


def test_openai_schema_failure_preserves_consumed_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    from models import ReviewDossier
    from reviewer import _openai_chat_json

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("PAPERAUDIT_MAX_RETRIES", "0")
    monkeypatch.setattr("reviewer.time.sleep", lambda *_: None)

    invalid = dict(_VALID_DOSSIER)
    invalid.pop("summary")
    calls: list[object] = []
    monkeypatch.setattr("urllib.request.urlopen", _fake_chat_completion([invalid], calls))

    telemetry: dict[str, object] = {
        "retries": 0,
        "retry_wait_seconds": 0.0,
        "rate_limit_429_count": 0,
        "last_error_cause": None,
        "omitted_chunks": 0,
    }
    with pytest.raises(RuntimeError) as exc_info:
        _openai_chat_json("prompt", ReviewDossier, "gpt-4.1-mini", telemetry, 100)

    assert "Schema validation failed" in str(exc_info.value)
    assert exc_info.value.paper_telemetry["input_tokens"] == 11  # type: ignore[attr-defined]
    assert exc_info.value.paper_telemetry["output_tokens"] == 7  # type: ignore[attr-defined]
