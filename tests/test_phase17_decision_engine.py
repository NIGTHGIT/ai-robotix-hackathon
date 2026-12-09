"""Phase 17 regressions: decision policies, findings, recovery, and canonical metrics."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from decision import (
    aggregate_claim_verdict,
    classify_metric_comparison,
    classify_quantitative_check,
    classify_reference,
    summarize_quantitative_outcomes,
)
from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    Finding,
    MetricComparison,
    MetricSpec,
    QuantitativeCheck,
    ReportingGaps,
    ReviewDossier,
    SampleSizeInvestigation,
    SubClaimCheck,
)
from precision import (
    _is_rounding_difference,
    build_three_level_verification,
    classify_findings,
    classify_sample_discrepancies,
    deduplicate_author_questions,
    refine_editorial_recommendation_and_questions,
    run_pre_publication_validator,
)
from reviewer import render_dossier_markdown
from stability import compute_dossier_indicators, deduplicate_semantic_claims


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


def _composite(verdicts: list[str], main: str = "Verified") -> ClaimCheck:
    return ClaimCheck(
        claim_id="C1",
        claim_number=1,
        claim_text="Composite claim.",
        verdict=main,  # type: ignore[arg-type]
        rationale="r",
        subclaims=[
            SubClaimCheck(subclaim_id=f"1{idx}", text=f"part {idx}", verdict=v, rationale="r")  # type: ignore[arg-type]
            for idx, v in enumerate(verdicts)
        ],
    )


def _comparison(comparability: str, status: str) -> MetricComparison:
    return MetricComparison(
        comparison_id="MC-1",
        published=MetricSpec(metric_name="C statistic", value="0.581", unit="ratio"),
        recomputed=MetricSpec(metric_name="C statistic", value="0.534", unit="ratio"),
        comparability=comparability,  # type: ignore[arg-type]
        comparability_reason="Misma métrica y denominador." if comparability == "equivalent" else "Denominador no documentado.",
        status=status,  # type: ignore[arg-type]
        explanation="Valores distintos.",
    )


# 1-2. Composite policy.


def test_composite_claim_cannot_be_verified_with_pending_subclaim():
    verdict, status, note = aggregate_claim_verdict(_composite(["Verified", "Cannot be assessed"]))
    assert verdict == "Cannot be assessed"
    assert status == "PARTIALLY_SUPPORTED"
    assert "subafirmaciones" in note

    verdict, status, _ = aggregate_claim_verdict(_composite(["Cannot be assessed", "Cannot be assessed"]))
    assert verdict == "Cannot be assessed"
    assert status == "INSUFFICIENT_EVIDENCE"

    verdict, status, _ = aggregate_claim_verdict(_composite(["Verified", "Verified"]))
    assert (verdict, status) == ("Verified", "SUPPORTED")

    verdict, status, _ = aggregate_claim_verdict(_composite(["Verified", "Contradicted"]))
    assert (verdict, status) == ("Contradicted", "CONTRADICTED")


def test_guard_and_contradicted_claims_are_never_upgraded():
    guarded = _composite(["Verified", "Verified"], main="Cannot be assessed")
    guarded.non_significant_guard_triggered = True
    assert aggregate_claim_verdict(guarded)[0] == "Cannot be assessed"

    contradicted = _composite(["Verified", "Verified"], main="Contradicted")
    assert aggregate_claim_verdict(contradicted)[0] == "Contradicted"


# 3-4. Equivalent vs merely similar claims.


def test_equivalent_claims_share_evidence_and_similar_claims_stay_independent():
    citation = Citation(chunk_id="p::p1::c0", source_file="paper.pdf", location="p1", evidence_quote="q", verified=True)
    dossier = _dossier(
        evidence_check=[
            ClaimCheck(claim_number=1, claim_text="The C statistic was 0.581 with the genotype score.", verdict="Verified", rationale="r", citations=[citation]),
            ClaimCheck(claim_number=2, claim_text="With the genotype score, the C statistic was 0.581.", verdict="Verified", rationale="r"),
            ClaimCheck(claim_number=3, claim_text="The C statistic was 0.534 without the genotype score.", verdict="Cannot be assessed", rationale="r"),
        ]
    )
    deduplicate_semantic_claims(dossier)
    assert len(dossier.evidence_check) == 2
    merged = next(c for c in dossier.evidence_check if "0.581" in c.claim_text)
    assert any(c.evidence_quote == "q" for c in merged.citations)
    assert any("0.534" in c.claim_text for c in dossier.evidence_check)


# 5-6. Quantitative classification.


def test_not_comparable_comparison_is_never_a_confirmed_discrepancy():
    comparison = _comparison("not_equivalent", "discrepancy")
    outcome, _ = classify_metric_comparison(comparison)
    assert outcome == "not_comparable"

    dossier = _dossier(metric_comparisons=[comparison])
    classify_findings(dossier)
    assert not [f for f in dossier.findings if f.finding_type == "confirmed_error"]


def test_unknown_denominator_is_insufficient_information_not_confirmed():
    comparison = _comparison("uncertain", "discrepancy")
    outcome, reason = classify_metric_comparison(comparison)
    assert outcome == "insufficient_information"
    assert "equivalencia" in reason.lower() or "denominador" in reason.lower() or "métrica" in reason.lower()


def test_confirmed_arithmetic_discrepancy_with_equivalent_metric():
    comparison = _comparison("equivalent", "discrepancy")
    outcome, _ = classify_metric_comparison(comparison)
    assert outcome == "confirmed_discrepancy"

    dossier = _dossier(metric_comparisons=[comparison])
    classify_findings(dossier)
    confirmed = [f for f in dossier.findings if f.finding_type == "confirmed_error"]
    assert len(confirmed) == 1


def test_quantitative_outcomes_keep_every_category():
    counts = summarize_quantitative_outcomes(
        ["consistent", "confirmed_discrepancy", "not_comparable", "not_comparable"]
    )
    assert counts["not_comparable"] == 2
    assert counts["consistent"] == 1
    assert counts["execution_error"] == 0


# 7. Different analytical populations are explained, not errors.


def test_different_populations_are_clarified_and_control_passes():
    dossier = _dossier(
        sample_size_investigations=[
            SampleSizeInvestigation(population="Included", sample_size="2377", location="p1", analysis_use="Baseline genotyped", assessment="different_populations"),
            SampleSizeInvestigation(population="Analyzed", sample_size="2434", location="Table 1", analysis_use="Full follow-up pool", assessment="different_populations"),
        ]
    )
    classify_sample_discrepancies(dossier)
    assert dossier.sample_discrepancies[0].classification == "clarified"
    build_three_level_verification(dossier, {})
    level2 = {level.level: level for level in dossier.verification_levels}["quantitative_consistency"]
    control = {c.control_id: c for c in level2.controls}["L2-N"]
    assert control.applicability == "applicable"
    assert control.status == "passed"


# 8. Rounding is not an arithmetic error.


def test_rounding_difference_is_recognized():
    assert _is_rounding_difference("0.581", "0.58") is True
    assert _is_rounding_difference("0.581", "0.534") is False


# 10-11. Findings: duplicates merge, related stay independent.


def _finding(finding_type: str, statement: str, *, severity: str = "medium", source: str = "", quote: str = "") -> Finding:
    return Finding(
        finding_type=finding_type,  # type: ignore[arg-type]
        statement=statement,
        severity=severity,  # type: ignore[arg-type]
        confidence="High",
        evidence_source=source,
        citations=[Citation(chunk_id="p::p1::c0", source_file="paper.pdf", location="p1", evidence_quote=quote, verified=True)] if quote else [],
    )


def test_duplicate_findings_merge_without_losing_evidence():
    dossier = _dossier(
        findings=[
            _finding("confirmed_error", "C statistic mismatch: 0.581 vs 0.534.", source="table_3", quote="0.581"),
            _finding("confirmed_error", "C statistic mismatch 0.581 vs 0.534", source="table_3", quote="0.534"),
        ]
    )
    classify_findings(dossier)
    assert len(dossier.findings) == 1
    merged = dossier.findings[0]
    assert len(merged.citations) == 2
    assert merged.merged_finding_ids or len(merged.citations) == 2


def test_related_findings_with_different_numbers_stay_independent():
    dossier = _dossier(
        findings=[
            _finding("apparent_discrepancy", "Sample size differs: 2377 analyzed participants."),
            _finding("apparent_discrepancy", "Sample size differs: 2434 analyzed participants."),
        ]
    )
    classify_findings(dossier)
    assert len(dossier.findings) == 2
    ids = {f.finding_id for f in dossier.findings}
    assert all(ids & set(f.related_finding_ids) for f in dossier.findings)
    assert all(f.resolution_status == "related" for f in dossier.findings)


# 12. Redundant author questions.


def test_redundant_author_questions_are_deduplicated():
    kept, merged = deduplicate_author_questions(
        [
            "What is the sample size of the analyzed cohort?",
            "What is the sample size used in the analyzed cohort?",
            "Why is the net reclassification improvement 4.1%?",
            "Why is the net reclassification improvement 2.60%?",
        ]
    )
    assert len(merged) == 1
    assert len(kept) == 3
    assert any("4.1" in q for q in kept)
    assert any("2.60" in q for q in kept)


# 13-14. Recommendation explanation references real findings with real severities.


def _recommendation_dossier() -> ReviewDossier:
    finding = _finding("confirmed_error", "Confirmed arithmetic mismatch 12 vs 15.", severity="high")
    finding.finding_id = "F-test0001"
    return _dossier(
        findings=[finding],
        evidence_check=[
            ClaimCheck(claim_number=1, claim_text="c", verdict="Verified", scientific_status="SUPPORTED", rationale="r")
        ],
        audit_limitations=["No individual-level data available."],
    )


def test_recommendation_explanation_references_existing_findings():
    dossier = _recommendation_dossier()
    refine_editorial_recommendation_and_questions(dossier)
    explanation = dossier.recommendation_explanation
    assert explanation is not None
    finding_ids = {f.finding_id for f in dossier.findings}
    referenced = {d.reference for d in explanation.drivers if d.kind == "finding"}
    assert referenced <= finding_ids
    assert explanation.excluded  # audit limitations are listed but not counted as defects
    assert all(d.severity == "high" for d in explanation.drivers if d.reference == "F-test0001")


def test_missing_or_mismatched_recommendation_drivers_are_blocked():
    dossier = _recommendation_dossier()
    refine_editorial_recommendation_and_questions(dossier)
    explanation = dossier.recommendation_explanation
    assert explanation is not None

    explanation.drivers[0].reference = "F-does-not-exist"
    run_pre_publication_validator(dossier, [], {})
    checks = {c.check_id: c for c in dossier.pre_publication_report.checks}
    assert checks["PP-11"].passed is False

    explanation.drivers[0].reference = "F-test0001"
    explanation.drivers[0].severity = "low"  # registered severity is high
    run_pre_publication_validator(dossier, [], {})
    checks = {c.check_id: c for c in dossier.pre_publication_report.checks}
    assert checks["PP-12"].passed is False


# 15-16. Recovery separation and valid sub-claim recovery.


def test_recovery_keeps_candidates_separate_and_consolidates_attempts():
    from models import EvidenceRecovery

    dossier = _dossier(
        evidence_recovery=[
            EvidenceRecovery(claim_id="C1", outcome="insufficient_evidence", searched_scope=["paper.pdf"], candidates_found=2, candidates_discarded=2),
            EvidenceRecovery(claim_id="C1", outcome="no_evidence", searched_scope=["table_1.csv"], attempts=[{"stage": "retry", "outcome": "no_evidence"}]),
        ]
    )
    from precision import consolidate_recovery_registry

    consolidate_recovery_registry(dossier)
    assert len(dossier.evidence_recovery) == 1
    record = dossier.evidence_recovery[0]
    assert set(record.searched_scope) == {"paper.pdf", "table_1.csv"}
    assert record.candidates_found == 2
    assert record.attempts


# 17. Markdown/JSON/dashboard derive from one structure.


def test_markdown_json_and_dashboard_counts_match():
    checks = [
        ClaimCheck(claim_number=1, claim_text="a", verdict="Verified", scientific_status="SUPPORTED", rationale="r"),
        ClaimCheck(claim_number=2, claim_text="b", verdict="Cannot be assessed", scientific_status="PARTIALLY_SUPPORTED", rationale="r"),
        ClaimCheck(claim_number=3, claim_text="c", verdict="Cannot be assessed", scientific_status="NOT_ASSESSABLE", rationale="r"),
    ]
    dossier = _dossier(evidence_check=checks)
    indicators = compute_dossier_indicators(dossier)
    markdown = render_dossier_markdown(dossier)
    exported = dossier.model_dump()

    assert indicators.total_claims == 3
    assert (
        indicators.supported_claims
        + indicators.partially_supported_claims
        + indicators.contradicted_claims
        + indicators.insufficient_evidence_claims
        + indicators.not_assessable_claims
        == indicators.total_claims
    )
    for check, raw in zip(checks, exported["evidence_check"]):
        assert check.verdict in markdown
        assert raw["verdict"] == check.verdict
    reference = classify_reference(Citation(chunk_id="x", source_file="f", location="l", evidence_quote="q", text_exists=True, claim_relevant=True, claim_supported=True))
    assert reference == {"located": True, "literal_match": True, "grounded": True, "direct_support": True}


def test_generated_outputs_pass_invariant_validator(tmp_path: Path):
    from eval_center import _make_pdf
    from main import run_pipeline
    from validate_outputs import validate_output_dir

    collection = tmp_path / "collection"
    paper = collection / "p1"
    paper.mkdir(parents=True)
    _make_pdf(paper / "paper.pdf", ["The cohort included 50 participants. Mortality was 10%."])
    (paper / "README.md").write_text("A small study with 50 participants.", encoding="utf-8")

    out = tmp_path / "out"
    run_pipeline(collection, out, dry_run=True)
    results = validate_output_dir(out)

    assert results
    assert all(not problems for problems in results.values()), results
