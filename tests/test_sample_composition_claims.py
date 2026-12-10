"""Deterministic claims for explicit sample-composition splits."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from models import (
    ClaimCheck,
    DataCodeCheck,
    EvidenceChunk,
    ReportingGaps,
    ReviewDossier,
)
from precision import add_sample_composition_claims


def _chunk(text: str, chunk_id: str = "p::paper.pdf::p2::c2") -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=chunk_id,
        paper_id="synthetic",
        source_file="paper.pdf",
        source_type="pdf",
        page=2,
        section="Results",
        text=text,
    )


def _dossier(claims: list[ClaimCheck] | None = None) -> ReviewDossier:
    return ReviewDossier(
        paper_id="synthetic",
        summary="synthetic",
        main_claims=[claim.claim_text for claim in claims or []],
        evidence_check=list(claims or []),
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="synthetic",
    )


SPLIT_TEXT = (
    "Association Studies. Affected individuals were randomly selected from each\n"
    "of 30 families with familial Alzheimer disease. In\n"
    "28 of the families the disease was of the late-onset type (mean\n"
    "age of onset >60 years of age), and in 2 of the families, early\n"
    "onset (mean age of onset < 60 years of age). Controls used\n"
    "in the study were 91 unrelated grandparents."
)


def test_adds_verified_claim_with_reported_counts_and_labels():
    dossier = _dossier()

    add_sample_composition_claims(dossier, [_chunk(SPLIT_TEXT)])

    assert len(dossier.evidence_check) == 1
    claim = dossier.evidence_check[0]
    assert claim.verdict == "Verified"
    assert claim.claim_text == (
        "The study sample includes 28 families with late-onset disease "
        "and 2 families with early-onset disease."
    )
    assert len(claim.citations) == 1
    assert claim.citations[0].verified
    assert "28 of the families" in claim.citations[0].evidence_quote
    assert "2 of the families" in claim.citations[0].evidence_quote
    assert dossier.main_claims == [claim.claim_text]


def test_falls_back_to_the_literal_split_when_labels_are_not_named():
    dossier = _dossier()
    text = "In 12 of the patients the disease was severe and in 4 of the patients it was mild."

    add_sample_composition_claims(dossier, [_chunk(text)])

    assert len(dossier.evidence_check) == 1
    claim = dossier.evidence_check[0]
    assert claim.claim_text.startswith("The paper reports the sample composition:")
    assert "12 of the patients" in claim.claim_text
    assert claim.citations[0].verified


def test_does_not_duplicate_a_split_already_in_a_claim():
    existing = ClaimCheck(
        claim_id="C1",
        claim_number=1,
        claim_text="The sample has 28 late-onset families and 2 early-onset families.",
        verdict="Verified",
        rationale="literal",
    )
    dossier = _dossier([existing])

    add_sample_composition_claims(dossier, [_chunk(SPLIT_TEXT)])

    assert len(dossier.evidence_check) == 1


def test_ignores_text_without_an_explicit_split():
    dossier = _dossier()
    text = "The study included 30 families. Controls were 91 unrelated grandparents."

    add_sample_composition_claims(dossier, [_chunk(text)])

    assert dossier.evidence_check == []


def test_is_idempotent_and_ignores_non_pdf_chunks():
    dossier = _dossier()
    chunk = _chunk(SPLIT_TEXT)
    csv_chunk = EvidenceChunk(
        chunk_id="p::data.csv::L1",
        paper_id="synthetic",
        source_file="data.csv",
        source_type="csv",
        text=SPLIT_TEXT,
    )

    add_sample_composition_claims(dossier, [chunk])
    add_sample_composition_claims(dossier, [chunk, csv_chunk])

    assert len(dossier.evidence_check) == 1
