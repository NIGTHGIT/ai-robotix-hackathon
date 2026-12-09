"""Phase 16 regressions: structured provenance, sub-claim recovery, applicability, benchmark."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import precision as precision_module
from benchmark import compare_benchmarks, run_benchmark
from data_checker import _record_execution, inspect_paper_assets
from eval_center import _make_pdf
from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    EvidenceChunk,
    ExecutionRecord,
    QuantitativeCheck,
    ReportingGaps,
    ReviewDossier,
    SubClaimCheck,
)
from precision import (
    build_three_level_verification,
    recover_subclaim_evidence,
    validate_dossier_consistency,
)
from stability import compute_stability_metrics
from verifier import verify_dossier_grounding


def _chunk(
    text: str,
    *,
    chunk_id: str = "p1::paper.pdf::p1::c0",
    source_type: str = "pdf",
    page: int | None = 1,
    section: str = "Results",
    source_file: str = "paper.pdf",
    line_start: int | None = None,
    line_end: int | None = None,
) -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=chunk_id,
        paper_id="p1",
        source_file=source_file,
        source_type=source_type,  # type: ignore[arg-type]
        page=page if source_type == "pdf" else None,
        section=section,
        char_start=0,
        char_end=len(text),
        line_start=line_start,
        line_end=line_end,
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
        recommendation_rationale="r",
    )
    base.update(overrides)
    return ReviewDossier(**base)


def _qc(**overrides) -> QuantitativeCheck:
    base = dict(
        claim_or_metric="metric",
        data_used="data/table.csv",
        procedure="sum cases",
        calculation_method="sum(cases)",
        recomputed_result="255",
        published_result="255",
        difference="0",
        conclusion="verified",
        status="verified",
        category="quantitative",
    )
    base.update(overrides)
    return QuantitativeCheck(**base)


def _record(**overrides) -> ExecutionRecord:
    base = dict(
        execution_id="EX-abc1234567",
        source_file="data/table.csv",
        input_hash="deadbeef",
        operation="chi2_contingency_2xn",
        parameters={"column": "cases"},
        output={"total": 255},
        execution_timestamp="2026-12-08T00:00:00+00:00",
        software_version="test",
        execution_status="success",
    )
    base.update(overrides)
    return ExecutionRecord(**base)


# 1. Structured provenance of deterministic operations.


def test_execution_records_are_structured_and_stable():
    executions: list[dict] = []
    first = _record_execution(
        executions,
        source_file="data/table.csv",
        file_bytes=b"a,b\n1,2\n",
        operation="sum_column",
        parameters={"column": "b"},
        output={"total": 3},
    )
    again = _record_execution(
        executions,
        source_file="data/table.csv",
        file_bytes=b"a,b\n1,2\n",
        operation="sum_column",
        parameters={"column": "b"},
        output={"total": 3},
    )

    assert first == again
    assert len(executions) == 1
    record = executions[0]
    for field in (
        "execution_id",
        "source_file",
        "input_hash",
        "operation",
        "parameters",
        "output",
        "execution_timestamp",
        "software_version",
        "execution_status",
        "limitations",
    ):
        assert field in record
    assert record["input_hash"]
    assert record["software_version"]


def test_input_hash_changes_with_input_bytes():
    executions: list[dict] = []
    id_a = _record_execution(
        executions, source_file="data/table.csv", file_bytes=b"a,b\n1,2\n", operation="sum", output={"total": 3}
    )
    id_b = _record_execution(
        executions, source_file="data/table.csv", file_bytes=b"a,b\n1,5\n", operation="sum", output={"total": 6}
    )
    assert id_a != id_b
    assert executions[0]["input_hash"] != executions[1]["input_hash"]


def test_real_csv_inspection_registers_traceable_executions(tmp_path: Path):
    paper = tmp_path / "paper"
    paper.mkdir()
    (paper / "counts.csv").write_text("group,cases,at_risk\nA,10,100\nB,20,200\n", encoding="utf-8")
    (paper / "peer_review.csv").write_text("group,cases,at_risk\nX,1,2\n", encoding="utf-8")

    assets = inspect_paper_assets(paper)
    executions = assets["executions"]

    assert executions
    chi2_records = [e for e in executions if e["operation"] == "chi2_contingency_2xn"]
    assert chi2_records
    record = chi2_records[0]
    assert record["source_file"] == "counts.csv"
    assert record["output"]["cases"] == 30
    assert record["output"]["at_risk"] == 300
    assert record["input_hash"]
    # Prohibited third-party assessments are never touched by the engine.
    assert all("peer_review" not in e["source_file"] for e in executions)


def test_execution_records_materialize_quantitative_checks():
    from precision import quantitative_checks_from_executions

    recalculation = _record(
        operation="chi2_contingency_2xn",
        output={"cases": 30, "at_risk": 300, "chi2": 12.5, "p": 0.0004, "positive_lrs": [1.2]},
    )
    consistency = _record(
        execution_id="EX-ci00000000",
        operation="ci_bounds_consistency",
        output={"checked": 6, "failed": 0},
    )
    checks = quantitative_checks_from_executions([recalculation, consistency])
    by_execution = {check.execution_id: check for check in checks}

    assert by_execution["EX-abc1234567"].category == "quantitative"
    assert "chi2=12.5" in by_execution["EX-abc1234567"].recomputed_result
    assert by_execution["EX-ci00000000"].category == "structural"


def test_model_cannot_fabricate_execution_records():
    from precision import finalize_dossier

    fabricated = _record(execution_id="EX-fabricated1")
    dossier = _dossier(
        data_and_code_check=DataCodeCheck(
            quantitative_checks=[_qc(execution_id="EX-fabricated1")],
            execution_records=[fabricated],
        )
    )
    chunk = _chunk("The cohort included 50 participants.")

    finalize_dossier(dossier, [chunk], {})

    assert dossier.data_and_code_check.execution_records == []
    level3 = {level.level: level for level in dossier.verification_levels}["independent_recalculation"]
    assert level3.performed is False


# 2. Level 3 requires a linked, real execution.


def test_level3_requires_linked_execution_record():
    def levels(qc: QuantitativeCheck, records: list[ExecutionRecord]) -> dict:
        dossier = _dossier(data_and_code_check=DataCodeCheck(quantitative_checks=[qc], execution_records=records))
        build_three_level_verification(dossier, {})
        return {level.level: level for level in dossier.verification_levels}

    traced = levels(_qc(execution_id="EX-abc1234567"), [_record()])
    assert traced["independent_recalculation"].performed is True
    assert "EX-abc1234567" in traced["independent_recalculation"].provenance

    no_execution = levels(_qc(execution_id=None), [_record()])
    assert no_execution["independent_recalculation"].performed is False

    broken = levels(_qc(execution_id="EX-abc1234567"), [_record(execution_status="error")])
    assert broken["independent_recalculation"].performed is False

    wrong_output = levels(_qc(execution_id="EX-abc1234567", recomputed_result="999"), [_record()])
    assert wrong_output["independent_recalculation"].performed is False

    wrong_source = levels(_qc(execution_id="EX-abc1234567", data_used="data/other.csv"), [_record()])
    assert wrong_source["independent_recalculation"].performed is False


# 3. Level 2 applicability: missing data is not a failure.


def test_level2_applicability_does_not_penalize_missing_data():
    dossier = _dossier(
        evidence_check=[
            ClaimCheck(claim_number=1, claim_text="c", verdict="Cannot be assessed", rationale="r")
        ]
    )
    build_three_level_verification(dossier, {})
    level2 = {level.level: level for level in dossier.verification_levels}["quantitative_consistency"]
    controls = {control.control_id: control for control in level2.controls}

    assert controls["L2-PCT"].applicability == "not_applicable"
    assert controls["L2-PCT"].status == "not_evaluated"
    assert all(control.status != "failed" for control in level2.controls)
    assert level2.performed is False


def test_level2_counts_evaluated_controls_when_data_is_available():
    dossier = _dossier(
        evidence_check=[
            ClaimCheck(claim_number=1, claim_text="c", verdict="Verified", rationale="r")
        ]
    )
    assets = {
        "csv_checks": ["data/table.csv: 3 data rows, columns=['n', 'pct']"],
        "generic_checks": ["PASS: data/table.csv all 3 estimates fall within reported confidence intervals."],
    }
    build_three_level_verification(dossier, assets)
    level2 = {level.level: level for level in dossier.verification_levels}["quantitative_consistency"]
    controls = {control.control_id: control for control in level2.controls}

    assert level2.performed is True
    assert controls["L2-CI"].status == "passed"
    assert controls["L2-SUP"].applicability == "applicable"


# 4. Sub-claim recovery: literal quotes only; paraphrases stay rejected.


def test_subclaim_recovery_accepts_only_literal_quotes():
    chunk = _chunk(
        "The genotype score was associated with incident diabetes (odds ratio 1.12 per allele)."
    )
    dossier = _dossier(
        evidence_check=[
            ClaimCheck(
                claim_id="C1",
                claim_number=1,
                claim_text="The genotype score is related to diabetes risk.",
                verdict="Cannot be assessed",
                scientific_status="PARTIALLY_SUPPORTED",
                rationale="r",
                subclaims=[
                    SubClaimCheck(
                        subclaim_id="",
                        text="Genotype score was associated with incident diabetes.",
                        verdict="Cannot be assessed",
                        rationale="s",
                        citations=[],
                    )
                ],
            )
        ]
    )

    recover_subclaim_evidence(dossier, [chunk])
    sub = dossier.evidence_check[0].subclaims[0]

    assert sub.subclaim_id
    assert sub.verdict == "Verified"
    assert len(sub.citations) == 1
    assert sub.citations[0].verified is True
    assert sub.citations[0].match_type == "literal"
    assert dossier.evidence_check[0].verdict == "Verified"


def test_semantic_proposal_is_never_promoted_to_citation():
    chunk = _chunk("The cohort included 50 participants from two centers.")
    dossier = _dossier(
        evidence_check=[
            ClaimCheck(
                claim_id="C1",
                claim_number=1,
                claim_text="Genotype score predicts diabetes.",
                verdict="Cannot be assessed",
                rationale="r",
                subclaims=[
                    SubClaimCheck(
                        subclaim_id="",
                        text="Genotype score predicts diabetes.",
                        verdict="Cannot be assessed",
                        rationale="s",
                        citations=[],
                    )
                ],
            )
        ]
    )
    original = precision_module.SEMANTIC_RETRIEVER
    precision_module.SEMANTIC_RETRIEVER = lambda query, chunks, limit: [
        {"chunk": chunk, "quote": "genotype score strongly determines diabetes", "score": 0.99}
    ]
    try:
        recover_subclaim_evidence(dossier, [chunk])
    finally:
        precision_module.SEMANTIC_RETRIEVER = original

    sub = dossier.evidence_check[0].subclaims[0]
    assert sub.verdict == "Cannot be assessed"
    assert sub.citations == []
    rejected = [c for c in dossier.evidence_check[0].candidate_evidences if c.state == "REJECTED"]
    assert rejected
    assert rejected[0].match_type == "semantic"
    assert "Paráfrasis" in rejected[0].rejection_reason


# 5. Incorrect locations cannot become supported claims.


def test_incorrect_location_cannot_produce_supported_claim():
    chunk = _chunk("The mortality rate was 12.4% overall.", page=3)
    citation = Citation(
        chunk_id=chunk.chunk_id,
        source_file="paper.pdf",
        location="PDF p. 7, Results",
        evidence_quote="mortality rate was 12.4%",
        pdf_page=7,
    )
    dossier = _dossier(
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="The mortality rate was 12.4%.",
                verdict="Verified",
                scientific_status="SUPPORTED",
                rationale="r",
                citations=[citation],
            )
        ]
    )

    verified, _ = verify_dossier_grounding(dossier, {chunk.chunk_id: chunk})
    check = verified.evidence_check[0]

    assert len(check.citations) == 1  # literal text exists
    assert check.citations[0].location_correct is False
    assert check.citations[0].claim_supported is False
    assert check.verdict == "Cannot be assessed"


# 6. Reproducible benchmark: repetitions, variability, version comparison.


def _tiny_collection(tmp_path: Path) -> Path:
    collection = tmp_path / "collection"
    paper = collection / "p1"
    paper.mkdir(parents=True)
    _make_pdf(paper / "paper.pdf", ["The cohort included 50 participants. Mortality was 10%."])
    (paper / "README.md").write_text("A small synthetic study with 50 participants.", encoding="utf-8")
    return collection


def test_benchmark_repetitions_record_everything_and_compare_versions(tmp_path: Path):
    collection = _tiny_collection(tmp_path)
    record = run_benchmark(collection, tmp_path / "bench", repeats=2, dry_run=True)

    assert record["schema"] == "paperaudit.benchmark.v1"
    for field in (
        "engine_version",
        "git_commit",
        "model",
        "provider",
        "generation_params",
        "prompt_version",
        "documents_hash",
        "run_config",
        "repetitions",
        "variability",
        "measurement_kind",
    ):
        assert field in record
    assert len(record["repetitions"]) == 2
    assert record["variability"]["cost_usd"]["stdev"] == 0.0  # dry-run is deterministic
    assert record["measurement_kind"]["cost_usd"] == "estimated_from_token_pricing"
    assert (tmp_path / "bench" / "benchmark.json").is_file()
    assert (tmp_path / "bench" / "benchmark.md").is_file()

    # Same documents and configuration, different engine version: comparable.
    changed_code = json.loads(json.dumps(record))
    changed_code["engine_version"] = "2099-01-01.future"
    changed_code["git_commit"] = "deadbeef"
    comparison = compare_benchmarks(record, changed_code)
    assert comparison["comparable"] is True
    assert comparison["code_changed"] is True
    assert comparison["deltas"]["verified_claims"]["delta"] == 0.0

    # Different documents: not comparable.
    changed_docs = json.loads(json.dumps(record))
    changed_docs["documents_hash"] = "different"
    assert compare_benchmarks(record, changed_docs)["comparable"] is False


def test_stability_metrics_expose_all_requested_dimensions(tmp_path: Path):
    collection = _tiny_collection(tmp_path)
    run_benchmark(collection, tmp_path / "bench", repeats=2, dry_run=True)
    rep_dirs = [tmp_path / "bench" / "rep-01", tmp_path / "bench" / "rep-02"]

    metrics = compute_stability_metrics(rep_dirs, ["rep-01", "rep-02"])

    for key in (
        "verdict_consistency",
        "subclaim_stability",
        "evidence_stability",
        "recommendation_agreement",
        "confidence_variance",
        "question_count_variation",
        "cost_variation",
        "time_variation",
    ):
        assert key in metrics


# 7. Summary audit still runs after the new pipeline stages.


def test_summary_audit_runs_on_pipeline_output():
    dossier = _dossier(
        summary="Mortality was 40%.",
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Mortality was 12%.",
                verdict="Verified",
                scientific_status="SUPPORTED",
                rationale="r",
                citations=[
                    Citation(
                        chunk_id="p1::paper.pdf::p1::c0",
                        source_file="paper.pdf",
                        location="PDF p. 1, Results",
                        evidence_quote="Mortality was 12%.",
                        verified=True,
                    )
                ],
            )
        ],
    )
    validate_dossier_consistency(dossier)
    assert dossier.summary == "Mortality was 40%."
    assert any(ic.discrepancy_type for ic in dossier.internal_contradictions)
