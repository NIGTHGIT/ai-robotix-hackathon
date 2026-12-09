"""Deterministic audit of a declared Z from two estimates with reported SEs.

A paper may report ``0.50 +/- 0.06`` and ``0.16 +/- 0.03`` with a published Z
but no denominator. The engine recomputes ``Z = (a-b)/sqrt(se_a^2+se_b^2)``
without inventing a count, and never calls a mismatch a confirmed error when
the variance method is undeclared.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dispatch import dispatch_reported_statistics, dispatch_text
from models import Citation, DataCodeCheck, ExecutionRecord, QuantitativeCheck, ReportingGaps, ReviewDossier
from recompute import difference_from_reported_se

ROOT = Path(__file__).resolve().parents[1]
PAPER_03 = ROOT / "data" / "AI_Robotix_Hackathon_Papers" / "03_Strittmatter_1993_APOE_Alzheimers"

HARD_WRAPPED = (
    "controls showed that the frequency of the APOE-e4 allele in\n"
    "the 30 patients (0.50 ± 0.06) differed significantly from the\n"
    "frequency found in the 91 controls (0.16 ± 0.03; Z = 2.44, P\n"
    "= 0.014)."
)


def _dossier(**overrides) -> ReviewDossier:
    base = dict(
        paper_id="se-check",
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


def test_recompute_uses_reported_standard_errors():
    result = difference_from_reported_se(
        0.50, 0.06, 0.16, 0.03, published_statistic=2.44, published_p=0.014
    )
    assert result["status"] == "discrepancy"
    assert round(result["z"], 2) == 5.07
    assert abs(result["p_two_sided"] - 4.0e-07) < 1e-7
    assert result["agrees"] is False


def test_recompute_accepts_a_matching_statistic():
    result = difference_from_reported_se(0.50, 0.06, 0.16, 0.03, published_statistic=5.07)
    assert result["status"] == "consistent"
    assert result["agrees"] is True


def test_text_rule_recovers_a_hard_wrapped_statement():
    outcomes = dispatch_text(HARD_WRAPPED, source="paper.pdf PDF p. 3")
    assert len(outcomes) == 1
    outcome = outcomes[0]
    assert outcome.rule_id == "REC-02+SE"
    assert outcome.status == "discrepancy"
    assert "Z_from_reported_SE=5.07" in outcome.check["recomputed_result"]
    assert "Z=2.44" in outcome.check["published_result"]
    # Undeclared variance method: a real mismatch, never a confirmed error.
    assert outcome.check["status"] == "discrepancy"
    assert outcome.check["comparability"] == "not_equivalent"
    assert outcome.execution and outcome.execution["operation"] == "difference_from_reported_se"
    assert "5.07" in outcome.question


def test_text_rule_accepts_ocr_plus_minus_as_t():
    text = "Frequency was 0.50 t 0.06 in cases and 0.16 ± 0.03 in controls (Z = 2.44, P = 0.014)."
    outcomes = dispatch_text(text, source="paper.pdf PDF p. 1")
    assert len(outcomes) == 1
    assert "Z_from_reported_SE=5.07" in outcomes[0].check["recomputed_result"]


def test_text_rule_ignores_estimates_without_a_published_statistic():
    text = "Frequency was 0.50 ± 0.06 in cases and 0.16 ± 0.03 in controls."
    assert dispatch_text(text, source="paper.pdf") == []


def test_text_rule_ignores_non_z_statistics():
    text = "Frequency was 0.50 ± 0.06 versus 0.16 ± 0.03 (chi-square = 12.5, P = 0.01)."
    assert dispatch_text(text, source="paper.pdf") == []


def test_text_rule_ignores_values_that_are_not_proportions():
    # Means above 1 cannot be frequencies; the rule must not treat a generic
    # mean +/- SD comparison as a proportion test.
    text = "Mean score was 25 ± 3 versus 16 ± 4 with a large effect (Z = 2.44)."
    assert dispatch_text(text, source="paper.pdf") == []


def test_hybrid_input_uses_standard_errors_without_denominators():
    item = {
        "statistic": "z",
        "published_value": 2.44,
        "published_p": 0.014,
        "frequencies": [0.50, 0.16],
        "standard_errors": [0.06, 0.03],
        "evidence_quote": "Z = 2.44, P = 0.014",
    }
    outcomes = dispatch_reported_statistics([item], source="paper.pdf PDF p. 3")
    assert len(outcomes) == 1
    assert "[literal:" in outcomes[0].check["published_result"]
    assert "Z_from_reported_SE=5.07" in outcomes[0].check["recomputed_result"]


def test_dispatched_check_yields_a_medium_finding_and_level3():
    from precision import build_three_level_verification, classify_findings

    outcome = dispatch_text(HARD_WRAPPED, source="paper.pdf PDF p. 3")[0]
    check = QuantitativeCheck.model_validate(outcome.check)
    record = ExecutionRecord.model_validate(outcome.execution)
    dossier = _dossier(
        data_and_code_check=DataCodeCheck(
            quantitative_checks=[check], execution_records=[record]
        )
    )

    classify_findings(dossier)
    statistical = [f for f in dossier.findings if "Z=2.44" in f.statement]
    assert len(statistical) == 1
    assert statistical[0].finding_type == "apparent_discrepancy"
    assert statistical[0].severity == "medium"
    assert statistical[0].confidence == "Medium"

    build_three_level_verification(dossier, {})
    level3 = {level.level: level for level in dossier.verification_levels}["independent_recalculation"]
    assert level3.performed is True
    assert level3.status == "discrepancy"
    assert record.execution_id in level3.provenance


def _composite_claim():
    from models import ClaimCheck, SubClaimCheck

    citation = Citation(
        chunk_id="p3::c2",
        source_file="paper.pdf",
        location="PDF p. 3",
        evidence_quote="frequency in the 30 patients (0.50 ± 0.06) … 91 controls (0.16 ± 0.03)",
    )
    return ClaimCheck(
        claim_id="C1",
        claim_number=1,
        claim_text="The allele frequency is significantly increased in patients versus controls.",
        verdict="Cannot be assessed",
        scientific_status="PARTIALLY_SUPPORTED",
        rationale="Mixed evidence.",
        subclaims=[
            SubClaimCheck(
                subclaim_id="1a",
                text="Allele frequency in patients is 0.50 ± 0.06.",
                verdict="Verified",
                rationale="Reported on p. 3.",
                citations=[citation],
            ),
            SubClaimCheck(
                subclaim_id="1b",
                text="Allele frequency in controls is 0.16 ± 0.03.",
                verdict="Verified",
                rationale="Reported on p. 3.",
                citations=[citation],
            ),
            SubClaimCheck(
                subclaim_id="1c",
                text="The difference is statistically significant (Z = 2.44, P = 0.014).",
                verdict="Cannot be assessed",
                rationale="The variance estimator is not declared.",
                citations=[citation],
            ),
        ],
    )


def _failing_se_check() -> QuantitativeCheck:
    return QuantitativeCheck(
        claim_or_metric="Reported Z=2.44 vs two-group difference from reported standard errors",
        data_used="paper.pdf PDF p. 3",
        procedure="Z from two reported estimates and their standard errors",
        recomputed_result="Z_from_reported_SE=5.07; p_two_sided=4.01e-07",
        published_result="Z=2.44; p=0.014",
        difference="2.63 (Z units)",
        conclusion="The published Z is not reproduced.",
        status="discrepancy",
        comparability="not_equivalent",
        calculation_method="difference of two estimates from reported standard errors",
        execution_id="EX-secheck01",
    )


def test_composite_claim_is_split_into_description_and_significance():
    from precision import split_measurement_and_significance

    dossier = _dossier(
        evidence_check=[_composite_claim()],
        main_claims=["The allele frequency is significantly increased in patients versus controls."],
        data_and_code_check=DataCodeCheck(quantitative_checks=[_failing_se_check()]),
    )
    split_measurement_and_significance(dossier)

    assert len(dossier.evidence_check) == 2
    parent, moved = dossier.evidence_check
    assert parent.verdict == "Verified"
    assert "significan" not in parent.claim_text.lower()
    assert "0.50 ± 0.06" in parent.claim_text and "0.16 ± 0.03" in parent.claim_text
    assert moved.verdict == "Cannot be assessed"
    assert "Z = 2.44" in moved.claim_text
    assert any("Z = 2.44" in item for item in dossier.main_claims)
    assert not any("significan" in item.lower() and "0.50" in item for item in dossier.main_claims)

    # Idempotent: the pending sub-claim is no longer inside the parent.
    split_measurement_and_significance(dossier)
    assert len(dossier.evidence_check) == 2


def test_composite_claim_is_not_split_without_a_matching_failing_check():
    from precision import split_measurement_and_significance

    dossier = _dossier(
        evidence_check=[_composite_claim()],
        main_claims=["The allele frequency is significantly increased in patients versus controls."],
        data_and_code_check=DataCodeCheck(),
    )
    split_measurement_and_significance(dossier)
    assert len(dossier.evidence_check) == 1
    assert dossier.evidence_check[0].verdict == "Cannot be assessed"


def test_composite_claim_is_not_split_without_pending_measurements():
    from models import ClaimCheck, SubClaimCheck
    from precision import split_measurement_and_significance

    claim = ClaimCheck(
        claim_id="C1",
        claim_number=1,
        claim_text="The difference is statistically significant (Z = 2.44, P = 0.014).",
        verdict="Cannot be assessed",
        scientific_status="INSUFFICIENT_EVIDENCE",
        rationale="Not reproduced.",
        subclaims=[
            SubClaimCheck(
                subclaim_id="1a",
                text="The difference is statistically significant (Z = 2.44, P = 0.014).",
                verdict="Cannot be assessed",
                rationale="Not reproduced.",
            )
        ],
    )
    dossier = _dossier(
        evidence_check=[claim],
        main_claims=[claim.claim_text],
        data_and_code_check=DataCodeCheck(quantitative_checks=[_failing_se_check()]),
    )
    split_measurement_and_significance(dossier)
    assert len(dossier.evidence_check) == 1


@pytest.mark.skipif(not PAPER_03.exists(), reason="paper dataset not present")
def test_real_paper_sample_populations_use_the_reported_nouns():
    from indexer import index_paper_folder
    from precision import find_sample_size_mentions

    mentions = find_sample_size_mentions(index_paper_folder(PAPER_03))
    pairs = {(item["sample_size"], item["population"]) for item in mentions}
    assert ("30", "patients") in pairs
    assert ("91", "controls") in pairs
    assert ("83", "patients") in pairs
    assert ("30", "families") in pairs


@pytest.mark.skipif(not PAPER_03.exists(), reason="paper dataset not present")
def test_real_paper_asset_inspection_finds_the_declared_z():
    from data_checker import inspect_paper_assets

    assets = inspect_paper_assets(PAPER_03)
    se_checks = [
        check
        for check in assets.get("quantitative_checks", [])
        if "standard error" in str(check.get("calculation_method", "")).lower()
    ]
    assert se_checks
    assert any("Z_from_reported_SE=5.07" in check["recomputed_result"] for check in se_checks)
    assert any(
        record.get("operation") == "difference_from_reported_se"
        for record in assets.get("executions", [])
    )
    assert assets.get("author_questions")
