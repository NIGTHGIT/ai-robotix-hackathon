"""Precision guards: summary magnitudes, OCR snapping, CSV relevance, truncation."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from models import Citation, ClaimCheck, DataCodeCheck, EvidenceChunk, ReportingGaps, ReviewDossier
from precision import validate_dossier_consistency
from validate_outputs import validate_dossier
from verifier import (
    _expand_truncated_quote,
    _snap_ocr_quote,
    verify_dossier_grounding,
    verify_quote_relevance,
)


def _chunk(text: str, *, chunk_id: str = "p1::paper.pdf::p1::c0", source_type: str = "pdf", page: int | None = 1, section: str = "Results", line_start: int | None = None, line_end: int | None = None) -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=chunk_id,
        paper_id="p1",
        source_file="paper.pdf",
        source_type=source_type,  # type: ignore[arg-type]
        page=page if source_type == "pdf" else None,
        section=section,
        char_start=0,
        char_end=len(text),
        line_start=line_start,
        line_end=line_end,
        text=text,
    )


def _dossier(**overrides) -> ReviewDossier:
    base = dict(
        paper_id="p1",
        summary="s",
        main_claims=["c"],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="Base.",
    )
    base.update(overrides)
    return ReviewDossier(**base)


def _claim_with_quote(quote: str, *, claim_text: str = "Claim text.") -> ClaimCheck:
    return ClaimCheck(
        claim_number=1,
        claim_text=claim_text,
        verdict="Verified",
        scientific_status="SUPPORTED",
        rationale="r",
        citations=[
            Citation(
                chunk_id="p1::paper.pdf::p1::c0",
                source_file="paper.pdf",
                location="PDF p. 1, Results",
                evidence_quote=quote,
                verified=True,
            )
        ],
    )


def test_specificity_and_false_positive_rate_are_complementary():
    dossier = _dossier(
        summary="Specificity was greater than 99%.",
        evidence_check=[_claim_with_quote("7 of 812 healthy controls scored positive")],
    )
    validate_dossier_consistency(dossier)
    assert not [ic for ic in dossier.internal_contradictions if ic.severity == "high"]
    assert not [ic for ic in dossier.internal_contradictions if ic.discrepancy_type == "summary_percentage_denominator_mismatch"]


def test_global_frequency_is_not_compared_with_subgroup():
    dossier = _dossier(
        summary="12% of patients had the mutation.",
        evidence_check=[
            _claim_with_quote("5 of 6 secondary GBM patients had the mutation (83.3%)")
        ],
    )
    validate_dossier_consistency(dossier)
    assert not [ic for ic in dossier.internal_contradictions if ic.severity == "high"]


def test_summary_figure_found_elsewhere_is_not_a_contradiction():
    chunks = [_chunk("We analyzed 20,661 genes across all samples.")]
    dossier = _dossier(summary="The analysis covered 20,661 genes.")
    validate_dossier_consistency(dossier, chunks)
    assert dossier.internal_contradictions == []


def test_same_statistic_with_different_value_is_flagged():
    dossier = _dossier(
        summary="Sensitivity was 70%.",
        evidence_check=[_claim_with_quote("Sensitivity was 55% in the validation cohort")],
    )
    validate_dossier_consistency(dossier)
    flagged = [ic for ic in dossier.internal_contradictions if ic.discrepancy_type == "summary_value_not_in_evidence"]
    assert flagged
    assert flagged[0].severity in {"low", "medium", "high"}


def test_validator_rejects_major_without_confirmed_high_driver(tmp_path: Path):
    dossier = _dossier(recommendation="Major revision", recommendation_rationale="Base.")
    problems = validate_dossier(dossier, tmp_path)
    assert any("without a confirmed high-severity driver" in problem for problem in problems)

    well_supported = _dossier(
        recommendation="Major revision",
        recommendation_rationale="The study is well supported by the evidence.",
    )
    problems = validate_dossier(well_supported, tmp_path)
    assert any("well supported" in problem for problem in problems)


def test_ocr_snap_requires_number_and_uniqueness_guards():
    chunk = _chunk(
        "Apolipoprotein E is immunochemically local-\nized to the senile plaques, vascular amyloid, "
        "and neuroflbril-\nlary tangles of Alzheimer diwase."
    )
    quote = (
        "Apolipoprotein E is immunochemically localized to the senile plaques, vascular amyloid, "
        "and neurofibrillary tangles of Alzheimer disease."
    )
    snapped = _snap_ocr_quote(quote, {chunk.chunk_id: chunk})
    assert snapped is not None
    assert snapped[0].chunk_id == chunk.chunk_id
    assert "local-" in snapped[1]

    # A differing figure forbids the snap.
    numbered = _chunk("local- ized findings with P = 0.01 in the cohort of cases", chunk_id="p1::paper.pdf::p1::c1")
    assert _snap_ocr_quote("localized findings with P = 0.05 in the cohort of cases", {numbered.chunk_id: numbered}) is None

    # Two equally similar locations are ambiguous.
    twin_a = _chunk("local- ized findings in the cohort", chunk_id="p1::paper.pdf::p1::c2")
    twin_b = _chunk("local- ized findings in the cohort", chunk_id="p1::paper.pdf::p2::c0")
    assert _snap_ocr_quote("localized findings in the cohort", {twin_a.chunk_id: twin_a, twin_b.chunk_id: twin_b}) is None


def test_csv_row_with_figures_is_relevant():
    row = '"Affected people, one from each family",30,0.50,0.06'
    assert verify_quote_relevance("APOE-e4 frequency in affected patients is 0.50 ± 0.06.", row) == "located_relevant"


def test_csv_row_citation_grounds_with_real_line_numbers():
    row = "sex,n,pct\nmale,120,50.2\nfemale,119,49.8"
    chunk = _chunk(row, source_type="csv", page=None, section="table.csv", line_start=1, line_end=3)
    chunk.source_file = "data/table.csv"
    citation = Citation(
        chunk_id=chunk.chunk_id,
        source_file="data/table.csv",
        location="data/table.csv:L3",
        evidence_quote="female,119,49.8",
        line_start=3,
        line_end=3,
    )
    dossier = _dossier(
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Most participants were female (49.8%).",
                verdict="Verified",
                rationale="r",
                citations=[citation],
            )
        ]
    )
    verified, _ = verify_dossier_grounding(dossier, {chunk.chunk_id: chunk})
    kept = verified.evidence_check[0].citations
    assert len(kept) == 1
    assert kept[0].line_start == 3


def test_truncated_quote_is_extended_to_the_sentence():
    chunk = _chunk("The mortality rate was 12.4% overall in the cohort. Next sentence.")
    expanded = _expand_truncated_quote("mortality rate was 12", chunk)
    assert expanded is not None
    assert "12.4%" in expanded
    assert _expand_truncated_quote("no such quote here", chunk) is None
