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
    assert stats["verified_citations"] == 1.0
    cands = verified.evidence_check[0].candidate_evidences
    assert len(cands) == 3
    assert cands[0].state == "SUPPORTS_CLAIM" and cands[0].supports_claim is True
    assert cands[1].state == "REJECTED" and cands[1].location_verified is True and cands[1].text_verified is False
    assert cands[2].state == "REJECTED" and cands[2].location_verified is False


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
    assert len(dos.questions_for_authors) == 2

