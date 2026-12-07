"""Single-command CLI entrypoint for the AI Robotix Scientific Paper Reviewer."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from data_checker import inspect_paper_assets
from indexer import discover_paper_dirs, index_paper_folder
from reviewer import (
    build_collection_summary,
    render_dossier_markdown,
    review_paper_dry_run,
    review_paper_gemini,
)
from verifier import verify_dossier_grounding


def _load_dotenv() -> None:
    """Load key=value pairs from .env if present without overwriting existing env vars."""
    project_root = Path(__file__).resolve().parent.parent
    for candidate in (Path.cwd() / ".env", project_root / ".env", project_root.parent / ".env"):
        if not candidate.is_file():
            continue
        for raw_line in candidate.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and val:
                os.environ.setdefault(key, val)


def run_pipeline(
    collection_dir: Path,
    out_dir: Path,
    model_name: str = "gemini-3.5-flash-lite",
    dry_run: bool = False,
) -> dict[str, object]:
    """Index, review, ground-verify, and export dossiers for all papers in a collection."""
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    paper_dirs = discover_paper_dirs(collection_dir)
    if not paper_dirs:
        raise FileNotFoundError(f"No paper directories found under {collection_dir}")

    use_dry_run = dry_run or not os.environ.get("GEMINI_API_KEY")
    dossiers = []
    grounding_stats = {}

    for paper_dir in paper_dirs:
        paper_id = paper_dir.name
        chunks = index_paper_folder(paper_dir)
        chunks_by_id = {c.chunk_id: c for c in chunks}
        assets = inspect_paper_assets(paper_dir)

        if use_dry_run:
            dossier = review_paper_dry_run(paper_id, chunks, assets)
        else:
            dossier = review_paper_gemini(paper_id, chunks, assets, model_name=model_name)

        dossier, stats = verify_dossier_grounding(dossier, chunks_by_id)
        dossiers.append(dossier)
        grounding_stats[paper_id] = stats

        paper_out = out_dir / paper_id
        paper_out.mkdir(parents=True, exist_ok=True)
        (paper_out / "chunks.jsonl").write_text(
            "\n".join(c.model_dump_json() for c in chunks),
            encoding="utf-8",
        )
        (paper_out / "dossier.json").write_text(
            dossier.model_dump_json(indent=2),
            encoding="utf-8",
        )
        (paper_out / "dossier.md").write_text(
            render_dossier_markdown(dossier),
            encoding="utf-8",
        )

    summary = build_collection_summary(collection_dir.name, dossiers)
    (out_dir / "collection_summary.json").write_text(
        summary.model_dump_json(indent=2),
        encoding="utf-8",
    )

    elapsed = round(time.perf_counter() - t0, 2)
    run_meta = {
        "mode": "dry-run" if use_dry_run else f"gemini:{model_name}",
        "papers_count": len(dossiers),
        "elapsed_seconds": elapsed,
        "grounding_stats": grounding_stats,
    }
    (out_dir / "run_metrics.json").write_text(json.dumps(run_meta, indent=2), encoding="utf-8")
    return run_meta


def main() -> None:
    _load_dotenv()
    parser = argparse.ArgumentParser(description="AI Robotix Scientific Paper Reviewer MVP")
    parser.add_argument("--collection", type=Path, default=Path("data"), help="Collection directory")
    parser.add_argument("--out", type=Path, default=Path("outputs"), help="Output directory")
    parser.add_argument("--model", type=str, default="gemini-3.5-flash-lite", help="Gemini model")
    parser.add_argument("--dry-run", action="store_true", help="Run offline without LLM API calls")
    args = parser.parse_args()

    meta = run_pipeline(args.collection, args.out, model_name=args.model, dry_run=args.dry_run)
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()

