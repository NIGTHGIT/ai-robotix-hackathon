"""Reporting hygiene: final rationale notes, same-magnitude comparisons, applicability."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import openpyxl

from data_checker import inspect_paper_assets
from decision import contexts_comparable
from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    EvidenceChunk,
    EvidenceRecovery,
    Finding,
    ReportingGaps,
    ReviewDossier,
    SampleDiscrepancyRecord,
    SubClaimCheck,
)
from precision import (
    audit_supplement_references,
    classify_findings,
    derive_questions_from_findings,
    normalize_reporting_gaps,
)
from validate_outputs import _mixed_language, validate_dossier
from verifier import _source_not_evidence, finalize_verdict_rationale


def _chunk(text: str, *, chunk_id: str = "p1::paper.pdf::p1::c0", source_type: str = "pdf", page: int | None = 1, section: str = "Results") -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=chunk_id,
        paper_id="p1",
        source_file="paper.pdf",
        source_type=source_type,  # type: ignore[arg-type]
        page=page if source_type == "pdf" else None,
        section=section,
        char_start=0,
        char_end=len(text),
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


def _citation(quote: str, **kwargs) -> Citation:
    return Citation(
        chunk_id="p1::paper.pdf::p1::c0",
        source_file="paper.pdf",
        location="PDF p. 1, Results",
        evidence_quote=quote,
        verified=kwargs.pop("verified", True),
        claim_supported=kwargs.pop("claim_supported", True),
        **kwargs,
    )


def test_rationale_finalization_is_idempotent_and_verdict_consistent():
    claim = ClaimCheck(
        claim_number=1,
        claim_text="c",
        verdict="Verified",
        rationale="A real substantive sentence. [Downgraded: no verified citation passed grounding check.]",
        citations=[_citation("q")],
    )
    finalize_verdict_rationale(claim)
    first = claim.rationale
    finalize_verdict_rationale(claim)

    assert claim.rationale == first
    assert "Downgraded" not in claim.rationale
    assert "A real substantive sentence." in claim.rationale

    sub = SubClaimCheck(
        subclaim_id="1a",
        text="s",
        verdict="Verified",
        rationale="[Degradada: ninguna cita superó respaldo.] The estimate is 0.5.",
        citations=[_citation("estimate 0.5")],
    )
    finalize_verdict_rationale(sub)
    assert "Degradada" not in sub.rationale
    assert sub.rationale.strip()


def test_verified_claim_never_keeps_pending_subclaim_note():
    claim = ClaimCheck(
        claim_number=1,
        claim_text="c",
        verdict="Verified",
        rationale="[Compuesta: 1/3 verificadas] [Compuesta: ninguna verificada] The final text.",
    )
    finalize_verdict_rationale(claim)
    assert "quedan subafirmaciones" not in claim.rationale.lower()
    assert "compuesta" not in claim.rationale.lower()


def test_title_only_quote_is_not_result_evidence():
    chunk = _chunk(
        "Figure 1\nIncidence of Type 2 Diabetes According to Genotype Score\nP<0.001",
    )
    reason = _source_not_evidence(
        chunk,
        "The incidence of diabetes increases significantly with the genotype score (P<0.001).",
        "Incidence of Type 2 Diabetes According to Genotype Score",
    )
    assert reason is not None
    assert "título" in reason


def test_introductory_bound_is_not_compared_with_unrelated_result():
    assert contexts_comparable(
        "at most 50% of patients are curable with systemic therapy",
        "weighted sensitivity was 55% across cancer types",
        require_two_topics=True,
        require_specific_role=True,
    ) is False
    assert contexts_comparable(
        "weighted sensitivity was 70%",
        "weighted sensitivity was 55%",
        require_two_topics=True,
        require_specific_role=True,
    ) is True


def test_simplex_check_not_applied_to_non_distribution_table(tmp_path: Path):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Genes"
    sheet.append(["Gene", "Module", "Score"])
    for index in range(4):
        sheet.append([f"G{index}", index, 0.2])
    workbook.save(tmp_path / "genes.xlsx")

    assets = inspect_paper_assets(tmp_path)
    assert not [e for e in assets["executions"] if e["operation"] == "excel_simplex_columns"]


def test_no_missing_evidence_finding_when_claim_has_accepted_citation():
    dossier = _dossier(
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_id="C1",
                claim_text="c",
                verdict="Verified",
                rationale="r",
                citations=[_citation("q", claim_supported=True)],
            )
        ],
        evidence_recovery=[
            EvidenceRecovery(claim_id="C1", claim_text="c", outcome="insufficient_evidence", explanation="not found")
        ],
    )
    classify_findings(dossier)
    assert not any("Sin evidencia verificable" in finding.statement for finding in dossier.findings)


def test_critic_sample_size_line_is_dropped_when_resolved():
    dossier = _dossier(
        sample_discrepancies=[SampleDiscrepancyRecord(classification="clarified")],
        reporting_gaps=ReportingGaps(
            documented_problems=["[Critic] Multiple differing sample sizes 2377 vs 2434 without clear explanation."]
        ),
    )
    normalize_reporting_gaps(dossier)
    assert not any(
        "[critic]" in item.lower() and "sample size" in item.lower()
        for item in dossier.reporting_gaps.experimental_design_limitations
    )


def test_equivalent_findings_merge_and_generate_one_question():
    dossier = _dossier(
        findings=[
            Finding(finding_type="confirmed_error", statement="The reported percentage 0.5 does not match 0.6.", severity="high", confidence="High", evidence_source="table_3", locations=["p. 2"]),
            Finding(finding_type="confirmed_error", statement="The reported percentage 0.5 does not match 0.6", severity="high", confidence="High", evidence_source="table_3", locations=["p. 2"]),
        ]
    )
    classify_findings(dossier)
    assert len(dossier.findings) == 1

    derive_questions_from_findings(dossier)
    assert len(dossier.questions_for_authors) == 1


def test_supplement_notice_only_when_referenced():
    dossier = _dossier()
    audit_supplement_references(dossier, [_chunk("The cohort included 50 participants.")])
    assert not any(
        "supplement" in item.lower() or "appendix" in item.lower()
        for item in dossier.reporting_gaps.missing_information
    )

    dossier = _dossier()
    audit_supplement_references(dossier, [_chunk("Details are in the Supplementary Appendix.", page=5)])
    assert any(
        "Supplementary Appendix" in item and "p. 5" in item
        for item in dossier.reporting_gaps.missing_information
    )


def test_run_metadata_is_not_missing_paper_information():
    dossier = _dossier(
        reporting_gaps=ReportingGaps(
            missing_information=["Initial prompt context selected 0 chunks and omitted 10 chunks."]
        )
    )
    normalize_reporting_gaps(dossier)
    assert not any("Initial prompt context" in item for item in dossier.reporting_gaps.missing_information)


def test_mixed_language_question_fails_the_validator(tmp_path: Path):
    assert _mixed_language("¿Pueden aclarar la diferencia aparente: The paper's abstract states 70%?") is True
    assert _mixed_language("Could you clarify the denominator used in Table 2?") is False

    dossier = _dossier(
        questions_for_authors=["¿Pueden aclarar la diferencia aparente: The paper's abstract states 70%?"]
    )
    problems = validate_dossier(dossier, tmp_path)
    assert any("mixes languages" in problem for problem in problems)
