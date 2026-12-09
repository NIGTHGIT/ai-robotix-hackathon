"""Phase 15 regressions: grounding pipeline, unified counters, and verification levels."""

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
    SubClaimCheck,
)
from precision import (
    build_three_level_verification,
    deduplicate_author_questions,
    validate_dossier_consistency,
)
from reviewer import render_dossier_markdown
from stability import (
    claim_metrics_payload,
    compute_dossier_indicators,
    compute_grounding_stats,
    summarize_claim_outcomes,
)
from verifier import verify_dossier_grounding


def _chunk(
    text: str,
    *,
    chunk_id: str = "p1::paper.pdf::p1::c0",
    source_type: str = "pdf",
    page: int | None = 1,
    section: str = "Results",
    source_file: str = "paper.pdf",
    char_start: int | None = 0,
    char_end: int | None = None,
    line_start: int | None = None,
    line_end: int | None = None,
) -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=chunk_id,
        paper_id="p1",
        source_file=source_file,
        source_type=source_type,  # type: ignore[arg-type]
        page=page if source_type == "pdf" else None,
        section=section,
        char_start=char_start,
        char_end=char_end if char_end is not None else (char_start + len(text) if char_start is not None else None),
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
        recommendation_rationale="r",
    )
    base.update(overrides)
    return ReviewDossier(**base)


def _claim(number: int, text: str, citations: list[Citation], **kwargs) -> ClaimCheck:
    return ClaimCheck(
        claim_number=number,
        claim_text=text,
        verdict=kwargs.pop("verdict", "Verified"),
        rationale=kwargs.pop("rationale", "r"),
        citations=citations,
        **kwargs,
    )


def _citation(chunk: EvidenceChunk, quote: str, **kwargs) -> Citation:
    return Citation(
        chunk_id=chunk.chunk_id,
        source_file=chunk.source_file,
        location=kwargs.pop("location", f"PDF p. {chunk.page or 1}, {chunk.section}"),
        evidence_quote=quote,
        **kwargs,
    )


# 1. Recovered fragment that fails grounding: a condensed table row is not verbatim.


def test_condensed_table_row_is_rejected_but_exact_row_grounds():
    row = (
        "discriminatory capability c statistic 0.595 0.615 95% ci 0.560-0.630 "
        "0.579-0.652 p value for difference 0.11"
    )
    chunk = _chunk(row)
    condensed = _citation(chunk, "C statistic 0.595 0.615 P value for difference 0.11")
    exact = _citation(
        chunk,
        "c statistic 0.595 0.615 95% ci 0.560-0.630 0.579-0.652 p value for difference 0.11",
    )
    dossier = _dossier(
        evidence_check=[
            _claim(1, "The C statistic increased from 0.595 to 0.615 (p=0.11).", [condensed, exact])
        ]
    )

    verified, stats = verify_dossier_grounding(dossier, {chunk.chunk_id: chunk})
    check = verified.evidence_check[0]

    assert len(check.citations) == 1
    assert check.citations[0].evidence_quote.startswith("c statistic")
    rejected = [c for c in check.candidate_evidences if c.state == "REJECTED"]
    assert rejected and rejected[0].text_verified is False
    assert "no coincide literalmente" in rejected[0].rejection_reason
    assert stats["verified_citations"] == 1.0
    assert stats["total_citations"] == 2.0
    # The counters and the dashboard must share one denominator.
    indicators = compute_dossier_indicators(verified)
    grounding = compute_grounding_stats(verified)
    assert grounding["total_citations"] == indicators.total_references
    assert grounding["verified_citations"] == indicators.verified_references


# 2. Whitespace, symbol, and Unicode variations still match literally.


def test_quote_matching_folds_unicode_typography_without_fuzzy_matching():
    chunk = _chunk("The \ufb01brosis score was 42 % (P = 0.01) in the cohort.")
    for quote in (
        "The fibrosis score was 42% (p=0.01)",
        "The \ufb01brosis score was 42 % (P=.01)",
    ):
        dossier = _dossier(
            evidence_check=[_claim(1, "The fibrosis score was 42% (p=0.01).", [_citation(chunk, quote)])]
        )
        verified, _ = verify_dossier_grounding(dossier, {chunk.chunk_id: chunk})
        assert len(verified.evidence_check[0].citations) == 1, quote


# 3. Evidence spread across pages is grounded only from exact adjacent text.


def test_quote_spanning_two_pdf_pages_is_grounded_on_exact_text():
    page_one = _chunk("Patients with diabetes had higher", chunk_id="p1::paper.pdf::p1::c0", page=1)
    page_two = _chunk(
        "fasting glucose than controls in the cohort.",
        chunk_id="p1::paper.pdf::p2::c0",
        page=2,
        char_start=0,
    )
    citation = _citation(
        page_one,
        "had higher fasting glucose than controls",
        pdf_page=1,
    )
    dossier = _dossier(
        evidence_check=[
            _claim(1, "Fasting glucose was higher in diabetes cases.", [citation])
        ]
    )

    verified, _ = verify_dossier_grounding(
        dossier, {page_one.chunk_id: page_one, page_two.chunk_id: page_two}
    )
    kept = verified.evidence_check[0].citations

    assert len(kept) == 1
    assert kept[0].verified is True
    assert kept[0].pdf_page == 1
    assert "pp. 1-2" in kept[0].location


# 4. CSV header + data rows: quotes ground and real line numbers are recorded.


def test_csv_row_quote_grounds_and_records_line_numbers():
    text = "sex,n,pct\nmale,120,50.2\nfemale,119,49.8"
    chunk = _chunk(
        text,
        chunk_id="p1::data/table.csv::L1-3",
        source_type="csv",
        page=None,
        section="table.csv",
        source_file="data/table.csv",
        char_start=None,
        line_start=1,
        line_end=3,
    )
    citation = _citation(
        chunk,
        "female,119,49.8",
        location="data/table.csv:L3",
        line_start=3,
        line_end=3,
    )
    dossier = _dossier(
        evidence_check=[_claim(1, "Most participants were female (49.8%).", [citation])]
    )

    verified, _ = verify_dossier_grounding(dossier, {chunk.chunk_id: chunk})
    kept = verified.evidence_check[0].citations

    assert len(kept) == 1
    assert kept[0].verified is True
    assert kept[0].line_start == 3
    assert kept[0].line_end == 3


# 5. Composite claims: stable sub-claim IDs and independent evidence.


def test_subclaims_get_stable_ids_and_keep_independent_evidence():
    chunk = _chunk("Genotype score predicted incident diabetes (OR 1.12 per allele).")
    other = _chunk(
        "The C statistic was 0.534 without the score.",
        chunk_id="p1::paper.pdf::p2::c0",
        page=2,
    )
    dossier = _dossier(
        evidence_check=[
            ClaimCheck(
                claim_id="C1",
                claim_number=1,
                claim_text="Genotype score predicts diabetes and improves discrimination.",
                verdict="Verified",
                rationale="r",
                citations=[],
                subclaims=[
                    SubClaimCheck(
                        subclaim_id="",
                        text="Genotype score predicts incident diabetes.",
                        verdict="Verified",
                        rationale="s1",
                        citations=[_citation(chunk, "Genotype score predicted incident diabetes")],
                    ),
                    SubClaimCheck(
                        subclaim_id="",
                        text="The C statistic improved with the score.",
                        verdict="Verified",
                        rationale="s2",
                        citations=[_citation(other, "invented improvement quote")],
                    ),
                ],
            )
        ]
    )

    verified, _ = verify_dossier_grounding(
        dossier, {chunk.chunk_id: chunk, other.chunk_id: other}
    )
    check = verified.evidence_check[0]
    ids = [sub.subclaim_id for sub in check.subclaims]

    assert all(ids) and len(set(ids)) == 2
    assert all(sub_id.startswith("C1-") for sub_id in ids)
    assert len(check.subclaims[0].citations) == 1
    assert check.subclaims[1].citations == []
    assert check.subclaims[1].verdict == "Cannot be assessed"
    assert check.verdict == "Cannot be assessed"

    verify_dossier_grounding(verified, {chunk.chunk_id: chunk, other.chunk_id: other})
    assert [sub.subclaim_id for sub in check.subclaims] == ids


# 6. Verdicts that depend on several pieces of evidence stay explicit.


def test_partial_citation_verification_is_recorded():
    chunk = _chunk("The hazard ratio was 1.42 (95% CI 1.10-1.83).")
    dossier = _dossier(
        evidence_check=[
            _claim(
                1,
                "The hazard ratio was 1.42.",
                [
                    _citation(chunk, "hazard ratio was 1.42"),
                    _citation(chunk, "hazard ratio was 2.00"),
                ],
            )
        ]
    )

    verified, _ = verify_dossier_grounding(dossier, {chunk.chunk_id: chunk})
    check = verified.evidence_check[0]

    assert len(check.citations) == 1
    assert check.citation_verification_status == "partial"
    # The final rationale is substantive and never contradicts the verdict.
    assert check.rationale.strip()
    assert "downgraded" not in check.rationale.lower()
    assert check.verdict in {"Verified", "Cannot be assessed"}


# 7. Counters, indicators, Markdown, and JSON tell the same story.


def test_claim_counters_partition_and_exports_match():
    checks = [
        ClaimCheck(claim_number=1, claim_text="claim a", verdict="Verified", scientific_status="SUPPORTED", rationale="r"),
        ClaimCheck(claim_number=2, claim_text="claim b", verdict="Cannot be assessed", scientific_status="PARTIALLY_SUPPORTED", rationale="r"),
        ClaimCheck(claim_number=3, claim_text="claim c", verdict="Cannot be assessed", scientific_status="NOT_ASSESSABLE", rationale="r"),
        ClaimCheck(claim_number=4, claim_text="claim d", verdict="Contradicted", scientific_status="CONTRADICTED", rationale="r"),
    ]
    dossier = _dossier(evidence_check=checks)

    outcome = summarize_claim_outcomes(checks)
    payload = claim_metrics_payload(outcome)
    assert payload["total"] == 4
    assert sum(payload["verdicts"].values()) == payload["total"]  # type: ignore[union-attr]
    assert sum(payload["scientific_status"].values()) == payload["total"]  # type: ignore[union-attr]
    assert payload["verified"] + payload["contradicted"] + payload["cannot_be_assessed"] == payload["total"]

    indicators = compute_dossier_indicators(dossier)
    assert indicators.supported_claims == 1
    assert indicators.partially_supported_claims == 1
    assert indicators.contradicted_claims == 1
    assert indicators.not_assessable_claims == 1
    assert (
        indicators.supported_claims
        + indicators.partially_supported_claims
        + indicators.contradicted_claims
        + indicators.insufficient_evidence_claims
        + indicators.not_assessable_claims
        == indicators.total_claims
    )

    markdown = render_dossier_markdown(dossier)
    exported = dossier.model_dump()
    for check, raw in zip(checks, exported["evidence_check"]):
        assert check.verdict in markdown
        assert raw["verdict"] == check.verdict


# 8. Reproduction levels require execution evidence, not a methodology sentence.


def test_recalculation_level_requires_structured_execution_record():
    from models import ExecutionRecord

    record = ExecutionRecord(
        execution_id="EX-test000001",
        source_file="data/table.csv",
        input_hash="abc123",
        operation="chi2_contingency_2xn",
        parameters={"column": "n"},
        output={"total": 255},
        execution_timestamp="2026-12-08T00:00:00+00:00",
        software_version="test",
        execution_status="success",
        limitations="aggregate only",
    )

    def levels_for(execution_id: str | None, records: list) -> dict:
        dossier = _dossier(
            data_and_code_check=DataCodeCheck(
                quantitative_checks=[
                    QuantitativeCheck(
                        claim_or_metric="group total",
                        data_used="data/table.csv",
                        procedure="sum cases by group",
                        calculation_method="sum(cases)",
                        recomputed_result="255",
                        published_result="255",
                        difference="0",
                        conclusion="verified",
                        status="verified",
                        category="quantitative",
                        execution_id=execution_id,
                    )
                ],
                execution_records=records,
            )
        )
        build_three_level_verification(dossier, {})
        return {level.level: level for level in dossier.verification_levels}

    traced = levels_for("EX-test000001", [record])
    assert traced["independent_recalculation"].performed is True
    assert traced["independent_recalculation"].status == "verified"
    assert "EX-test000001" in traced["independent_recalculation"].provenance
    assert traced["computational_reproduction"].performed is False

    untraced = levels_for(None, [record])
    assert untraced["independent_recalculation"].performed is False
    assert untraced["independent_recalculation"].status == "not_performed"
    assert untraced["computational_reproduction"].performed is False
    assert untraced["computational_reproduction"].status == "not_reproducible"

    missing = levels_for("EX-doesnotexist", [record])
    assert missing["independent_recalculation"].performed is False


# 9. Author questions: semantic duplicates merge, distinct numbers stay.


def test_author_questions_are_deduplicated_semantically():
    questions = [
        "What is the sample size of the analyzed cohort?",
        "What is the sample size used in the analyzed cohort?",
        "Why does the net reclassification improvement differ (4.1% vs 2.6%)?",
        "Why is the net reclassification improvement 2.60 with P=0.22?",
    ]

    kept, merged = deduplicate_author_questions(questions)

    assert len(kept) == 3
    assert len(merged) == 1
    assert any("4.1" in question for question in kept)
    assert any("2.60" in question for question in kept)


# 10. Summary values are audited against evidence, never silently replaced.


def test_summary_audit_records_value_mismatch_without_rewriting_summary():
    summary = "The intervention reduced risk by 40%."
    quote = "Risk reduction was 22% in the intervention arm (p=0.03)."
    dossier = _dossier(
        summary=summary,
        evidence_check=[
            _claim(
                1,
                "The intervention reduced risk.",
                [_citation(_chunk(quote), quote, verified=True)],
                scientific_status="SUPPORTED",
            )
        ],
    )

    validate_dossier_consistency(dossier)

    assert dossier.summary == summary
    types = [ic.discrepancy_type for ic in dossier.internal_contradictions]
    assert "summary_value_not_in_evidence" in types


def test_summary_audit_flags_clinical_importance_from_non_significant_evidence():
    quote = "The difference was not significant (P = 0.49)."
    dossier = _dossier(
        summary="The biomarker showed a clinically important benefit.",
        evidence_check=[
            _claim(
                1,
                "The biomarker improves prediction.",
                [_citation(_chunk(quote), quote, verified=True)],
                scientific_status="PARTIALLY_SUPPORTED",
                verdict="Cannot be assessed",
            )
        ],
    )

    validate_dossier_consistency(dossier)

    types = [ic.discrepancy_type for ic in dossier.internal_contradictions]
    assert "clinical_importance_from_statistical_evidence" in types
