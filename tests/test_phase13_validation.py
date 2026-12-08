"""Phase 13 unit tests: citation stages, quantitative extraction, 4-level separation, and consistency."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    EvidenceChunk,
    QuantitativeCheck,
    ReportingGaps,
    ReviewDossier,
)
from precision import (
    apply_metric_comparability,
    build_three_level_verification,
    extract_quantitative_evidence,
    recover_from_omitted_chunks,
    validate_dossier_consistency,
)
from verifier import verify_dossier_grounding


def test_printed_page_mismatch_in_location_blocks_claim_supported() -> None:
    chunk = EvidenceChunk(
        chunk_id="paper_p3_c0",
        paper_id="study_x",
        source_file="paper.pdf",
        source_type="pdf",
        page=3,
        printed_page="412",
        section="Results",
        text="In 500 patients, sensitivity was 88.0% (95% CI 84.0 to 91.5).",
    )
    cit = Citation(
        chunk_id=chunk.chunk_id,
        source_file="paper.pdf",
        location="PDF p. 3, printed p. 999, Results",
        evidence_quote="In 500 patients, sensitivity was 88.0% (95% CI 84.0 to 91.5).",
        pdf_page=3,
    )
    dossier = ReviewDossier(
        paper_id="study_x",
        summary="Sensitivity was 88.0%.",
        main_claims=["Sensitivity was 88.0% in 500 patients."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Sensitivity was 88.0% in 500 patients.",
                verdict="Verified",
                citations=[cit],
                rationale="Reported in Results.",
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="Base.",
    )
    out, _ = verify_dossier_grounding(dossier, {chunk.chunk_id: chunk})
    c = out.evidence_check[0]
    assert c.citations[0].text_exists is True
    assert c.citations[0].source_correct is True
    assert c.citations[0].location_correct is False
    assert c.citations[0].claim_supported is False
    assert c.verdict == "Cannot be assessed"


def test_recover_from_omitted_chunks_preserves_rejected_candidates_and_sets_flags() -> None:
    omitted_overclaim = EvidenceChunk(
        chunk_id="p_p2_c0",
        paper_id="study_y",
        source_file="paper.pdf",
        source_type="pdf",
        page=2,
        section="Results",
        text="Biomarker X was correlated with mortality in 200 patients (r=0.45, p=0.01).",
    )
    omitted_valid = EvidenceChunk(
        chunk_id="p_p4_c0",
        paper_id="study_y",
        source_file="paper.pdf",
        source_type="pdf",
        page=4,
        section="Results",
        text="Overall survival at 24 months was 76.5% (153/200) in the validation cohort.",
    )
    dossier = ReviewDossier(
        paper_id="study_y",
        summary="Summary.",
        main_claims=["Biomarker X causes mortality.", "Overall survival at 24 months was 76.5%."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Biomarker X causes mortality in 200 patients.",
                verdict="Cannot be assessed",
                citations=[],
                rationale="Unverified.",
            ),
            ClaimCheck(
                claim_number=2,
                claim_text="Overall survival at 24 months was 76.5% in the validation cohort.",
                verdict="Cannot be assessed",
                citations=[],
                rationale="Unverified.",
            ),
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="Base.",
    )
    out = recover_from_omitted_chunks(dossier, [omitted_overclaim, omitted_valid], initial_chunk_ids=set())
    c1, c2 = out.evidence_check
    assert c1.verdict == "Cannot be assessed"
    assert len(c1.candidate_evidences) >= 1
    assert c1.candidate_evidences[0].state == "PARTIALLY_SUPPORTS"
    assert c2.verdict == "Verified"
    assert c2.citations[0].text_exists is True
    assert c2.citations[0].location_correct is True
    assert c2.citations[0].source_correct is True
    assert c2.citations[0].claim_relevant is True
    assert c2.citations[0].claim_supported is True


def test_extract_quantitative_evidence_and_multi_model_split() -> None:
    text = (
        "In 450 patients (n=450), Model 1 achieved 72.5% (95% CI 68.0 to 77.0, p=0.002) "
        "in Table 2, whereas Logistic Regression achieved 81.0% (364/450, p<0.001)."
    )
    ext = extract_quantitative_evidence(text, source_file="table_2.csv")
    assert "%" in ext["units"]
    assert "364/450" in ext["denominators"]
    assert len(ext["confidence_intervals"]) == 1
    assert len(ext["p_values"]) == 2
    assert len(ext["sample_sizes"]) >= 1
    assert len(ext["statistical_models"]) == 2
    assert len(ext["model_results"]) == 2
    assert any("table 2" in tf.lower() for tf in ext["associated_tables_figures"])


def test_ci_only_check_is_consistency_not_recalculation_or_reproduction() -> None:
    qc = QuantitativeCheck(
        claim_or_metric="Accuracy 92.0% (95% CI 88.0-95.0)",
        data_used="data/metrics.csv",
        procedure="Estimate 92.0 falls within confidence interval [88.0, 95.0]",
        recomputed_result="within CI [88.0, 95.0]",
        published_result="92.0%",
        difference="0",
        conclusion="Estimate within reported CI.",
        status="verified",
        category="quantitative",
    )
    dos = ReviewDossier(
        paper_id="ci-only",
        summary="Summary.",
        main_claims=["Accuracy 92.0%."],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(quantitative_checks=[qc]),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="Base.",
    )
    apply_metric_comparability(dos)
    assert qc.confidence_interval != ""
    build_three_level_verification(dos, {"csv_checks": ["PASS: data/metrics.csv"]})
    by_level = {lvl.level: lvl for lvl in dos.verification_levels}
    assert by_level["documental_validation"].performed is True
    assert by_level["quantitative_consistency"].performed is True
    assert by_level["independent_recalculation"].performed is False
    assert by_level["computational_reproduction"].performed is False


def test_validate_dossier_consistency_flags_overstated_summary_and_ungrounded_verified() -> None:
    dos = ReviewDossier(
        paper_id="consistency-test",
        summary="All 2 claims are verified with 100% verified evidence.",
        main_claims=["Claim A", "Claim B"],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Claim A",
                verdict="Verified",
                citations=[],
                rationale="Marked verified without citation.",
            ),
            ClaimCheck(
                claim_number=2,
                claim_text="Claim B",
                verdict="Cannot be assessed",
                citations=[],
                rationale="No evidence.",
            ),
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Accept",
        confidence="High",
        recommendation_rationale="Base.",
    )
    validate_dossier_consistency(dos)
    assert dos.evidence_check[0].verdict == "Cannot be assessed"
    types = {ic.discrepancy_type for ic in dos.internal_contradictions}
    assert "verified_without_sufficient_evidence" in types
    assert "summary_overstates_verification" in types
