"""Unit and integration tests for the AI Robotix Scientific Paper Reviewer MVP."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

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
                verdict="Supported",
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
                verdict="Supported",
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
    assert verified.evidence_check[0].verdict == "Supported"
    assert len(verified.evidence_check[0].citations) == 1
    assert verified.evidence_check[0].citations[0].verified is True

    # Claim B had a fabricated quote -> dropped and downgraded to Cannot be assessed
    assert verified.evidence_check[1].verdict == "Cannot be assessed"
    assert len(verified.evidence_check[1].citations) == 0
    assert stats["verified_citations"] == 1.0
    assert stats["total_citations"] == 2.0

