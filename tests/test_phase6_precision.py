"""Phase 6 tests: scientific precision, statistical guards, deduplication, 3-level verification, sample discrepancies, indicators, and editorial recommendations."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    EvidenceChunk,
    ExecutionRecord,
    Finding,
    QuantitativeCheck,
    ReportingGaps,
    ReviewDossier,
    SampleSizeInvestigation,
    SubClaimCheck,
)
from precision import (
    build_three_level_verification,
    classify_sample_discrepancies,
    refine_editorial_recommendation_and_questions,
)
from stability import compute_dossier_indicators, deduplicate_semantic_claims
from verifier import (
    classify_statistical_domain,
    detect_statistical_misinterpretation,
    verify_dossier_grounding,
)


def _chunk(cid: str, src: str, page: int | None, section: str, text: str) -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=cid,
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        source_file=src,
        source_type="pdf" if src.endswith(".pdf") else "csv",
        page=page,
        section=section,
        text=text,
    )


def test_1_statistical_domain_separation_and_nonsig_guard():
    assert classify_statistical_domain("Odds ratio was 1.12 per risk allele.") == "association"
    assert classify_statistical_domain("C-statistic was 0.900 for clinical factors.") == "discrimination"
    assert classify_statistical_domain("Calibration Hosmer-Lemeshow p=0.42.") == "calibration"
    assert classify_statistical_domain("Net reclassification improvement beyond clinical risk factors.") == "incremental_utility"

    # Meigs 2008 pattern: numeric 0.900 -> 0.901 (p=0.49) cannot be claimed as statistically significant
    c = _chunk(
        "m::p1::c0",
        "paper.pdf",
        1,
        "Results",
        "Adding genotype score changed C statistic from 0.900 to 0.901 (p=0.49).",
    )
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["Genotype score significantly improved clinical prediction."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Genotype score significantly improved clinical prediction.",
                verdict="Verified",
                rationale="r",
                citations=[
                    Citation(
                        chunk_id=c.chunk_id,
                        source_file="paper.pdf",
                        location="p1",
                        evidence_quote="changed C statistic from 0.900 to 0.901 (p=0.49)",
                    )
                ],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="High",
        recommendation_rationale="r",
    )
    verified, _ = verify_dossier_grounding(dos, {c.chunk_id: c})
    chk = verified.evidence_check[0]
    assert chk.non_significant_guard_triggered is True
    assert chk.verdict == "Contradicted"
    assert chk.scientific_status == "CONTRADICTED"


def test_2_meigs_limited_model_generalization_guard():
    c = _chunk(
        "m::p5::c0",
        "paper.pdf",
        5,
        "Results",
        "The genotype score improved discrimination when added to a model with sex alone (p=0.01).",
    )
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["Genotype score improves prediction beyond common clinical risk factors."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Genotype score improves prediction beyond common clinical risk factors.",
                verdict="Verified",
                rationale="r",
                citations=[
                    Citation(
                        chunk_id=c.chunk_id,
                        source_file="paper.pdf",
                        location="p5",
                        evidence_quote="improved discrimination when added to a model with sex alone",
                    )
                ],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="r",
    )
    verified, _ = verify_dossier_grounding(dos, {c.chunk_id: c})
    chk = verified.evidence_check[0]
    assert chk.scientific_status == "PARTIALLY_SUPPORTED"
    assert chk.verdict == "Cannot be assessed"


def test_numeric_mismatch_in_subclaim_is_not_promoted_back_to_verified():
    c = _chunk(
        "m::table3::c0",
        "paper.pdf",
        8,
        "Results",
        "Genotype score odds ratio 1.11 (95% CI 1.05 to 1.17).",
    )
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["The genotype score is associated with diabetes risk."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="The genotype score is associated with diabetes risk.",
                verdict="Verified",
                rationale="The result is reported in Table 3.",
                subclaims=[
                    SubClaimCheck(
                        subclaim_id="1a",
                        text="The odds ratio was 1.12 (95% CI 1.07 to 1.17).",
                        verdict="Verified",
                        rationale="Odds ratio 1.12 and interval 1.07 to 1.17.",
                        citations=[
                            Citation(
                                chunk_id=c.chunk_id,
                                source_file="paper.pdf",
                                location="PDF p. 8, Table 3",
                                evidence_quote=c.text,
                            )
                        ],
                    )
                ],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="r",
    )

    verified, _ = verify_dossier_grounding(dos, {c.chunk_id: c})

    assert verified.evidence_check[0].subclaims[0].verdict == "Cannot be assessed"
    assert "1.12" not in verified.evidence_check[0].subclaims[0].rationale
    assert "no respalda todas las cifras" in verified.evidence_check[0].subclaims[0].rationale


def test_3_semantic_deduplication_merges_equivalent_and_preserves_distinct():
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["c1", "c2", "c3"],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Genotype score does not significantly improve the clinical model.",
                verdict="Verified",
                scientific_status="SUPPORTED",
                statistical_domain="incremental_utility",
                rationale="r1",
            ),
            ClaimCheck(
                claim_number=2,
                claim_text="Adding genotype score does not significantly improve clinical model.",
                verdict="Verified",
                scientific_status="SUPPORTED",
                statistical_domain="incremental_utility",
                rationale="r2",
            ),
            ClaimCheck(
                claim_number=3,
                claim_text="CancerSEEK median sensitivity was 70%.",
                verdict="Verified",
                scientific_status="SUPPORTED",
                statistical_domain="discrimination",
                rationale="r3",
            ),
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="High",
        recommendation_rationale="r",
    )
    deduplicate_semantic_claims(dos)
    assert len(dos.evidence_check) == 2
    assert dos.claim_changelog is not None
    assert len(dos.claim_changelog.merged_claims) == 1


def test_4_independent_dossier_indicators_separate_cits_from_claims():
    c = _chunk("p::p1::c0", "paper.pdf", 1, "Results", "Median sensitivity was 70% across eight cancers.")
    c.paper_id = "02_Cohen_2018_CancerSEEK"
    dos = ReviewDossier(
        paper_id="02_Cohen_2018_CancerSEEK",
        summary="s",
        main_claims=["c1", "c2"],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Median sensitivity was 70% across eight cancers.",
                verdict="Verified",
                rationale="r1",
                citations=[Citation(chunk_id=c.chunk_id, source_file="paper.pdf", location="p1", evidence_quote="Median sensitivity was 70% across eight cancers")],
            ),
            ClaimCheck(
                claim_number=2,
                claim_text="Screen-detected asymptomatic sensitivity was 95%.",
                verdict="Verified",
                rationale="r2",
                citations=[Citation(chunk_id=c.chunk_id, source_file="paper.pdf", location="p1", evidence_quote="Fabricated 95% screen-detected quote")],
            ),
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="r",
    )
    verified, _ = verify_dossier_grounding(dos, {c.chunk_id: c})
    ind = compute_dossier_indicators(verified)
    assert ind.total_claims == 2
    assert ind.supported_claims == 1
    assert ind.not_assessable_claims == 1
    # Proposed references include the rejected candidate; only one is verified.
    assert ind.total_references == 2
    assert ind.located_references == 2
    assert ind.verified_references == 1
    assert ind.directly_supporting_claims == 1


def test_5_three_level_verification_and_sample_discrepancies():
    dos = ReviewDossier(
        paper_id="01_Meigs_2008_Type_2_Diabetes",
        summary="s",
        main_claims=["c1"],
        evidence_check=[
            ClaimCheck(claim_number=1, claim_text="c1", verdict="Verified", scientific_status="SUPPORTED", rationale="r")
        ],
        data_and_code_check=DataCodeCheck(
            verified=["data/table_3_model_discrimination.csv"],
            execution_records=[
                ExecutionRecord(
                    execution_id="EX-figure1b0001",
                    source_file="data/figure_1b.csv",
                    input_hash="1234abcd",
                    operation="chi2_contingency_2xn",
                    parameters={"column": "cases"},
                    output={"total": 255},
                    execution_timestamp="2026-12-08T00:00:00+00:00",
                    software_version="test",
                    execution_status="success",
                )
            ],
            quantitative_checks=[
                QuantitativeCheck(
                    claim_or_metric="Incident cases",
                    data_used="data/figure_1b.csv",
                    procedure="Sum counts",
                    recomputed_result="255",
                    published_result="255",
                    difference="0",
                    conclusion="Exact match",
                    status="verified",
                    category="quantitative",
                    population="2434 participants",
                    calculation_method="sum(cases)",
                    execution_id="EX-figure1b0001",
                )
            ],
        ),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["What is the cohort size?", "What is the cohort size in Table 1?"],
        recommendation="Minor revision",
        confidence="High",
        recommendation_rationale="Base.",
        sample_size_investigations=[
            SampleSizeInvestigation(population="Included cohort", sample_size="2377", location="p1", analysis_use="Baseline genotyped", assessment="different_populations"),
            SampleSizeInvestigation(population="Follow-up pool", sample_size="2434", location="Figure 1B", analysis_use="All participants at risk", assessment="different_populations"),
            SampleSizeInvestigation(population="Incident cases", sample_size="255", location="Figure 1B", analysis_use="Diabetes events", assessment="different_populations"),
        ],
    )
    build_three_level_verification(dos, {"csv_checks": ["PASS: data/figure_1b.csv total cases 255"], "r_and_code_checks": ["No code supplied"]})
    assert len(dos.verification_levels) == 4
    assert [lvl.level for lvl in dos.verification_levels] == [
        "documental_validation",
        "quantitative_consistency",
        "independent_recalculation",
        "computational_reproduction",
    ]
    assert dos.verification_levels[0].performed is True
    assert dos.verification_levels[2].performed is True
    assert dos.verification_levels[3].performed is False
    assert dos.verification_levels[3].status == "not_reproducible"
    assert "no se suministró código ejecutable" in dos.verification_levels[3].method.lower()

    # Without an execution record, the same documented check is not a recalculation.
    dos.data_and_code_check.execution_records = []
    dos.data_and_code_check.quantitative_checks[0].execution_id = None
    build_three_level_verification(dos, {"csv_checks": ["PASS: data/figure_1b.csv"], "r_and_code_checks": ["No code supplied"]})
    assert dos.verification_levels[2].performed is False
    assert dos.verification_levels[2].status == "not_performed"

    # A supplied table alone is not an independent recalculation.
    no_recalculation = ReviewDossier(
        paper_id="table-only", summary="s", main_claims=["c"],
        evidence_check=[], data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(), questions_for_authors=[],
        recommendation="Minor revision", confidence="Low", recommendation_rationale="r",
    )
    build_three_level_verification(no_recalculation, {"csv_checks": ["PASS: data/table.csv"]})
    assert no_recalculation.verification_levels[2].performed is False

    build_three_level_verification(
        dos,
        {"csv_checks": ["data/figure_1b.csv"], "r_and_code_checks": ["code/analysis.py: code script (8 lines)"]},
    )
    assert dos.verification_levels[3].performed is False
    assert dos.verification_levels[3].status == "not_performed"
    assert "no ofrece aislamiento seguro" in dos.verification_levels[3].method.lower()

    classify_sample_discrepancies(dos)
    assert len(dos.sample_discrepancies) == 1
    assert dos.sample_discrepancies[0].classification == "clarified"
    assert set(dos.sample_discrepancies[0].sample_sizes) == {"2377", "2434", "255"}

    refine_editorial_recommendation_and_questions(dos)
    assert dos.recommendation == "Accept"
    assert dos.is_assisted_recommendation is True
    assert len(dos.questions_for_authors) == 1

