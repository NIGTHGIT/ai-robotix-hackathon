"""Reapply deterministic finalization to a saved, non-contingency dossier offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from models import EvidenceChunk, ReviewDossier
from precision import finalize_dossier
from reviewer import render_dossier_markdown
from version import ENGINE_VERSION


def reprocess_dossier(
    dossier_path: Path,
    chunks_path: Path,
    out_dir: Path,
    assets_path: Path | None = None,
) -> Path:
    """Finalize a saved draft without calling an LLM or changing its source files."""
    dossier_path = dossier_path.resolve()
    chunks_path = chunks_path.resolve()
    out_dir = out_dir.resolve()
    if not dossier_path.is_file() or not chunks_path.is_file():
        raise FileNotFoundError("Both dossier JSON and chunks JSONL must exist.")
    if out_dir == dossier_path.parent or out_dir == chunks_path.parent:
        raise ValueError("Output directory must differ from the source dossier/chunks directory.")

    source_bytes = dossier_path.read_bytes()
    dossier = ReviewDossier.model_validate_json(source_bytes)
    if dossier.audit_status == "contingency":
        raise ValueError("Cannot reprocess a contingency dossier as a completed review; rerun its review stage first.")

    chunks: list[EvidenceChunk] = []
    for line_number, line in enumerate(chunks_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            chunks.append(EvidenceChunk.model_validate_json(line))
        except Exception as exc:
            raise ValueError(f"Invalid chunk JSON at line {line_number}: {exc}") from exc
    if not chunks:
        raise ValueError("No evidence chunks found; refusing to create an empty reprocessed dossier.")

    assets: dict[str, Any] = {}
    if assets_path is not None:
        parsed_assets = json.loads(assets_path.read_text(encoding="utf-8"))
        if not isinstance(parsed_assets, dict):
            raise ValueError("Assets file must contain a JSON object.")
        assets = parsed_assets

    finalize_dossier(dossier, chunks, assets)
    dossier.generation_metadata = dict(dossier.generation_metadata or {})
    dossier.generation_metadata["offline_reprocess"] = {
        "engine_version": ENGINE_VERSION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_dossier_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "llm_called": False,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    serialized = dossier.model_dump_json(indent=2)
    (out_dir / "dossier.json").write_text(serialized, encoding="utf-8")
    (out_dir / "report.json").write_text(serialized, encoding="utf-8")
    markdown = render_dossier_markdown(dossier)
    (out_dir / "report.md").write_text(markdown, encoding="utf-8")
    (out_dir / "dossier.md").write_text(markdown, encoding="utf-8")
    shutil.copyfile(chunks_path, out_dir / "chunks.jsonl")
    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dossier", required=True, type=Path, help="Saved dossier.json")
    parser.add_argument("--chunks", required=True, type=Path, help="Saved chunks.jsonl from the same paper/run")
    parser.add_argument("--out", required=True, type=Path, help="New output directory; source files are never overwritten")
    parser.add_argument("--assets", type=Path, help="Optional JSON object with saved deterministic asset summaries")
    args = parser.parse_args()
    result = reprocess_dossier(args.dossier, args.chunks, args.out, args.assets)
    print(json.dumps({"output": str(result), "llm_called": False}, indent=2))


if __name__ == "__main__":
    main()
