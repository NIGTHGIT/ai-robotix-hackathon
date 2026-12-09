"""Synthetic tests for the generic dispatch into the recomputation engine."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dispatch import collect, dispatch_table, dispatch_text
from models import DataCodeCheck, ReportingGaps, ReviewDossier
from precision import finalize_dossier


def _dossier_from_text(text: str) -> ReviewDossier:
    report = {"executions": [], "quantitative_checks": [], "author_questions": [], "metric_comparisons": []}
    collect(report, dispatch_text(text, source="paper.pdf PDF p. 3"))
    dossier = ReviewDossier(
        paper_id="synthetic",
        summary="synthetic",
        main_claims=["synthetic claim"],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="synthetic",
    )
    assets = {
        "generic_checks": [],
        "csv_checks": [],
        "excel_checks": [],
        "r_and_code_checks": [],
        "unreadable_or_binary": [],
        **report,
    }
    return finalize_dossier(dossier, [], assets)


# REC-06 + REC-02 on declared frequencies


def test_declared_frequencies_and_undeclared_estimator_are_not_confirmed():
    dossier = _dossier_from_text(
        "In the derivation cohort, frequencies 0.50 (n=60) vs 0.16 (n=182) and Z publicado 2.44."
    )
    checks = [q for q in dossier.data_and_code_check.quantitative_checks if "Two-proportion" in q.claim_or_metric]
    assert len(checks) == 1
    assert checks[0].recomputed_result.startswith("counts=30/60 vs 29/182")
    assert checks[0].status == "discrepancy"
    assert checks[0].comparability == "not_equivalent"
    # Possible inconsistency, never a confirmed error.
    assert any(f.finding_type == "apparent_discrepancy" and f.severity == "low" for f in dossier.findings)
    assert not any(f.finding_type == "confirmed_error" for f in dossier.findings)
    assert len(dossier.questions_for_authors) == 1
    assert "estimador" in dossier.questions_for_authors[0].lower()
    # A low-severity apparent discrepancy is not a recommendation driver.
    assert not any("aparente" in basis.lower() or "confirmado" in basis.lower() for basis in dossier.recommendation_basis)


def test_declared_frequencies_with_consistent_z_produce_no_finding_or_question():
    dossier = _dossier_from_text(
        "In the derivation cohort, frequencies 0.50 (n=60) vs 0.16 (n=182) and Z publicado 5.33."
    )
    checks = [q for q in dossier.data_and_code_check.quantitative_checks if "Two-proportion" in q.claim_or_metric]
    assert len(checks) == 1
    assert checks[0].status == "verified"
    assert not dossier.findings
    assert not dossier.questions_for_authors


def test_unrelated_text_is_not_applicable():
    outcomes = dispatch_text("The weather was sunny on Tuesday.", source="paper.pdf PDF p. 1")
    assert outcomes == []


# REC-05 / REC-03 on data tables


def test_table_dispatch_counts_unique_entities():
    outcomes = dispatch_table(
        ["sample_id", "gene"],
        [["S1", "TP53"], ["S2", "TP53"], ["S3", "EGFR"], ["S4", "EGFR"], ["S5", "ALK"]],
        source="data/clinic.csv",
        input_hash="hash",
    )
    unique = [o for o in outcomes if o.rule_id == "REC-05"]
    assert len(unique) == 1
    assert "unique=5" in unique[0].check["recomputed_result"]
    assert unique[0].check["status"] == "verified"


def test_summary_stats_are_guarded_when_censored():
    outcomes = dispatch_table(
        ["sample_id", "survival_months", "median"],
        [["S1", "3+", "4.5"], ["S2", "4", "4.5"], ["S3", "10", "4.5"], ["S4", "2+", "4.5"], ["S5", "8", "4.5"], ["S6", "5", "4.5"]],
        source="data/survival.csv",
        input_hash="hash",
    )
    summary = [o for o in outcomes if o.rule_id == "REC-03"]
    assert len(summary) == 1
    assert summary[0].status == "not_comparable"
    assert summary[0].check["comparability"] == "uncertain"
    assert "Kaplan-Meier" in summary[0].check["conclusion"]
