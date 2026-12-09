"""Phase 9 tests: 6-stage evidence states, adaptive recovery, C3a/C3b significance, C4/C5, calibrated recommendations."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from indexer import index_paper_folder
from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    EvidenceChunk,
    Finding,
    ReportingGaps,
    ReviewDossier,
    SubClaimCheck,
)
from precision import (
    recover_from_omitted_chunks,
    refine_editorial_recommendation_and_questions,
)
from verifier import verify_dossier_grounding

PAPERS_DIR = ROOT / "data" / "AI_Robotix_Hackathon_Papers"


def test_six_stage_evidence_candidate_states_recorded():
    chunk = EvidenceChunk(
        chunk_id="m::p1::c0",
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        source_file="paper.pdf",
        source_type="pdf",
        page=1,
        section="Results",
        text="The genotype score predicted incident diabetes (odds ratio 1.12 per risk allele, p<0.001).",
    )
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["c1"],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Genotype score predicted incident diabetes with odds ratio 1.12.",
                verdict="Verified",
                rationale="r",
                citations=[
                    Citation(chunk_id=chunk.chunk_id, source_file="paper.pdf", location="p1", evidence_quote="odds ratio 1.12 per risk allele"),
                    Citation(chunk_id=chunk.chunk_id, source_file="paper.pdf", location="p1", evidence_quote="Fabricated non-existent text"),
                    Citation(chunk_id="nonexistent::p99::c0", source_file="paper.pdf", location="p99", evidence_quote="odds ratio 1.12"),
                ],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="High",
        recommendation_rationale="r",
    )
    verified, stats = verify_dossier_grounding(dos, {chunk.chunk_id: chunk})
    assert stats["verified_citations"] == 2.0
    cands = verified.evidence_check[0].candidate_evidences
    assert len(cands) == 3
    assert cands[0].state == "SUPPORTS_CLAIM" and cands[0].supports_claim is True
    assert [event.state for event in cands[0].validation_history] == [
        "CANDIDATE_FOUND", "LOCATION_VERIFIED", "TEXT_VERIFIED", "RELEVANCE_VERIFIED", "SUPPORTS_CLAIM",
    ]
    assert cands[1].state == "REJECTED" and cands[1].location_verified is True and cands[1].text_verified is False
    assert cands[1].validation_history[-1].state == "REJECTED"
    assert cands[2].state == "SUPPORTS_CLAIM" and cands[2].location_verified is True


def test_verifier_relocates_exact_quote_with_wrong_chunk_id():
    cited_chunk = EvidenceChunk(
        chunk_id="paper::p1::c0", paper_id="paper", source_file="paper.pdf",
        source_type="pdf", page=1, section="Abstract", text="Background and study objective.",
    )
    actual_chunk = EvidenceChunk(
        chunk_id="paper::p4::c0", paper_id="paper", source_file="paper.pdf",
        source_type="pdf", page=4, section="Results",
        text="Patients with IDH1 mutations had significantly improved survival (P < 0.001).",
    )
    dos = ReviewDossier(
        paper_id="paper", summary="s", main_claims=["IDH1 mutations improved survival."],
        evidence_check=[ClaimCheck(
            claim_number=1, claim_text="IDH1 mutations improved survival.", verdict="Verified",
            rationale="r", citations=[Citation(
                chunk_id=cited_chunk.chunk_id, source_file="paper.pdf", location="p1",
                evidence_quote="Patients with IDH1 mutations had significantly improved survival",
            )],
        )],
        data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"], recommendation="Minor revision", confidence="Medium",
        recommendation_rationale="r",
    )
    verified, stats = verify_dossier_grounding(
        dos, {c.chunk_id: c for c in (cited_chunk, actual_chunk)},
    )
    citation = verified.evidence_check[0].citations[0]
    assert verified.evidence_check[0].verdict == "Cannot be assessed"
    assert stats["verified_citations"] == 1.0
    assert citation.chunk_id == actual_chunk.chunk_id
    assert citation.pdf_page == 4
    assert citation.verified is True
    assert citation.text_exists is True
    assert citation.source_correct is True
    assert citation.location_correct is False
    assert citation.claim_relevant is True
    assert citation.claim_supported is False


def test_quote_presence_does_not_hide_wrong_source_or_wrong_page():
    chunk = EvidenceChunk(
        chunk_id="paper::p4::c0", paper_id="paper", source_file="paper.pdf",
        source_type="pdf", page=4, printed_page="12", section="Results",
        text="The intervention reduced the measured outcome by 18 percent in the study group.",
    )
    dossier = ReviewDossier(
        paper_id="paper", summary="s", main_claims=["Outcome decreased."],
        evidence_check=[ClaimCheck(
            claim_number=1, claim_text="The intervention reduced the measured outcome.",
            verdict="Verified", rationale="r", citations=[Citation(
                chunk_id=chunk.chunk_id, source_file="other.pdf", location="PDF p. 2, Methods",
                pdf_page=2, printed_page="8",
                evidence_quote="The intervention reduced the measured outcome by 18 percent",
            )],
        )],
        data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"], recommendation="Minor revision", confidence="Medium",
        recommendation_rationale="r",
    )
    checked, _ = verify_dossier_grounding(dossier, {chunk.chunk_id: chunk})
    citation = checked.evidence_check[0].citations[0]
    assert checked.evidence_check[0].verdict == "Cannot be assessed"
    assert citation.text_exists is True
    assert citation.location_correct is False
    assert citation.source_correct is False
    assert citation.claim_supported is False
    assert checked.evidence_check[0].candidate_evidences[0].text_verified is True


def test_verifier_accepts_exact_pdf_quote_split_across_context_chunks():
    """A chunk boundary is a context limit, not a source-document boundary."""
    source = "The treatment group showed a meaningful improvement in the primary outcome (P = 0.01) after adjustment for baseline severity."
    split_at = 76
    overlap = 40
    first_text = source[:split_at]
    second_text = source[split_at - overlap :]
    first = EvidenceChunk(
        chunk_id="paper::paper.pdf::p1::c0", paper_id="paper", source_file="paper.pdf",
        source_type="pdf", page=1, section="Results", char_start=0,
        char_end=split_at, text=first_text,
    )
    second = EvidenceChunk(
        chunk_id="paper::paper.pdf::p1::c1", paper_id="paper", source_file="paper.pdf",
        source_type="pdf", page=1, section="Results", char_start=split_at - overlap,
        char_end=len(source), text=second_text,
    )
    dossier = ReviewDossier(
        paper_id="paper", summary="s", main_claims=["Treatment improved the outcome."],
        evidence_check=[ClaimCheck(
            claim_number=1, claim_text="Treatment improved the primary outcome.",
            verdict="Verified", rationale="r", citations=[Citation(
                chunk_id=second.chunk_id, source_file="paper.pdf", location="p1",
                evidence_quote="meaningful improvement in the primary outcome (P=0.01) after adjustment",
            )],
        )],
        data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"], recommendation="Minor revision", confidence="Medium",
        recommendation_rationale="r",
    )

    verified, stats = verify_dossier_grounding(dossier, {first.chunk_id: first, second.chunk_id: second})
    citation = verified.evidence_check[0].citations[0]
    assert stats["verified_citations"] == 1.0
    assert citation.verified is True
    assert citation.pdf_page == 1
    assert citation.chunk_id == first.chunk_id


def test_verifier_reconstructs_ellipsized_quote_from_one_exact_source_span():
    source = EvidenceChunk(
        chunk_id="paper::p3::c0", paper_id="paper", source_file="paper.pdf",
        source_type="pdf", page=3, section="Results",
        text="Patients receiving treatment had improved survival with a median follow-up of five years.",
    )
    dos = ReviewDossier(
        paper_id="paper", summary="s", main_claims=["Treatment improved survival."],
        evidence_check=[ClaimCheck(
            claim_number=1, claim_text="Treatment improved survival.", verdict="Verified",
            rationale="r", citations=[Citation(
                chunk_id="wrong::p1::c0", source_file="paper.pdf", location="p1",
                evidence_quote="Patients receiving treatment ... median follow-up of five years",
            )],
        )],
        data_and_code_check=DataCodeCheck(), reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"], recommendation="Minor revision", confidence="Medium",
        recommendation_rationale="r",
    )
    verified, stats = verify_dossier_grounding(dos, {source.chunk_id: source})
    citation = verified.evidence_check[0].citations[0]
    assert stats["verified_citations"] == 1.0
    assert citation.chunk_id == source.chunk_id
    assert citation.evidence_quote == source.text.rstrip(".")
    assert citation.original_snippet == "Patients receiving treatment ... median follow-up of five years"


def test_c3a_significant_vs_c3b_nonsignificant_subclaims():
    csv_chunk = EvidenceChunk(
        chunk_id="m::data/table_3_model_discrimination.csv::L1-4",
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        source_file="data/table_3_model_discrimination.csv",
        source_type="csv",
        line_start=1,
        line_end=4,
        text="model,c_base,c_geno,p_value\nSex,0.534,0.581,0.01\nSex and family history,0.595,0.615,0.11",
    )
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["C3"],
        evidence_check=[
            ClaimCheck(
                claim_number=3,
                claim_text="Genotype score improves discrimination when added to sex and family history.",
                verdict="Verified",
                rationale="Split C3a and C3b.",
                subclaims=[
                    SubClaimCheck(
                        subclaim_id="3a",
                        text="Adding genotype score to sex improved C statistic from 0.534 to 0.581 (p=0.01).",
                        verdict="Verified",
                        rationale="Significant improvement.",
                        citations=[Citation(chunk_id=csv_chunk.chunk_id, source_file="data/table_3_model_discrimination.csv", location="L2", evidence_quote="Sex,0.534,0.581,0.01")],
                    ),
                    SubClaimCheck(
                        subclaim_id="3b",
                        text="Adding genotype score to sex and family history significantly improved C statistic from 0.595 to 0.615.",
                        verdict="Verified",
                        rationale="Overstated significance.",
                        citations=[Citation(chunk_id=csv_chunk.chunk_id, source_file="data/table_3_model_discrimination.csv", location="L3", evidence_quote="Sex and family history,0.595,0.615,p=0.11")],
                    ),
                ],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="r",
    )
    # Use verbatim row in chunk for 3b
    csv_chunk.text = "model,c_base,c_geno,p_value\nSex,0.534,0.581,0.01\nSex and family history,0.595,0.615,p=0.11"
    verified, _ = verify_dossier_grounding(dos, {csv_chunk.chunk_id: csv_chunk})
    assert verified.evidence_check[0].subclaims[0].verdict == "Verified"
    assert verified.evidence_check[0].subclaims[1].verdict == "Contradicted"


@pytest.mark.skipif(not PAPERS_DIR.is_dir(), reason="Sample papers directory not present")
def test_adaptive_recovery_recovers_table3_from_omitted_chunks_and_c5_abstains():
    chunks = index_paper_folder(PAPERS_DIR / "01_Meigs_2008_Type_2_Diabetes")
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["C3", "C5"],
        evidence_check=[
            ClaimCheck(
                claim_number=3,
                claim_text="Clinical risk factors C statistic was 0.900 without genotype score and 0.901 with genotype score.",
                verdict="Cannot be assessed",
                rationale="Initially missed.",
            ),
            ClaimCheck(
                claim_number=5,
                claim_text="Each of the 18 individual SNPs had statistically significant independent odds ratios in Table S9.",
                verdict="Cannot be assessed",
                rationale="Individual SNP table not provided.",
            ),
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="r",
    )
    recover_from_omitted_chunks(dos, chunks, initial_chunk_ids=set())
    # C3 should be recovered deterministically from table_3_model_discrimination.csv
    assert dos.evidence_check[0].verdict == "Verified"
    assert dos.evidence_check[0].recovery_status == "evidence_found"
    assert dos.evidence_check[0].recovery_attempts == 1
    # C5 must remain Cannot be assessed because Table S9 is absent
    assert dos.evidence_check[1].verdict == "Cannot be assessed"


def test_calibrated_recommendation_does_not_force_major_for_missing_code_and_dedups_questions():
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["c1"],
        evidence_check=[
            ClaimCheck(claim_number=1, claim_text="c1", verdict="Verified", scientific_status="SUPPORTED", rationale="r"),
            ClaimCheck(claim_number=2, claim_text="c2", verdict="Cannot be assessed", scientific_status="NOT_ASSESSABLE", rationale="missing"),
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(missing_information=["No code supplied"]),
        questions_for_authors=[
            "Please clarify the reclassification percentages 4.1% and 8.0%.",
            "Could you explain the reclassification improvement values?",
            "Please share the missing supplementary appendix PDF.",
            "Could the authors provide the missing supplementary appendix?",
        ],
        recommendation="Major revision",
        confidence="Medium",
        recommendation_rationale="Base.",
        findings=[
            Finding(finding_type="not_reproducible", statement="No analysis code supplied", severity="high", confidence="High", explanation="Code missing"),
            Finding(finding_type="missing_information", statement="Supplement restricted", severity="high", confidence="High", explanation="Restricted dbGaP"),
            Finding(finding_type="methodological_limitation", statement="Ancestry limitation", severity="high", confidence="Medium", explanation="European ancestry"),
        ],
    )
    refine_editorial_recommendation_and_questions(dos)
    assert dos.recommendation == "Minor revision"
    # Only the reclassification questions survive (deduplicated): the paper does
    # not reference a supplementary appendix or available code, so those
    # questions are audit limitations, not author questions (Phase 17 rule 4G).
    assert len(dos.questions_for_authors) == 1
    assert not any("supplement" in q.lower() or "appendix" in q.lower() for q in dos.questions_for_authors)

