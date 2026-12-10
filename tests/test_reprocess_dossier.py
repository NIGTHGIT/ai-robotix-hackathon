"""Offline dossier reprocessing is provenance-preserving and fail-closed."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from models import DataCodeCheck, EvidenceChunk, ReportingGaps, ReviewDossier
from reprocess_dossier import reprocess_dossier


def _source_files(tmp_path: Path, *, contingency: bool = False) -> tuple[Path, Path]:
    dossier = ReviewDossier(
        paper_id="paper-x",
        summary="A small paper summary.",
        main_claims=["A finding was reported."],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Medium",
        recommendation_rationale="There is evidence to review.",
        audit_status="contingency" if contingency else "complete",
    )
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    dossier_path = source_dir / "dossier.json"
    dossier_path.write_text(dossier.model_dump_json(indent=2), encoding="utf-8")
    chunk = EvidenceChunk(
        chunk_id="paper-x::paper.pdf::p1::c0",
        paper_id="paper-x",
        source_file="paper.pdf",
        source_type="pdf",
        page=1,
        text="A finding was reported in the study.",
    )
    chunks_path = source_dir / "chunks.jsonl"
    chunks_path.write_text(chunk.model_dump_json() + "\n", encoding="utf-8")
    return dossier_path, chunks_path


def test_reprocess_writes_separate_offline_artifacts_and_preserves_source(tmp_path: Path) -> None:
    dossier_path, chunks_path = _source_files(tmp_path)
    original = dossier_path.read_bytes()
    out_dir = tmp_path / "reprocessed" / "paper-x"

    result = reprocess_dossier(dossier_path, chunks_path, out_dir)

    assert result == out_dir.resolve()
    assert dossier_path.read_bytes() == original
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "chunks.jsonl").read_bytes() == chunks_path.read_bytes()
    output = json.loads((out_dir / "dossier.json").read_text(encoding="utf-8"))
    assert output["generation_metadata"]["offline_reprocess"]["llm_called"] is False
    assert output["generation_metadata"]["offline_reprocess"]["source_dossier_sha256"]


def test_reprocess_refuses_contingency_dossiers(tmp_path: Path) -> None:
    dossier_path, chunks_path = _source_files(tmp_path, contingency=True)

    with pytest.raises(ValueError, match="contingency dossier"):
        reprocess_dossier(dossier_path, chunks_path, tmp_path / "reprocessed")


def test_reprocess_refuses_to_overwrite_source_directory(tmp_path: Path) -> None:
    dossier_path, chunks_path = _source_files(tmp_path)

    with pytest.raises(ValueError, match="must differ"):
        reprocess_dossier(dossier_path, chunks_path, dossier_path.parent)
