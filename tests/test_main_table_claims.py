"""Deterministic claims for main data tables (no inference, literal citations)."""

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
from precision import add_main_table_claims


def _chunk(
    chunk_id: str,
    source_file: str,
    text: str,
    source_type: str = "csv",
    page: int | None = None,
    section: str = "Unknown",
) -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=chunk_id,
        paper_id="synthetic",
        source_file=source_file,
        source_type=source_type,  # type: ignore[arg-type]
        page=page,
        section=section,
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


def _table_check(label: str = "Table 1", data_used: str = "data/table_1.csv") -> QuantitativeCheck:
    return QuantitativeCheck(
        claim_or_metric=f"Allele frequency sums in {label}",
        data_used=data_used,
        procedure="Simplex sum of allele frequencies per group",
        recomputed_result="1.000",
        published_result="1.000",
        difference="Within rounding error",
        conclusion="verified",
        status="verified",
        category="structural",
        associated_table_or_figure=label,
    )


CSV_TEXT = (
    "allele,familial_frequency,familial_chromosomes,control_frequency,control_chromosomes\n"
    "E2,0.04,166,0.10,182\n"
    "E3,0.44,166,0.73,182\n"
    "E4,0.52,166,0.16,182"
)
PDF_TEXT = (
    "Table 1.\n"
    "APOE alleles of 83 patients in 30 families with familial\n"
    "Alzheimer disease (FAD)\n"
    "Controls\nAllele\nFAD\nThis work*\nRef. 20"
)


def test_adds_verified_claim_with_literal_table_and_caption_citations():
    table = _chunk("p::data/table_1.csv::L1-4", "data/table_1.csv", CSV_TEXT)
    caption = _chunk("p::paper.pdf::p4::c1", "paper.pdf", PDF_TEXT, "pdf", page=4, section="Discussion")
    dossier = _dossier()
    dossier.data_and_code_check.quantitative_checks = [_table_check()]

    add_main_table_claims(dossier, [table, caption])

    assert len(dossier.evidence_check) == 1
    claim = dossier.evidence_check[0]
    assert claim.verdict == "Verified"
    assert claim.scientific_status == "SUPPORTED"
    assert "83 patients from 30 families" in claim.claim_text
    assert "E4 0.52" in claim.claim_text
    assert "n = 166 chromosomes" in claim.claim_text
    assert {citation.chunk_id for citation in claim.citations} == {table.chunk_id, caption.chunk_id}
    assert all(citation.verified for citation in claim.citations)
    assert dossier.main_claims == [claim.claim_text]


def test_does_not_duplicate_a_table_already_cited_by_a_claim():
    table = _chunk("p::data/table_1.csv::L1-4", "data/table_1.csv", CSV_TEXT)
    existing = ClaimCheck(
        claim_id="C1",
        claim_number=1,
        claim_text="E4 frequency was 0.52 in familial cases.",
        verdict="Verified",
        rationale="literal",
        citations=[
            Citation(
                chunk_id=table.chunk_id,
                source_file=table.source_file,
                location="data/table_1.csv:L1-L4",
                evidence_quote="E4,0.52,166,0.16,182",
                verified=True,
            )
        ],
    )
    dossier = _dossier([existing])

    add_main_table_claims(dossier, [table])

    assert len(dossier.evidence_check) == 1


def test_does_not_duplicate_when_the_caption_chunk_is_already_cited():
    table = _chunk("p::data/table_1.csv::L1-4", "data/table_1.csv", CSV_TEXT)
    caption = _chunk("p::paper.pdf::p4::c1", "paper.pdf", PDF_TEXT, "pdf", page=4, section="Discussion")
    existing = ClaimCheck(
        claim_id="C1",
        claim_number=1,
        claim_text="The paper reports 83 patients from 30 families.",
        verdict="Verified",
        rationale="literal",
        citations=[
            Citation(
                chunk_id=caption.chunk_id,
                source_file=caption.source_file,
                location="PDF p. 4, Discussion",
                evidence_quote="Table 1.\nAPOE alleles of 83 patients in 30 families with familial",
                verified=True,
            )
        ],
    )
    dossier = _dossier([existing])
    dossier.data_and_code_check.quantitative_checks = [_table_check()]

    add_main_table_claims(dossier, [table, caption])

    assert len(dossier.evidence_check) == 1


def test_unrelated_quote_from_caption_chunk_does_not_hide_a_table_claim():
    table = _chunk("p::data/table_1.csv::L1-4", "data/table_1.csv", CSV_TEXT)
    caption_and_discussion = _chunk(
        "p::paper.pdf::p4::c1",
        "paper.pdf",
        PDF_TEXT + "\nApoE is found in senile plaques and neurofibrillary tangles.",
        "pdf",
        page=4,
        section="Discussion",
    )
    existing = ClaimCheck(
        claim_id="C1",
        claim_number=1,
        claim_text="ApoE is localized in senile plaques and neurofibrillary tangles.",
        verdict="Verified",
        rationale="literal",
        citations=[
            Citation(
                chunk_id=caption_and_discussion.chunk_id,
                source_file=caption_and_discussion.source_file,
                location="PDF p. 4, Discussion",
                evidence_quote="ApoE is found in senile plaques and neurofibrillary tangles.",
                verified=True,
            )
        ],
    )
    dossier = _dossier([existing])
    dossier.data_and_code_check.quantitative_checks = [_table_check()]

    add_main_table_claims(dossier, [table, caption_and_discussion])

    assert len(dossier.evidence_check) == 2
    assert any("Table 1" in claim.claim_text for claim in dossier.evidence_check)


def test_skips_checks_that_are_not_verified_or_have_no_table_label():
    table = _chunk("p::data/table_1.csv::L1-4", "data/table_1.csv", CSV_TEXT)
    not_verified = _table_check()
    not_verified.status = "discrepancy"
    dossier = _dossier()

    add_main_table_claims(dossier, [table])
    assert dossier.evidence_check == []

    dossier.data_and_code_check.quantitative_checks = [not_verified]
    add_main_table_claims(dossier, [table])
    assert dossier.evidence_check == []

    unlabeled = _table_check(label="")
    unlabeled.claim_or_metric = "Allele frequency sums"
    dossier.data_and_code_check.quantitative_checks = [unlabeled]
    add_main_table_claims(dossier, [table])
    assert dossier.evidence_check == []


def test_falls_back_to_literal_cells_without_frequency_pairs():
    table = _chunk("p::data/results.csv::L1-3", "data/results.csv", "group,value\nA,1\nB,2")
    check = _table_check(label="Table 2", data_used="data/results.csv")
    dossier = _dossier()
    dossier.data_and_code_check.quantitative_checks = [check]

    add_main_table_claims(dossier, [table])

    assert len(dossier.evidence_check) == 1
    claim = dossier.evidence_check[0]
    assert "Table 2 reports group, value" in claim.claim_text
    assert "A, 1; B, 2" in claim.claim_text
    assert all(citation.verified for citation in claim.citations)


def test_is_idempotent():
    table = _chunk("p::data/table_1.csv::L1-4", "data/table_1.csv", CSV_TEXT)
    dossier = _dossier()
    dossier.data_and_code_check.quantitative_checks = [_table_check()]

    add_main_table_claims(dossier, [table])
    add_main_table_claims(dossier, [table])

    assert len(dossier.evidence_check) == 1
