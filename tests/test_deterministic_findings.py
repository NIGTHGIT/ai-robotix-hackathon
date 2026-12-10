"""Deterministic low-severity findings for control definitions and rounding."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from models import (
    DataCodeCheck,
    EvidenceChunk,
    Finding,
    QuantitativeCheck,
    ReportingGaps,
    ReviewDossier,
)
from precision import add_deterministic_findings, classify_findings


def _chunk(
    text: str,
    *,
    source_file: str = "paper.pdf",
    source_type: str = "pdf",
    section: str = "",
    page: int = 1,
    chunk_id: str | None = None,
) -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=chunk_id or f"p::{source_file}::p{page}::c0",
        paper_id="synthetic",
        source_file=source_file,
        source_type=source_type,
        page=page,
        section=section,
        text=text,
    )


def _dossier(checks: list[QuantitativeCheck] | None = None) -> ReviewDossier:
    return ReviewDossier(
        paper_id="synthetic",
        summary="synthetic",
        main_claims=[],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(quantitative_checks=list(checks or [])),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="synthetic",
    )


def _sum_check(result: str, *, table: str = "Table 1") -> QuantitativeCheck:
    return QuantitativeCheck(
        claim_or_metric="Allele frequency sums in Table 1",
        data_used="data/table.csv",
        procedure="Simplex sum of allele frequencies per group",
        recomputed_result=result,
        published_result="Not documented",
        difference="None (within rounding)",
        conclusion="verified",
        associated_table_or_figure=table,
    )


CSV_TEXT = (
    "allele,familial,controls\n"
    "E2,0.04,0.10\n"
    "E3,0.44,0.73\n"
    "E4,0.52,0.16\n"
)


def test_control_definition_mismatch_is_low_and_literal() -> None:
    dossier = _dossier()
    abstract = _chunk(
        "The allele frequency in 91 age-matched unrelated controls was 0.16.",
        section="Abstract",
    )
    methods = _chunk(
        "Controls used in the study were 91 unrelated grandparents from the "
        "Centre d'Etude du Polymorphisme Humain.",
        section="Methods",
    )

    add_deterministic_findings(dossier, [abstract, methods])

    assert len(dossier.findings) == 1
    finding = dossier.findings[0]
    assert finding.finding_type == "methodological_limitation"
    assert finding.severity == "low"
    assert "age-matched" in finding.statement
    assert "unrelated grandparents" in finding.statement
    assert len(finding.citations) == 2
    assert all(citation.verified for citation in finding.citations)


def test_control_definition_is_not_flagged_when_methods_repeat_matching() -> None:
    dossier = _dossier()
    abstract = _chunk(
        "The allele frequency in 91 age-matched unrelated controls was 0.16.",
        section="Abstract",
    )
    methods = _chunk(
        "Controls used in the study were 91 age-matched unrelated grandparents.",
        section="Methods",
    )

    add_deterministic_findings(dossier, [abstract, methods])

    assert dossier.findings == []


def test_singular_control_brain_sentence_is_not_a_control_definition() -> None:
    dossier = _dossier()
    abstract = _chunk(
        "The allele frequency in 91 age-matched unrelated controls was 0.16.",
        section="Abstract",
    )
    methods = _chunk(
        "Sections of control human brain were examined, as well as sections from a "
        "very old primate at the Duke Primate Center.",
        section="Methods",
    )

    add_deterministic_findings(dossier, [abstract, methods])

    assert dossier.findings == []


def test_existing_control_finding_prevents_a_duplicate() -> None:
    dossier = _dossier()
    dossier.findings.append(
        # The helper only checks the statement keywords, not the full schema.
        __import__("models").Finding(
            finding_type="apparent_discrepancy",
            statement="Controls are called age-matched but defined as grandparents.",
        )
    )
    abstract = _chunk(
        "The allele frequency in 91 age-matched unrelated controls was 0.16.",
        section="Abstract",
    )
    methods = _chunk(
        "Controls used in the study were 91 unrelated grandparents.",
        section="Methods",
    )

    add_deterministic_findings(dossier, [abstract, methods])

    assert len(dossier.findings) == 1


def test_rounding_finding_is_low_and_cites_csv_rows() -> None:
    dossier = _dossier([_sum_check("familial sum = 1.0; controls sum = 0.99")])
    chunk = _chunk(CSV_TEXT, source_file="data/table.csv", source_type="csv", chunk_id="csv-1")

    add_deterministic_findings(dossier, [chunk])

    assert len(dossier.findings) == 1
    finding = dossier.findings[0]
    assert finding.finding_type == "apparent_discrepancy"
    assert finding.severity == "low"
    assert "Table 1 controls values sum to 0.99" in finding.statement
    assert "E2,0.04,0.10" in finding.citations[0].evidence_quote
    assert finding.citations[0].verified


def test_rounding_finding_reads_the_value_label_format() -> None:
    dossier = _dossier(
        [
            _sum_check(
                "1.000 (familial Alzheimer's), 0.990 (study controls), "
                "1.000 (reference controls)"
            )
        ]
    )
    chunk = _chunk(CSV_TEXT, source_file="data/table.csv", source_type="csv", chunk_id="csv-1")

    add_deterministic_findings(dossier, [chunk])

    assert len(dossier.findings) == 1
    assert "Table 1 study controls values sum to 0.99" in dossier.findings[0].statement


def test_rounding_finding_recovers_a_unique_group_from_csv_header() -> None:
    dossier = _dossier([_sum_check("sum=0.99")])
    chunk = _chunk(CSV_TEXT, source_file="data/table.csv", source_type="csv", chunk_id="csv-1")

    add_deterministic_findings(dossier, [chunk])

    assert len(dossier.findings) == 1
    finding = dossier.findings[0]
    assert "Table 1 controls values sum to 0.99" in finding.statement
    assert "allele,familial,controls" in finding.citations[0].evidence_quote


def test_rounding_finding_skips_an_ambiguous_csv_column_match() -> None:
    dossier = _dossier([_sum_check("sum=0.99")])
    ambiguous_csv = "allele,group_a,group_b\nE2,0.10,0.10\nE3,0.73,0.73\nE4,0.16,0.16\n"
    chunk = _chunk(
        ambiguous_csv,
        source_file="data/table.csv",
        source_type="csv",
        chunk_id="csv-1",
    )

    add_deterministic_findings(dossier, [chunk])

    assert dossier.findings == []


def test_rounding_finding_is_not_repeated_for_duplicate_checks() -> None:
    dossier = _dossier(
        [
            _sum_check("controls sum = 0.99"),
            _sum_check("controls sum = 0.99"),
        ]
    )
    chunk = _chunk(CSV_TEXT, source_file="data/table.csv", source_type="csv", chunk_id="csv-1")

    add_deterministic_findings(dossier, [chunk])

    assert len(dossier.findings) == 1


def test_exact_simplex_sum_is_not_a_finding() -> None:
    dossier = _dossier([_sum_check("familial sum = 1.0; controls sum = 1.0")])
    chunk = _chunk(CSV_TEXT, source_file="data/table.csv", source_type="csv", chunk_id="csv-1")

    add_deterministic_findings(dossier, [chunk])

    assert dossier.findings == []


def test_undeclared_se_z_mismatch_stays_medium_apparent_and_has_one_finding() -> None:
    check = QuantitativeCheck(
        claim_or_metric="Reported Z=2.44 vs two-group difference from reported standard errors",
        data_used="paper.pdf",
        procedure="REC-02+SE",
        recomputed_result="Z_from_reported_SE=5.07; p_two_sided=3.98e-07",
        published_result="Z=2.44; p=0.014",
        difference="2.63 Z units",
        conclusion="The variance estimator is undeclared; no confirmed discrepancy is claimed.",
        status="discrepancy",
        execution_id="exec-1",
        comparability="not_equivalent",
        calculation_method="difference from reported standard errors",
    )
    dossier = _dossier([check])
    dossier.findings.extend(
        [
            Finding(
                finding_type="confirmed_error",
                statement="Published Z statistic is wrong (2.44 vs 5.07).",
                severity="high",
                origin="reviewer",
            ),
            Finding(
                finding_type="apparent_discrepancy",
                statement="Unclear Z-test statistic for the reported frequency difference.",
                severity="low",
                origin="reviewer",
            ),
        ]
    )

    classify_findings(dossier)

    assert len(dossier.findings) == 1
    assert dossier.findings[0].finding_type == "apparent_discrepancy"
    assert dossier.findings[0].severity == "medium"
    assert "2.44" in dossier.findings[0].statement
