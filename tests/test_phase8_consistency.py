"""Phase 8 tests: internal consistency validator, staged recovery over omitted chunks, recommendation policy, and question dedup."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_checker import inspect_paper_assets
from indexer import discover_paper_dirs, index_paper_folder
from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    Finding,
    ReportingGaps,
    ReviewDossier,
)
from precision import (
    finalize_dossier,
    recover_from_omitted_chunks,
    refine_editorial_recommendation_and_questions,
    validate_dossier_consistency,
)
from reviewer import _select_context_chunks, review_paper_dry_run
from verifier import verify_dossier_grounding

PAPERS_DIR = ROOT / "data" / "AI_Robotix_Hackathon_Papers"


def test_consistency_does_not_compare_percentages_from_different_metrics():
    def dossier(summary: str, quote: str) -> ReviewDossier:
        return ReviewDossier(
            paper_id="generic-study", summary=summary, main_claims=["A bounded percentage claim."],
            evidence_check=[ClaimCheck(
                claim_number=1, claim_text="A bounded percentage claim.", verdict="Verified",
                scientific_status="SUPPORTED", rationale="Source passage.", citations=[Citation(
                    chunk_id="study::p1", source_file="paper.pdf", location="PDF p. 1",
                    evidence_quote=quote, verified=True,
                )],
            )],
            data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(),
            questions_for_authors=["q"], recommendation="Minor revision", confidence="Medium",
            recommendation_rationale="Base.",
        )

    unrelated_metric = dossier(
        "The sensitivity was at most 4%.",
        "8.4% of participants were male in the analyzed cohort.",
    )
    validate_dossier_consistency(unrelated_metric)
    assert unrelated_metric.internal_contradictions == []

    same_metric = dossier("Sensitivity was at most 4%.", "Sensitivity was 8.4%.")
    validate_dossier_consistency(same_metric)
    assert len(same_metric.internal_contradictions) == 1
    assert same_metric.internal_contradictions[0].discrepancy_type == "summary_vs_evidence_bound"


def test_editorial_recommendation_policy_distinguishes_3_high_findings_vs_presentation():
    dos_major = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["c1"],
        evidence_check=[ClaimCheck(claim_number=1, claim_text="c1", verdict="Verified", scientific_status="SUPPORTED", rationale="r")],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="Base.",
        findings=[
            Finding(finding_type="apparent_discrepancy", statement="f1", severity="high", confidence="High", explanation="e1"),
            Finding(finding_type="confirmed_error", statement="f2", severity="high", confidence="High", explanation="e2"),
            Finding(finding_type="missing_information", statement="f3", severity="high", confidence="Medium", explanation="e3"),
        ],
    )
    refine_editorial_recommendation_and_questions(dos_major)
    assert dos_major.recommendation == "Major revision"
    assert any("3 hallazgos críticos" in b or "confirmado" in b for b in dos_major.recommendation_basis)

    # Presentation/documentation-only high finding without confirmed scientific error stays Minor revision with justification
    dos_minor = ReviewDossier(
        paper_id="p_minor",
        summary="s",
        main_claims=["c1"],
        evidence_check=[ClaimCheck(claim_number=1, claim_text="c1", verdict="Verified", scientific_status="SUPPORTED", rationale="r")],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="Base.",
        findings=[
            Finding(finding_type="missing_information", statement="Supplement PDF missing", severity="high", confidence="High", explanation="Missing supplement"),
        ],
    )
    refine_editorial_recommendation_and_questions(dos_minor)
    assert dos_minor.recommendation == "Minor revision"
    assert any("presentación/documentación" in b for b in dos_minor.recommendation_basis)


def test_topic_aware_question_deduplication_preserves_distinct_topics():
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["c1"],
        evidence_check=[ClaimCheck(claim_number=1, claim_text="c1", verdict="Verified", scientific_status="SUPPORTED", rationale="r")],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[
            "Please clarify the denominator difference between 2377 and 2434 participants.",
            "Could the authors explain the denominator discrepancy between 2377 and 2434?",
            "Please share the analysis code scripts for computational reproduction.",
            "How does the population cohort generalize to external asymptomatic patients?",
        ],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="Base.",
    )
    refine_editorial_recommendation_and_questions(dos)
    # 2 denominator duplicates merged into 1, plus 1 generalization = 2.
    # The code question is dropped: the paper does not mention available code,
    # so it is recorded as an audit limitation instead (Phase 17 rule 4G).
    assert len(dos.questions_for_authors) == 2
    assert not any("code" in q.lower() for q in dos.questions_for_authors)


@pytest.mark.skipif(not PAPERS_DIR.is_dir(), reason="Sample papers directory not present")
def test_meigs_staged_recovery_over_omitted_chunks_and_five_paper_regression():
    meigs_dir = PAPERS_DIR / "01_Meigs_2008_Type_2_Diabetes"
    chunks = index_paper_folder(meigs_dir)
    selected, meta = _select_context_chunks(chunks, max_chunks=28, max_chars=42000)
    selected_ids = set(meta["selected_chunk_ids"])  # type: ignore[arg-type]
    assert len(chunks) > len(selected_ids)

    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["Risk reclassification was evaluated with the genotype score."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Risk reclassification was evaluated with the genotype score.",
                verdict="Cannot be assessed",
                rationale="Needs staged search.",
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="r",
    )
    recover_from_omitted_chunks(dos, chunks, initial_chunk_ids=selected_ids)
    assert dos.context_coverage is not None
    assert dos.context_coverage.total_available_chunks == len(chunks)
    assert dos.context_coverage.omitted_from_initial_context == len(chunks) - len(selected_ids)

    # Regression across all 5 real papers via finalize_dossier
    for pdir in discover_paper_dirs(PAPERS_DIR):
        p_chunks = index_paper_folder(pdir)
        p_assets = inspect_paper_assets(pdir)
        p_dos = review_paper_dry_run(pdir.name, p_chunks, p_assets)
        p_dos, _ = verify_dossier_grounding(p_dos, {c.chunk_id: c for c in p_chunks})
        p_dos = finalize_dossier(p_dos, p_chunks, p_assets)
        assert p_dos.indicators is not None
        assert len(p_dos.verification_levels) == 4
        assert p_dos.context_coverage is not None

