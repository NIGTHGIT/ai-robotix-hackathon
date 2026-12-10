"""Schema-neutral baseline comparisons stay article-local and reviewable."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from baseline_compare import compare_collections, render_markdown


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_compares_only_matching_paper_ids_and_pairs_claims_one_to_one(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    system = tmp_path / "system"
    _write(
        baseline / "paper_a" / "dossier.json",
        {
            "recommendation": "Minor revision",
            "main_claims": [
                {"claim_id": "C1", "text": "Sensitivity was 70% in eight cancers.", "verdict": "Verified"},
                {"claim_id": "C2", "text": "47% had exactly two mutations.", "verdict": "Cannot be assessed"},
            ],
            "findings": [],
        },
    )
    _write(
        system / "paper_a" / "dossier.json",
        {
            "recommendation": "Minor revision",
            "evidence_check": [
                {"claim_id": "C1", "claim_text": "Cancer sensitivity was 70% across eight cancer types.", "verdict": "Verified"},
                {"claim_id": "C2", "claim_text": "Exactly two mutations were present in 47%.", "verdict": "Verified"},
            ],
            "findings": [],
        },
    )
    _write(
        system / "paper_b" / "dossier.json",
        {"evidence_check": [{"claim_id": "C1", "claim_text": "Sensitivity was 70%.", "verdict": "Verified"}]},
    )

    report = compare_collections(baseline, system)

    assert report["summary"]["compared_papers"] == 1
    assert report["summary"]["system_only_papers"] == ["paper_b"]
    paper = report["papers"]["paper_a"]
    assert len(paper["claim_matches"]) == 2
    cannot_claim = next(row for row in paper["claim_matches"] if row["baseline"]["id"] == "C2")
    assert cannot_claim["verdict_comparison"] == "system_more_confident_than_baseline"
    assert len(paper["unmatched_system_claims"]) == 0


def test_markdown_warns_that_heuristic_matches_need_review(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    system = tmp_path / "system"
    _write(
        baseline / "paper" / "dossier.json",
        {"main_claims": [{"claim_id": "C1", "text": "Median was 70%.", "verdict": "Verified"}]},
    )
    _write(
        system / "paper" / "dossier.json",
        {"evidence_check": [{"claim_id": "C1", "claim_text": "Median was 70%.", "verdict": "Verified"}]},
    )

    markdown = render_markdown(compare_collections(baseline, system))

    assert "do not prove semantic equivalence" in markdown
    assert "C1" in markdown


def test_different_numeric_values_lower_claim_match_score() -> None:
    from baseline_compare import _overlap

    equal_score, _, equal_numbers = _overlap("Sensitivity was 70% in stage II", "Sensitivity was 70% in stage II")
    changed_score, _, changed_numbers = _overlap("Sensitivity was 70% in stage II", "Sensitivity was 43% in stage II")

    assert equal_numbers == 1.0
    assert changed_numbers == 0.0
    assert changed_score < equal_score
