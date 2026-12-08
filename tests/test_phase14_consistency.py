"""Phase 14 tests: logical consistency, metric comparability, confidence calibration, and pre-publication gate."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from data_checker import inspect_paper_assets
from indexer import discover_paper_dirs, index_paper_folder
from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    MetricComparison,
    MetricSpec,
    ReportingGaps,
    ReviewDossier,
)
from precision import (
    apply_metric_comparability,
    calibrate_confidence,
    finalize_dossier,
    refine_editorial_recommendation_and_questions,
    run_pre_publication_validator,
    validate_dossier_consistency,
)
from reviewer import review_paper_dry_run
from verifier import verify_dossier_grounding

ROOT = Path(__file__).resolve().parent.parent
PAPERS_DIR = ROOT / "data" / "AI_Robotix_Hackathon_Papers"


def _base_dossier(**kwargs) -> ReviewDossier:
    defaults = dict(
        paper_id="phase14-test",
        summary="Summary of study findings.",
        main_claims=["Main claim."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Main claim.",
                verdict="Verified",
                scientific_status="SUPPORTED",
                rationale="Supported in text.",
                citations=[
                    Citation(
                        chunk_id="c1",
                        source_file="paper.pdf",
                        location="PDF p. 1, Results",
                        evidence_quote="Main claim was observed in 100 patients.",
                        verified=True,
                        text_exists=True,
                        source_correct=True,
                        location_correct=True,
                        claim_relevant=True,
                        claim_supported=True,
                    )
                ],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="Base rationale.",
    )
    defaults.update(kwargs)
    return ReviewDossier(**defaults)


def test_different_denominators_and_subpopulations_are_not_contradictions() -> None:
    dos = _base_dossier(
        metric_comparisons=[
            MetricComparison(
                comparison_id="cmp-denom",
                published=MetricSpec(
                    metric_name="event_rate",
                    value="10.7%",
                    definition="incident events",
                    unit="%",
                    denominator="2377",
                    population="genotyped cohort",
                    inclusion_criteria="baseline complete",
                    calculation_method="k/n",
                    aggregation_level="cohort",
                ),
                recomputed=MetricSpec(
                    metric_name="event_rate",
                    value="10.5%",
                    definition="incident events",
                    unit="%",
                    denominator="2434",
                    population="all follow-up participants",
                    inclusion_criteria="all at risk",
                    calculation_method="k/n",
                    aggregation_level="cohort",
                ),
                status="discrepancy",
            )
        ]
    )
    apply_metric_comparability(dos)
    cmp_item = dos.metric_comparisons[0]
    assert cmp_item.comparability == "not_equivalent"
    assert cmp_item.status == "not_comparable"
    assert cmp_item.difference_category == "population_difference"


def test_distinct_metrics_with_similar_values_are_not_comparable() -> None:
    dos = _base_dossier(
        metric_comparisons=[
            MetricComparison(
                comparison_id="cmp-model",
                published=MetricSpec(
                    metric_name="auc",
                    value="0.72",
                    definition="C-statistic clinical model",
                    unit="AUC",
                    denominator="cohort",
                    population="adults",
                    statistical_model="Clinical model",
                    inclusion_criteria="all",
                    calculation_method="ROC",
                    aggregation_level="cohort",
                ),
                recomputed=MetricSpec(
                    metric_name="auc",
                    value="0.73",
                    definition="C-statistic genetic model",
                    unit="AUC",
                    denominator="cohort",
                    population="adults",
                    statistical_model="Genetic score",
                    inclusion_criteria="all",
                    calculation_method="ROC",
                    aggregation_level="cohort",
                ),
                status="discrepancy",
            )
        ]
    )
    apply_metric_comparability(dos)
    cmp_item = dos.metric_comparisons[0]
    assert cmp_item.comparability == "not_equivalent"
    assert cmp_item.difference_category == "methodology_difference"


def test_real_contradiction_between_text_and_table_is_flagged() -> None:
    dos = _base_dossier(
        metric_comparisons=[
            MetricComparison(
                comparison_id="cmp-real",
                published=MetricSpec(
                    metric_name="sensitivity",
                    value="92.0%",
                    definition="stage II sensitivity",
                    unit="%",
                    denominator="200",
                    population="stage II patients",
                    inclusion_criteria="confirmed cases",
                    calculation_method="k/n",
                    aggregation_level="cohort",
                    source_location="paper.pdf p. 2",
                ),
                recomputed=MetricSpec(
                    metric_name="sensitivity",
                    value="78.0%",
                    definition="stage II sensitivity",
                    unit="%",
                    denominator="200",
                    population="stage II patients",
                    inclusion_criteria="confirmed cases",
                    calculation_method="k/n",
                    aggregation_level="cohort",
                    source_location="data/table_2.csv",
                ),
                status="discrepancy",
            )
        ]
    )
    apply_metric_comparability(dos)
    assert dos.metric_comparisons[0].difference_category == "real_contradiction"
    validate_dossier_consistency(dos)
    assert any(ic.discrepancy_type == "main_vs_supplement_discrepancy" for ic in dos.internal_contradictions)


def test_incompatible_recommendation_rationale_is_reconciled() -> None:
    dos = _base_dossier(
        recommendation="Major revision",
        recommendation_rationale="The issues are minor and justify Minor revision only.",
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Main claim.",
                verdict="Contradicted",
                scientific_status="CONTRADICTED",
                rationale="Contradicted by data.",
                citations=[],
            )
        ],
    )
    refine_editorial_recommendation_and_questions(dos)
    assert dos.recommendation == "Major revision"
    assert "minor revision" not in dos.recommendation_rationale.lower()
    assert "major revision" in dos.recommendation_rationale.lower()


def test_high_confidence_downgraded_when_limitations_and_missing_data_exist() -> None:
    dos = _base_dossier(
        confidence="High",
        reporting_gaps=ReportingGaps(missing_information=["Individual patient data missing"]),
    )
    dos.evidence_check.append(
        ClaimCheck(
            claim_number=2,
            claim_text="Secondary claim.",
            verdict="Cannot be assessed",
            rationale="Insufficient evidence.",
            citations=[],
        )
    )
    calibrate_confidence(dos)
    assert dos.confidence != "High"
    assert dos.confidence_breakdown is not None
    assert dos.confidence_breakdown.overall == dos.confidence


def test_missing_code_or_supplements_alone_does_not_force_major_revision() -> None:
    dos = _base_dossier(
        reporting_gaps=ReportingGaps(missing_information=["Source code not supplied"]),
    )
    refine_editorial_recommendation_and_questions(dos)
    assert dos.recommendation == "Minor revision"
    assert dos.problem_classification.get("missing_supplements")


def test_pre_publication_gate_across_five_regression_papers() -> None:
    for pdir in discover_paper_dirs(PAPERS_DIR):
        chunks = index_paper_folder(pdir)
        assets = inspect_paper_assets(pdir)
        dos = review_paper_dry_run(pdir.name, chunks, assets)
        dos, _ = verify_dossier_grounding(dos, {c.chunk_id: c for c in chunks})
        dos = finalize_dossier(dos, chunks, assets)
        assert dos.pre_publication_report is not None
        assert dos.confidence_breakdown is not None
        assert dos.confidence_breakdown.overall == dos.confidence
        pp_by_id = {c.check_id: c for c in dos.pre_publication_report.checks}
        assert pp_by_id["PP-02"].passed is True
        assert pp_by_id["PP-05"].passed is True
        assert pp_by_id["PP-06"].passed is True

