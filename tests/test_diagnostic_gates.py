"""Regression tests for the PASO 1 diagnostic symptoms."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    EvidenceChunk,
    ExecutionRecord,
    ReportingGaps,
    ReviewDossier,
)
from precision import quantitative_checks_from_executions
from verifier import detect_overclaiming, verify_dossier_grounding


def _dossier(claim: ClaimCheck) -> ReviewDossier:
    return ReviewDossier(
        paper_id="synthetic",
        summary="synthetic",
        main_claims=[claim.claim_text],
        evidence_check=[claim],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="synthetic",
    )


def _abstract_chunk(text: str) -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id="p::paper::p1::c0",
        paper_id="p",
        source_file="paper.pdf",
        source_type="pdf",
        page=1,
        section="Abstract",
        text=text,
    )


def test_simplex_rounding_is_satisfactory_and_not_a_driver():
    checks = quantitative_checks_from_executions(
        [ExecutionRecord(execution_id="EX-a", source_file="data/t.csv", operation="simplex_sum", output={"sum": 0.99})]
    )
    assert len(checks) == 1
    assert checks[0].status == "verified"

    bad = quantitative_checks_from_executions(
        [ExecutionRecord(execution_id="EX-b", source_file="data/t.csv", operation="simplex_sum", output={"sum": 0.90})]
    )
    assert bad[0].status == "discrepancy"


def test_abstract_is_not_evidence_for_a_binding_claim():
    text = "APOE binds with high avidity to beta-amyloid (BA4) peptides in vitro."
    chunk = _abstract_chunk(text)
    claim = ClaimCheck(
        claim_number=1,
        claim_text=text,
        verdict="Verified",
        rationale="The abstract states the binding result.",
        citations=[
            Citation(
                chunk_id=chunk.chunk_id,
                source_file="paper.pdf",
                location="PDF p. 1, Abstract",
                evidence_quote=text,
            )
        ],
    )
    verified, _stats = verify_dossier_grounding(_dossier(claim), {chunk.chunk_id: chunk})
    assert verified.evidence_check[0].verdict == "Cannot be assessed"


def test_causal_hypothesis_cannot_be_verified_without_data_level_support():
    reason = detect_overclaiming(
        "The APOE-e4 allele may have a functional role in the pathogenesis of Alzheimer's disease.",
        "The APOE-e4 allele was more frequent in affected families.",
    )
    assert reason is not None and "speculative" in reason.lower()
    assert detect_overclaiming(
        "The APOE-e4 allele may have a functional role in pathogenesis.",
        "APOE-e4 frequency was higher in cases (52% vs 16%, p=0.01).",
    ) is None


def test_appendix_warning_only_when_paper_text_references_it(tmp_path: Path):
    import fitz

    from data_checker import inspect_paper_assets

    def make_paper(name: str, body: str) -> Path:
        paper = tmp_path / name
        paper.mkdir()
        (paper / "README.md").write_text("Supplementary appendix is mentioned only in the README.", encoding="utf-8")
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), body)
        doc.save(paper / "paper.pdf")
        doc.close()
        return paper

    referenced = inspect_paper_assets(make_paper("referenced", "See the Supplementary Appendix for details."))
    assert any("referenced on PDF p." in item for item in referenced["generic_checks"])

    not_referenced = inspect_paper_assets(make_paper("not_referenced", "This paper reports its main results."))
    assert not any("referenced on PDF p." in item for item in not_referenced["generic_checks"])


def test_citation_claim_relation_accepts_llm_variants():
    from models import Citation

    base = dict(chunk_id="p::paper::p1::c0", source_file="paper.pdf", location="p. 1", evidence_quote="quote")
    assert Citation(**base, claim_relation="contextual").claim_relation == "insufficient"
    assert Citation(**base, claim_relation="support").claim_relation == "supports"
    assert Citation(**base, claim_relation="not_supported").claim_relation == "insufficient"
    assert Citation(**base, claim_relation="partially-support").claim_relation == "partially_supports"


def test_simplex_skips_grouped_rows_but_not_frequency_column_names(tmp_path: Path):
    from data_checker import _generic_csv_checks

    grouped = tmp_path / "grouped.csv"
    grouped.write_text(
        "group,people,reported_e4_allele_frequency\nAffected,30,0.50\nControls,91,0.16\n",
        encoding="utf-8",
    )
    executions: list = []
    _generic_csv_checks(grouped, "grouped.csv", executions=executions)
    assert not any(e["operation"] == "simplex_sum" for e in executions)

    allele = tmp_path / "allele.csv"
    allele.write_text(
        "allele,case_frequency,control_frequency\nE2,0.04,0.10\nE3,0.44,0.73\nE4,0.52,0.16\n",
        encoding="utf-8",
    )
    executions = []
    findings = _generic_csv_checks(allele, "allele.csv", executions=executions)
    assert any(e["operation"] == "simplex_sum" for e in executions)
    assert not any(item.startswith("PROBLEM:") for item in findings)


def test_reported_statistics_are_grounded_before_dispatch():
    from models import ReportedStatisticInput
    from precision import apply_reported_statistics

    text = "APOE-e4 frequency was 0.50 in 30 affected and 0.16 in 91 controls (Z = 2.44, P = 0.014)."
    chunk = EvidenceChunk(
        chunk_id="p::paper::p4::c0",
        paper_id="p",
        source_file="paper.pdf",
        source_type="pdf",
        page=4,
        section="Results",
        text=text,
    )
    dossier = ReviewDossier(
        paper_id="synthetic",
        summary="s",
        main_claims=["c"],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="r",
        reported_statistics=[
            ReportedStatisticInput(
                statistic="z",
                published_value=2.44,
                published_p=0.014,
                frequencies=[0.50, 0.16],
                denominators=[30, 91],
                evidence_quote=text,
            )
        ],
    )
    assets: dict = {}
    apply_reported_statistics(dossier, [chunk], assets)
    assert assets["quantitative_checks"]
    assert assets["metric_comparisons"]
    assert assets["author_questions"]
    assert assets["executions"]

    dossier.reported_statistics[0].evidence_quote = "invented quote not in the paper"
    empty: dict = {}
    apply_reported_statistics(dossier, [chunk], empty)
    assert not empty


def test_insufficient_sample_info_is_not_clarified():
    from models import SampleSizeInvestigation
    from precision import classify_sample_discrepancies

    dossier = ReviewDossier(
        paper_id="synthetic",
        summary="s",
        main_claims=["c"],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="r",
        sample_size_investigations=[
            SampleSizeInvestigation(sample_size="30", population="affected", analysis_use="allele frequency", assessment="insufficient_info"),
            SampleSizeInvestigation(sample_size="91", population="controls", analysis_use="allele frequency", assessment="insufficient_info"),
        ],
    )
    classify_sample_discrepancies(dossier)
    assert dossier.sample_discrepancies
    assert dossier.sample_discrepancies[0].classification == "possible_discrepancy"
