"""Precision ledger regression tests: classification and collection aggregation."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from models import Citation, DataCodeCheck, EvidenceChunk, Finding, ReportingGaps, ReviewDossier
from precision import build_verification_register, classify_findings
from reviewer import build_collection_summary
from verifier import verify_precision_citations


def _dossier(paper_id: str = "p") -> ReviewDossier:
    return ReviewDossier(
        paper_id=paper_id,
        summary="Minimal dossier for ledger tests.",
        main_claims=[],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Accept",
        confidence="High",
        recommendation_rationale="Test fixture.",
    )


def test_no_analysis_code_is_computational_not_performed() -> None:
    dossier = build_verification_register(
        _dossier(),
        {"r_and_code_checks": ["No analysis code supplied; full computational reproduction cannot be assessed."]},
    )
    record = dossier.verification_register.records[0]
    assert record.category == "computational"
    assert record.status == "not_performed"
    assert record.finding_type == "insufficient_evidence"
    summary = dossier.verification_register.summary
    assert summary.not_performed == 1
    assert summary.executed == 0
    assert summary.by_category["computational"]["not_performed"] == 1


def test_r_data_inventory_remains_structural() -> None:
    dossier = build_verification_register(
        _dossier(),
        {"r_and_code_checks": ["data/cohort.RData: R data (2.0 KB) objects=[cohort(10x3)]"]},
    )
    record = dossier.verification_register.records[0]
    assert record.category == "structural"
    # Inventory lines are kept but are not counted as satisfactory checks.
    assert record.status == "informational"
    assert dossier.verification_register.summary.informational == 1
    assert dossier.verification_register.summary.satisfactory == 0


def test_collection_summary_aggregates_precision_register() -> None:
    dossier = build_verification_register(
        _dossier("paper_a"),
        {"r_and_code_checks": ["No analysis code supplied; full computational reproduction cannot be assessed."]},
    )
    summary = build_collection_summary("collection", [dossier])
    assert summary.verification_overview["total"] == 1
    assert summary.verification_overview["not_performed"] == 1
    assert summary.verification_overview["execution_errors"] == 0


def test_precision_grounding_drops_paraphrased_quotes_and_keeps_literal_ones() -> None:
    chunk = EvidenceChunk(
        chunk_id="p::data/table.csv::L1-4",
        paper_id="p",
        source_file="data/table.csv",
        source_type="csv",
        text="study_controls_frequency,0.10\n0.73\n0.16",
        line_start=1,
        line_end=4,
    )
    dossier = _dossier()
    dossier.findings = [
        Finding(
            finding_type="apparent_discrepancy",
            statement="Study controls sum to 0.990.",
            citations=[
                Citation(
                    chunk_id=chunk.chunk_id,
                    source_file=chunk.source_file,
                    location="L1-4",
                    evidence_quote="study_controls_frequency sums to 0.990",
                    verified=True,
                ),
                Citation(
                    chunk_id=chunk.chunk_id,
                    source_file=chunk.source_file,
                    location="L1-4",
                    evidence_quote="study_controls_frequency",
                    verified=False,
                ),
                Citation(
                    chunk_id=chunk.chunk_id,
                    source_file=chunk.source_file,
                    location="L1-4",
                    evidence_quote="study_controls_frequency",
                    verified=False,
                ),
            ],
        )
    ]
    verify_precision_citations(dossier, {chunk.chunk_id: chunk})
    citations = dossier.findings[0].citations
    assert len(citations) == 1
    assert citations[0].verified is True
    assert citations[0].evidence_quote == "study_controls_frequency"
    assert citations[0].text_exists is True


def test_rounding_issue_is_not_a_methodological_limitation_and_is_deduplicated() -> None:
    statement = "Minor rounding discrepancy in study controls allele frequency sum (0.990 vs 1.000)."
    dossier = _dossier("paper_b")
    dossier.findings = [
        Finding(
            finding_type="methodological_limitation",
            statement=statement,
            severity="low",
            confidence="High",
            origin="reviewer",
        ),
        Finding(
            finding_type="apparent_discrepancy",
            statement=statement,
            severity="low",
            confidence="High",
            origin="deterministic",
        ),
    ]
    classified = classify_findings(dossier)
    assert len(classified.findings) == 1
    assert classified.findings[0].finding_type == "apparent_discrepancy"
    # IDs are content-derived (stable across runs), not positional.
    assert classified.findings[0].finding_id.startswith("F-")
    rerun = classify_findings(dossier.model_copy(deep=True))
    assert rerun.findings[0].finding_id == classified.findings[0].finding_id
