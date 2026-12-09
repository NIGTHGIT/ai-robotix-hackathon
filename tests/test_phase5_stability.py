"""Phase 5 tests: 12 regression cases, canonical claims, provenance, manifests, and 5-repeat stability."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from indexer import index_paper_folder
from models import (
    Citation,
    ClaimCheck,
    DataCodeCheck,
    ReportingGaps,
    ReviewDossier,
    RunManifest,
    SubClaimCheck,
)
from stability import (
    LLM_DETERMINISTIC_CONFIG,
    PROMPT_VERSION,
    build_canonical_claim_registry,
    classify_run_kind,
    compare_two_runs,
    compute_stability_metrics,
    run_stability_benchmark,
)
from verifier import _normalize, verify_dossier_grounding

PAPERS_DIR = ROOT / "data" / "AI_Robotix_Hackathon_Papers"


def _find_chunk(chunks: list, source_file: str, substring: str, page: int | None = None):
    norm_sub = _normalize(substring)
    for c in chunks:
        if c.source_file != source_file:
            continue
        if page is not None and c.page != page:
            continue
        if norm_sub in _normalize(c.text):
            return c
    raise AssertionError(f"Chunk not found: {source_file} p={page} substr={substring!r}")


def _make_single_claim_dossier(paper_id: str, claim_text: str, chunk, quote: str) -> ReviewDossier:
    return ReviewDossier(
        paper_id=paper_id,
        summary="Regression test summary.",
        main_claims=[claim_text],
        evidence_check=[
            ClaimCheck(
                claim_id="C1",
                claim_number=1,
                claim_text=claim_text,
                verdict="Verified",
                rationale="Grounded in indexed source.",
                citations=[
                    Citation(
                        chunk_id=chunk.chunk_id,
                        source_file=chunk.source_file,
                        location=f"p{chunk.page or 1}",
                        evidence_quote=quote,
                    )
                ],
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["Q?"],
        recommendation="Minor revision",
        confidence="High",
        recommendation_rationale="Test.",
    )


REGRESSION_CASES = [
    (
        "01_meigs_c_statistic",
        "01_Meigs_2008_Type_2_Diabetes",
        "data/table_3_model_discrimination.csv",
        None,
        "Clinical risk factors,0.900,0.880,0.919,0.901,0.881,0.920,0.49",
        "Clinical risk factors yielded C statistics of 0.900 and 0.901 with genotype score.",
    ),
    (
        "02_meigs_reclassification",
        "01_Meigs_2008_Type_2_Diabetes",
        "paper.pdf",
        5,
        "evaluated risk reclassification with the use of the genotype score",
        "Risk reclassification was evaluated using the genotype score.",
    ),
    (
        "03_cancerseek_median_70",
        "02_Cohen_2018_CancerSEEK",
        "paper.pdf",
        1,
        "positive in a median of 70% of the eight cancer types",
        "CancerSEEK tests were positive in a median of 70% of the eight cancer types.",
    ),
    (
        "04_cancerseek_weighted_55",
        "02_Cohen_2018_CancerSEEK",
        "paper.pdf",
        4,
        "sensitivity of CancerSEEK to be 55% among all eight cancer types",
        "Weighted CancerSEEK sensitivity was estimated to be 55% among all eight cancer types.",
    ),
    (
        "05_cancerseek_combined_biomarkers",
        "02_Cohen_2018_CancerSEEK",
        "paper.pdf",
        4,
        "combined protein biomarkers with genetic biomarkers to increase sensitivity",
        "CancerSEEK combined protein biomarkers with genetic biomarkers to increase sensitivity.",
    ),
    (
        "06_strittmatter_apoe4_freq",
        "03_Strittmatter_1993_APOE_Alzheimers",
        "paper.pdf",
        1,
        "apolipoprotein E type 4",
        "Apolipoprotein E type 4 allele (APOE-e4) frequency was assessed in late-onset familial Alzheimer disease.",
    ),
    (
        "07_strittmatter_beta_amyloid",
        "03_Strittmatter_1993_APOE_Alzheimers",
        "paper.pdf",
        3,
        "Antiserum to ApoE stained amyloid plaques in tissues from Alzheimer disease patients",
        "ApoE was localized in amyloid plaques of Alzheimer disease patients.",
    ),
    (
        "08_parsons_idh1_12pct",
        "04_Parsons_2008_Glioblastoma",
        "paper.pdf",
        1,
        "isocitrate dehydrogenase 1 (IDH1) in 12% of GBM patients",
        "IDH1 mutations were identified in 12% of GBM patients.",
    ),
    (
        "09_parsons_idh1_survival",
        "04_Parsons_2008_Glioblastoma",
        "data/figure_2_idh1_survival_summary.csv",
        None,
        "Mutant,11,3.8",
        "Patients with Mutant IDH1 (n=11) had median overall survival of 3.8 years.",
    ),
    (
        "10_mathys_six_cell_types",
        "05_Mathys_2019_Alzheimers_Single_Cell",
        "paper.pdf",
        5,
        "six major cell types",
        "Transcriptional signatures were analyzed across six major cell types.",
    ),
    (
        "11_mathys_excitatory_neurons",
        "05_Mathys_2019_Alzheimers_Single_Cell",
        "data/supplementary_table_02.xlsx",
        None,
        "Bulk p-value rank enrichment test for DEGs identified in snRNA data",
        "A bulk p-value rank enrichment test compared snRNA differential expression with bulk data.",
    ),
    (
        "12_mathys_sex_metadata",
        "05_Mathys_2019_Alzheimers_Single_Cell",
        "data/supplementary_table_01.xlsx",
        None,
        "self-reported sex",
        "Clinical metadata recorded self-reported sex (msex) alongside AD pathology burden.",
    ),
]


@pytest.mark.skipif(not PAPERS_DIR.is_dir(), reason="Sample papers directory not present")
@pytest.mark.parametrize(
    "case_id,paper_id,source_file,page,quote,claim_text",
    REGRESSION_CASES,
    ids=[c[0] for c in REGRESSION_CASES],
)
def test_12_regression_cases_grounded_and_abstain_on_fake(
    case_id: str,
    paper_id: str,
    source_file: str,
    page: int | None,
    quote: str,
    claim_text: str,
):
    """Verify real grounding on the 12 regression cases AND abstention when quote is fabricated."""
    chunks = index_paper_folder(PAPERS_DIR / paper_id)
    chunks_map = {c.chunk_id: c for c in chunks}
    chunk = _find_chunk(chunks, source_file, quote, page=page)

    dossier = _make_single_claim_dossier(paper_id, claim_text, chunk, quote)
    verified, stats = verify_dossier_grounding(dossier, chunks_map)

    assert stats["verified_citations"] == 1.0, f"{case_id} failed grounding"
    chk = verified.evidence_check[0]
    assert chk.verdict == "Verified"
    assert chk.scientific_status == "SUPPORTED"
    assert chk.citation_verification_status == "verified"
    assert chk.citations[0].evidence_id.startswith("EV-")
    assert chk.citations[0].content_hash
    assert chk.citations[0].support_relation == "direct_support"

    # Abstention condition: fabricated quote on the exact same chunk must be rejected
    fake_dossier = _make_single_claim_dossier(
        paper_id, claim_text, chunk, "Fabricated non-existent quote 99.9% p=0.0001"
    )
    abstained, fake_stats = verify_dossier_grounding(fake_dossier, chunks_map)
    assert fake_stats["verified_citations"] == 0.0
    assert abstained.evidence_check[0].verdict == "Cannot be assessed"
    assert abstained.evidence_check[0].scientific_status == "NOT_ASSESSABLE"
    assert abstained.evidence_check[0].citation_verification_status == "unverified"


def test_canonical_claim_registry_preserves_ids_and_never_merges_distinct_figures():
    d1 = ReviewDossier(
        paper_id="02_Cohen_2018_CancerSEEK",
        summary="s",
        main_claims=["CancerSEEK median sensitivity was 70%."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="CancerSEEK median sensitivity was 70%.",
                verdict="Verified",
                scientific_status="SUPPORTED",
                rationale="r",
            )
        ],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=["q"],
        recommendation="Minor revision",
        confidence="High",
        recommendation_rationale="r",
    )
    reg1 = build_canonical_claim_registry("02_Cohen_2018_CancerSEEK", d1)
    assert len(reg1) == 1
    cid1 = reg1[0].claim_id

    # Same claim with minor wording tweak aligns to same canonical ID,
    # whereas 55% weighted sensitivity MUST get a distinct canonical ID.
    d2 = d1.model_copy(deep=True)
    d2.evidence_check[0].claim_text = "Median sensitivity of CancerSEEK was 70%."
    d2.evidence_check.append(
        ClaimCheck(
            claim_number=2,
            claim_text="CancerSEEK weighted sensitivity was 55%.",
            verdict="Verified",
            scientific_status="SUPPORTED",
            rationale="r",
        )
    )
    reg2 = build_canonical_claim_registry("02_Cohen_2018_CancerSEEK", d2, existing_registry=reg1)
    assert reg2[0].claim_id == cid1
    assert reg2[1].claim_id != cid1


def test_overclaiming_and_subclaim_status_separation():
    from models import EvidenceChunk

    chunk = EvidenceChunk(
        chunk_id="04_SocSci::paper.pdf::p2::c0",
        paper_id="04_SocSci",
        source_file="paper.pdf",
        source_type="pdf",
        page=2,
        section="Results",
        text="Study hours correlated with GPA (r=0.41, p=0.002) among 120 students.",
    )
    dossier = ReviewDossier(
        paper_id="04_SocSci",
        summary="s",
        main_claims=["Study hours proved and caused higher GPA."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Study hours proved and caused higher GPA.",
                verdict="Verified",
                rationale="Causal claim.",
                citations=[
                    Citation(
                        chunk_id=chunk.chunk_id,
                        source_file="paper.pdf",
                        location="p2",
                        evidence_quote="Study hours correlated with GPA (r=0.41, p=0.002)",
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
    verified, stats = verify_dossier_grounding(dossier, {chunk.chunk_id: chunk})
    assert stats["verified_citations"] == 0.0
    assert verified.evidence_check[0].verdict == "Cannot be assessed"
    assert verified.evidence_check[0].scientific_status == "NOT_ASSESSABLE"


def test_run_manifest_distinguishes_fresh_replay_and_changes():
    base = RunManifest(
        run_id="r1",
        created_at_iso="2026-12-07T00:00:00Z",
        model="openai:gpt-4.1-mini",
        prompt_version=PROMPT_VERSION,
        config=LLM_DETERMINISTIC_CONFIG,
        documents_hash="abc123",
        chunks_hash="chk123",
    )
    assert classify_run_kind(base, [])[0] == "fresh"
    replay = base.model_copy(update={"run_id": "r2"})
    assert classify_run_kind(replay, [base]) == ("exact_replay", "r1")
    docs_changed = base.model_copy(update={"run_id": "r3", "documents_hash": "xyz999"})
    assert classify_run_kind(docs_changed, [base]) == ("docs_changed", "r1")
    model_changed = base.model_copy(update={"run_id": "r4", "model": "gemini:gemini-2.5-flash"})
    assert classify_run_kind(model_changed, [base]) == ("model_changed", "r1")
    cfg_changed = base.model_copy(update={"run_id": "r5", "prompt_version": "v2"})
    assert classify_run_kind(cfg_changed, [base]) == ("config_changed", "r1")


def test_paper_cache_key_changes_when_same_size_content_changes(tmp_path: Path):
    from main import _hash_paper_dir
    import os

    paper = tmp_path / "paper"
    paper.mkdir()
    source = paper / "paper.txt"
    source.write_text("claim A", encoding="utf-8")
    original_stat = source.stat()
    first = _hash_paper_dir(paper, "model-x", False)

    source.write_text("claim B", encoding="utf-8")
    assert source.stat().st_size == original_stat.st_size
    os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    second = _hash_paper_dir(paper, "model-x", False)

    assert first != second


@pytest.mark.skipif(not PAPERS_DIR.is_dir(), reason="Sample papers directory not present")
def test_stability_benchmark_5_repeats_meets_phase10_targets():
    report = run_stability_benchmark(PAPERS_DIR, repeats=5)
    assert report["repeats"] == 5
    assert report["papers_count"] == 5
    assert report["claim_set_jaccard"] >= 0.95
    assert report["verdict_agreement"] >= 0.95
    assert report["citation_agreement"] >= 0.95
    assert report["evidence_location_accuracy"] == 1.0
    assert report["recommendation_agreement"] == 1.0


def test_pairwise_run_comparison_on_real_historical_runs_if_present():
    hist_root = ROOT / "outputs" / ".history"
    if not hist_root.is_dir():
        pytest.skip("No historical runs on disk")
    run_dirs = sorted(d for d in hist_root.iterdir() if d.is_dir())
    if len(run_dirs) < 2:
        pytest.skip("Fewer than 2 historical runs on disk")
    comp = compare_two_runs(run_dirs[0], run_dirs[1], run_dirs[0].name, run_dirs[1].name)
    assert comp["papers_compared"] >= 1
    assert len(comp["per_paper"]) >= 1
    metrics = compute_stability_metrics(run_dirs, [d.name for d in run_dirs])
    assert metrics["runs_count"] == len(run_dirs)
    assert 0.0 <= metrics["claim_set_jaccard"] <= 1.0
    assert 0.0 <= metrics["evidence_location_accuracy"] <= 1.0
