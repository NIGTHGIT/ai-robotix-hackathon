"""Synthetic tests for the generic dispatch into the recomputation engine."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dispatch import collect, dispatch_cross_text, dispatch_table, dispatch_text, extract_category_counts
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


# LOTE 2 integration: synthetic folder, positive and negative case per technique


def _csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(",".join(row) for row in [header, *rows]) + "\n", encoding="utf-8")


def _operations(paper_dir: Path) -> set[str]:
    from data_checker import inspect_paper_assets

    report = inspect_paper_assets(paper_dir)
    return {str(item.get("operation")) for item in report.get("executions", [])}


def test_folder_dispatch_rec04_positive_and_negative(tmp_path: Path):
    positive = tmp_path / "positive"
    _csv(
        positive / "data" / "samples.csv",
        ["sample_id", "label", "prediction"],
        [["S1", "cancer", "cancer"], ["S2", "cancer", "cancer"], ["S3", "cancer", "healthy"],
         ["S4", "healthy", "healthy"], ["S5", "healthy", "cancer"], ["S6", "healthy", "healthy"]],
    )
    assert "classification_metrics" in _operations(positive)

    negative = tmp_path / "negative"
    _csv(negative / "data" / "samples.csv", ["sample_id", "value"], [["S1", "1"], ["S2", "2"], ["S3", "3"], ["S4", "4"], ["S5", "5"]])
    assert "classification_metrics" not in _operations(negative)


def test_folder_dispatch_den02_positive_and_negative(tmp_path: Path):
    positive = tmp_path / "positive"
    _csv(positive / "data" / "groups.csv", ["group", "n_a", "n_b", "total"], [["g1", "10", "15", "40"]])
    assert "union_vs_sum" in _operations(positive)

    negative = tmp_path / "negative"
    _csv(negative / "data" / "groups.csv", ["group", "n_a", "n_b"], [["g1", "10", "15"]])
    assert "union_vs_sum" not in _operations(negative)


def test_folder_dispatch_den03_positive_and_negative(tmp_path: Path):
    counts = [["2"]] * 27 + [["1"]] * 8 + [["0"]] * 65
    positive = tmp_path / "positive"
    _csv(positive / "data" / "distribution.csv", ["score_count", "at_least_2_pct"], [[row[0], "47.0"] for row in counts])
    assert "exactly_vs_at_least" in _operations(positive)

    negative = tmp_path / "negative"
    _csv(negative / "data" / "distribution.csv", ["score_count", "share"], [[row[0], "47.0"] for row in counts])
    assert "exactly_vs_at_least" not in _operations(negative)


def test_folder_dispatch_rec07_positive_and_negative(tmp_path: Path):
    positive = tmp_path / "positive"
    _csv(positive / "data" / "strata.csv", ["stratum", "events", "at_risk"], [["A", "10", "100"], ["B", "20", "100"], ["C", "90", "200"]])
    assert "median_stratum_vs_global" in _operations(positive)

    negative = tmp_path / "negative"
    _csv(negative / "data" / "strata.csv", ["stratum", "events", "at_risk"], [["A", "10", "100"], ["B", "20", "100"]])
    assert "median_stratum_vs_global" not in _operations(negative)


def test_folder_dispatch_runs_on_xlsx_sheets(tmp_path: Path):
    import openpyxl

    paper = tmp_path / "paper"
    data_dir = paper / "data"
    data_dir.mkdir(parents=True)
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "samples"
    sheet.append(["sample_id", "label", "prediction"])
    for row in [
        ["S1", "cancer", "cancer"], ["S2", "cancer", "cancer"], ["S3", "cancer", "healthy"],
        ["S4", "healthy", "healthy"], ["S5", "healthy", "cancer"], ["S6", "healthy", "healthy"],
    ]:
        sheet.append(row)
    workbook.save(data_dir / "samples.xlsx")
    assert "classification_metrics" in _operations(paper)


# LOTE 3: DTA-01 / DTA-02


def test_label_order_reversed_is_possible_inconsistency():
    outcomes = dispatch_table(
        ["stage", "n"],
        [["I", "30"], ["II", "20"], ["III", "10"]],
        source="data/stages.csv",
        input_hash="hash",
    )
    dta = [o for o in outcomes if o.rule_id == "DTA-02"]
    assert len(dta) == 1
    assert "follows=reversed" in dta[0].check["recomputed_result"]
    assert dta[0].check["status"] == "discrepancy"
    assert dta[0].check["comparability"] == "uncertain"
    assert dta[0].question


def test_object_vs_text_with_and_without_documented_filter():
    obj = extract_category_counts(
        ["alteration", "n"],
        [["amplification", "10"], ["deletion", "5"], ["mutation", "7"]],
        source="data/alterations.csv",
    )
    assert obj is not None
    without_filter = dispatch_cross_text(
        [obj],
        "Amplification was found in 12 samples, deletion in 7 samples and mutation in 9 samples.",
        source="paper.pdf",
    )
    assert len(without_filter) == 1
    assert without_filter[0].check["comparability"] == "uncertain"
    assert without_filter[0].question

    with_filter = dispatch_cross_text(
        [obj],
        "Samples were filtered to exclude low quality; amplification in 12 samples, deletion in 7 samples and mutation in 9 samples.",
        source="paper.pdf",
    )
    assert len(with_filter) == 1
    assert with_filter[0].check["comparability"] == "not_applicable"
    assert not with_filter[0].question


# LOTE 3: COR-01 rewrites the sub-claim and keeps one notes list per claim


def test_correction_rewrites_subclaim_and_keeps_one_note_list():
    from models import ClaimCheck, EvidenceChunk, SubClaimCheck
    from precision import extract_corrections

    dossier = ReviewDossier(
        paper_id="synthetic",
        summary="synthetic",
        main_claims=["The allele frequency was 0.45."],
        evidence_check=[
            ClaimCheck(
                claim_id="C1",
                claim_number=1,
                claim_text="The allele frequency was 0.45.",
                verdict="Cannot be assessed",
                rationale="No verified citation.",
                subclaims=[
                    SubClaimCheck(
                        subclaim_id="C1.1",
                        text="The allele frequency was 0.45 in cases.",
                        verdict="Cannot be assessed",
                        rationale="Pending.",
                    )
                ],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="synthetic",
    )
    chunks = [
        EvidenceChunk(
            chunk_id="p::paper::p5::c1",
            paper_id="p",
            source_file="paper.pdf",
            source_type="pdf",
            page=5,
            text="The allele frequency was 0.45 in cases and 0.20 in controls.",
        ),
        EvidenceChunk(
            chunk_id="p::correction::p1::c1",
            paper_id="p",
            source_file="supplements/correction.pdf",
            source_type="pdf",
            page=1,
            text="In Table 2, the allele frequency 0.45 should read 0.54. We regret the error.",
        ),
    ]
    extract_corrections(dossier, chunks)

    assert dossier.correction_register
    record = dossier.correction_register[0]
    assert record.status == "not_applied_in_this_copy"
    assert record.citation is not None and record.citation.verified
    claim = dossier.evidence_check[0]
    assert "0.54" in claim.subclaims[0].text
    assert "0.45" not in claim.subclaims[0].text
    assert claim.recovery_note is not None
    assert claim.recovery_note.count("[COR-01:") == 1
    assert 'paper "The allele frequency was 0.45' in claim.recovery_note




def test_z_recalculation_reaches_every_dossier_surface(tmp_path: Path):
    import fitz

    from data_checker import inspect_paper_assets
    from indexer import index_paper_folder
    from precision import finalize_dossier
    from reviewer import render_dossier_markdown, review_paper_dry_run

    paper = tmp_path / "paper"
    paper.mkdir()
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "In the cohort, frequencies 0.50 (n=60) vs 0.16 (n=182) and Z publicado 2.44, p=0.014.",
    )
    doc.save(paper / "paper.pdf")
    doc.close()

    assets = inspect_paper_assets(paper)
    assert assets["quantitative_checks"], "no QuantitativeCheck produced"
    assert assets["metric_comparisons"], "no MetricComparison produced"
    assert assets["author_questions"], "no estimator question produced"

    chunks = index_paper_folder(paper)
    dossier = review_paper_dry_run("synthetic", chunks, assets)
    dossier = finalize_dossier(dossier, chunks, assets)

    assert any("Two-proportion" in q.claim_or_metric for q in dossier.data_and_code_check.quantitative_checks)
    assert dossier.metric_comparisons
    assert any(record.outcome == "not_comparable" for record in dossier.verification_register.records)
    assert any(f.finding_type == "apparent_discrepancy" for f in dossier.findings)
    assert not any(f.finding_type == "confirmed_error" for f in dossier.findings)
    estimator_questions = [q for q in dossier.questions_for_authors if "estimador" in q.lower()]
    assert len(estimator_questions) == 1

    markdown = render_dossier_markdown(dossier)
    assert "Z_pooled=5.33" in markdown
    assert "2.44" in markdown
    assert "estimador" in markdown.lower()
