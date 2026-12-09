"""Reproducible benchmark harness for PaperAudit.

Runs the same collection under one fixed configuration N times, records
everything needed to replay the comparison (code commit, engine version, model,
generation parameters, prompt version, documents hash, tokens, cost, time,
results, errors), and compares two benchmark records only when documents and
configuration are identical. Model variability is reported separately from
code changes.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from main import _load_dotenv, run_pipeline  # noqa: E402
from reviewer import resolve_provider  # noqa: E402
from stability import (  # noqa: E402
    LLM_DETERMINISTIC_CONFIG,
    PROMPT_VERSION,
    compute_stability_metrics,
)
from version import ENGINE_VERSION  # noqa: E402

BENCHMARK_SCHEMA = "paperaudit.benchmark.v1"

# Which numbers are directly measured and which are derived from a pricing model.
MEASUREMENT_KIND = {
    "elapsed_seconds": "measured",
    "tokens": "measured_from_provider_usage",
    "cost_usd": "estimated_from_token_pricing",
    "claim_counts": "measured",
    "grounding": "measured",
    "stability": "measured_across_repetitions",
}


def _git_commit(repo: Path) -> str:
    """Return the current commit hash, or an empty string outside a git checkout."""
    try:
        return subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
    except Exception:
        return ""


def _mean_stdev(values: list[float]) -> dict[str, float]:
    if not values:
        return {"mean": 0.0, "stdev": 0.0, "min": 0.0, "max": 0.0}
    return {
        "mean": round(statistics.mean(values), 6),
        "stdev": round(statistics.pstdev(values), 6) if len(values) > 1 else 0.0,
        "min": round(min(values), 6),
        "max": round(max(values), 6),
    }


def _rep_snapshot(out_dir: Path, meta: dict) -> dict:
    """Extract the comparable metrics of one repetition from its run metrics."""
    per_paper = meta.get("per_paper") or {}
    questions = 0
    for dossier_path in out_dir.glob("*/dossier.json"):
        try:
            questions += len(json.loads(dossier_path.read_text(encoding="utf-8")).get("questions_for_authors") or [])
        except Exception:
            continue
    return {
        "run_id": out_dir.name,
        "mode": meta.get("mode"),
        "model": meta.get("model"),
        "papers_count": meta.get("papers_count", 0),
        "papers_completed": meta.get("papers_completed", 0),
        "papers_failed": meta.get("papers_failed", 0),
        "elapsed_seconds": meta.get("elapsed_seconds", 0.0),
        "input_tokens": meta.get("input_tokens", 0),
        "output_tokens": meta.get("output_tokens", 0),
        "cost_usd": meta.get("cost_usd", 0.0),
        "claim_metrics": meta.get("claim_metrics", {}),
        "grounding_stats": meta.get("grounding_stats", {}),
        "verification_level_metrics": meta.get("verification_level_metrics", {}),
        "questions_count": questions,
        "per_paper_status": {
            pid: {
                "status": row.get("status"),
                "error_cause": row.get("error_cause"),
                "verified_citations": row.get("verified_citations"),
                "total_citations": row.get("total_citations"),
                "claim_metrics": row.get("claim_metrics"),
            }
            for pid, row in per_paper.items()
        },
    }


def _aggregate_variability(repetitions: list[dict], stability: dict) -> dict:
    """Summarize run-to-run variability; measured values only."""
    def series(path: list[str]) -> list[float]:
        values: list[float] = []
        for rep in repetitions:
            current: object = rep
            for key in path:
                current = current.get(key, 0) if isinstance(current, dict) else 0
            try:
                values.append(float(current or 0))
            except (TypeError, ValueError):
                values.append(0.0)
        return values

    grounding = []
    for rep in repetitions:
        totals = rep.get("grounding_stats") or {}
        verified = sum(float((v or {}).get("verified_citations", 0)) for v in totals.values())
        total = sum(float((v or {}).get("total_citations", 0)) for v in totals.values())
        grounding.append(verified / total if total else 0.0)

    return {
        "source": "measured_across_repetitions",
        "cost_usd": _mean_stdev(series(["cost_usd"])),
        "elapsed_seconds": _mean_stdev(series(["elapsed_seconds"])),
        "input_tokens": _mean_stdev(series(["input_tokens"])),
        "output_tokens": _mean_stdev(series(["output_tokens"])),
        "verified_claims": _mean_stdev(series(["claim_metrics", "verified"])),
        "cannot_be_assessed": _mean_stdev(series(["claim_metrics", "cannot_be_assessed"])),
        "questions_count": _mean_stdev(series(["questions_count"])),
        "grounding_rate": _mean_stdev(grounding),
        "verdict_consistency": stability.get("verdict_consistency"),
        "subclaim_stability": stability.get("subclaim_stability"),
        "evidence_stability": stability.get("evidence_stability"),
        "recommendation_agreement": stability.get("recommendation_agreement"),
        "confidence_variance": stability.get("confidence_variance"),
        "question_count_variation": stability.get("question_count_variation"),
    }


def run_benchmark(
    collection_dir: Path,
    out_root: Path,
    *,
    repeats: int = 3,
    dry_run: bool = False,
    model_name: str | None = None,
    concurrency: int | None = None,
) -> dict:
    """Run the same collection ``repeats`` times under one fixed configuration."""
    out_root.mkdir(parents=True, exist_ok=True)
    repo_root = Path(__file__).resolve().parent.parent
    started = time.perf_counter()
    repetitions: list[dict] = []
    rep_dirs: list[Path] = []
    errors: list[dict] = []

    for index in range(1, repeats + 1):
        rep_dir = out_root / f"rep-{index:02d}"
        rep_dirs.append(rep_dir)
        try:
            meta = run_pipeline(
                collection_dir,
                rep_dir,
                model_name=model_name or "gpt-4.1-mini",
                dry_run=dry_run,
                use_cache=False,
                max_concurrency=concurrency,
            )
            repetitions.append(_rep_snapshot(rep_dir, meta))
        except Exception as exc:  # keep every repetition's error in the record
            errors.append({"repetition": index, "error": f"{type(exc).__name__}: {exc}"})
            repetitions.append({"run_id": rep_dir.name, "status": "error", "error": str(exc)})

    stability = compute_stability_metrics(rep_dirs, [f"rep-{i:02d}" for i in range(1, repeats + 1)]) if len(rep_dirs) > 1 else {}
    first_meta_path = rep_dirs[0] / "run_metrics.json"
    first_meta = json.loads(first_meta_path.read_text(encoding="utf-8")) if first_meta_path.is_file() else {}
    record = {
        "schema": BENCHMARK_SCHEMA,
        "benchmark_id": datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "engine_version": ENGINE_VERSION,
        "git_commit": _git_commit(repo_root),
        "model": first_meta.get("model") or ("dry-run" if dry_run else model_name),
        "provider": first_meta.get("provider") or ("Offline" if dry_run else resolve_provider(model_name)),
        "generation_params": LLM_DETERMINISTIC_CONFIG,
        "prompt_version": PROMPT_VERSION,
        "documents_hash": first_meta.get("documents_hash", ""),
        "chunks_hash": first_meta.get("chunks_hash", ""),
        "run_config": {
            "repeats": repeats,
            "dry_run": dry_run,
            "concurrency": concurrency or os.environ.get("PAPERAUDIT_CONCURRENCY", ""),
            "collection": str(collection_dir),
        },
        "measurement_kind": MEASUREMENT_KIND,
        "repetitions": repetitions,
        "variability": _aggregate_variability(repetitions, stability),
        "wall_time_seconds": round(time.perf_counter() - started, 2),
        "errors": errors,
    }
    (out_root / "benchmark.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_root / "benchmark.md").write_text(render_benchmark_markdown(record), encoding="utf-8")
    return record


def render_benchmark_markdown(record: dict) -> str:
    """Human-readable benchmark record with measured vs estimated labels."""
    variability = record.get("variability") or {}
    lines = [
        f"# Benchmark `{record.get('benchmark_id')}`",
        "",
        f"- **Engine version**: `{record.get('engine_version')}`",
        f"- **Git commit**: `{record.get('git_commit') or 'no disponible'}`",
        f"- **Model / provider**: `{record.get('model')}` / `{record.get('provider')}`",
        f"- **Prompt version**: `{record.get('prompt_version')}`",
        f"- **Documents hash**: `{record.get('documents_hash')}`",
        f"- **Repetitions**: {record.get('run_config', {}).get('repeats')} (dry-run: {record.get('run_config', {}).get('dry_run')})",
        f"- **Wall time**: {record.get('wall_time_seconds')} s (measured)",
        "",
        "## Variability (measured across repetitions)",
        "",
        "| Metric | Mean | Stdev | Min | Max |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for key in ("cost_usd", "elapsed_seconds", "input_tokens", "output_tokens", "verified_claims", "cannot_be_assessed", "questions_count", "grounding_rate"):
        stats = variability.get(key) or {}
        lines.append(
            f"| {key} | {stats.get('mean', 0)} | {stats.get('stdev', 0)} | {stats.get('min', 0)} | {stats.get('max', 0)} |"
        )
    lines.extend(
        [
            "",
            "## Agreement",
            "",
            f"- Verdict consistency: {variability.get('verdict_consistency')}",
            f"- Sub-claim stability: {variability.get('subclaim_stability')}",
            f"- Evidence stability: {variability.get('evidence_stability')}",
            f"- Recommendation agreement: {variability.get('recommendation_agreement')}",
            f"- Confidence variance: {variability.get('confidence_variance')}",
        ]
    )
    if record.get("errors"):
        lines.extend(["", "## Errors", *[f"- Repetición {e.get('repetition')}: {e.get('error')}" for e in record["errors"]]])
    return "\n".join(lines) + "\n"


def compare_benchmarks(bench_a: dict, bench_b: dict) -> dict:
    """Compare two benchmark records; only valid for identical documents/configuration.

    The delta is reported together with the observed run-to-run variability so a
    code change is not confused with model noise.
    """
    a_config = bench_a.get("run_config") or {}
    b_config = bench_b.get("run_config") or {}
    blockers: list[str] = []
    if bench_a.get("documents_hash") != bench_b.get("documents_hash"):
        blockers.append("documents_changed")
    if bench_a.get("model") != bench_b.get("model"):
        blockers.append("model_changed")
    if bench_a.get("prompt_version") != bench_b.get("prompt_version"):
        blockers.append("prompt_changed")
    if a_config.get("dry_run") != b_config.get("dry_run"):
        blockers.append("mode_changed")

    var_a = bench_a.get("variability") or {}
    var_b = bench_b.get("variability") or {}
    deltas: dict[str, dict] = {}
    for key in ("grounding_rate", "verified_claims", "cannot_be_assessed", "cost_usd", "elapsed_seconds", "questions_count"):
        sa = var_a.get(key) or {}
        sb = var_b.get(key) or {}
        mean_a, mean_b = float(sa.get("mean", 0.0)), float(sb.get("mean", 0.0))
        delta = round(mean_b - mean_a, 6)
        noise = max(float(sa.get("stdev", 0.0)), float(sb.get("stdev", 0.0)))
        deltas[key] = {
            "a_mean": mean_a,
            "b_mean": mean_b,
            "delta": delta,
            "observed_variability": round(noise, 6),
            "exceeds_variability": abs(delta) > noise,
            "direction": "better" if (
                (key in {"grounding_rate", "verified_claims"} and delta > 0)
                or (key in {"cost_usd", "elapsed_seconds", "questions_count"} and delta < 0)
            ) else "worse" if abs(delta) > 0 and (
                (key in {"grounding_rate", "verified_claims"} and delta < 0)
                or (key in {"cost_usd", "elapsed_seconds"} and delta > 0)
            ) else "neutral",
        }

    return {
        "comparable": not blockers,
        "blockers": blockers,
        "same_documents": bench_a.get("documents_hash") == bench_b.get("documents_hash"),
        "same_configuration": not ({"model_changed", "prompt_changed", "mode_changed"} & set(blockers)),
        "code_changed": bench_a.get("git_commit") != bench_b.get("git_commit")
        or bench_a.get("engine_version") != bench_b.get("engine_version"),
        "engine_a": bench_a.get("engine_version"),
        "engine_b": bench_b.get("engine_version"),
        "commit_a": bench_a.get("git_commit"),
        "commit_b": bench_b.get("git_commit"),
        "deltas": deltas,
        "interpretation": (
            "Comparación válida: mismos documentos y configuración; las diferencias se atribuyen al código "
            "solo cuando superan la variabilidad observada entre repeticiones."
            if not blockers
            else f"No comparable: {', '.join(blockers)}."
        ),
    }


def main() -> None:
    _load_dotenv()
    parser = argparse.ArgumentParser(description="PaperAudit reproducible benchmark")
    parser.add_argument("--collection", type=Path, default=Path("collection"))
    parser.add_argument("--out", type=Path, default=Path("outputs") / ".benchmarks")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--model", type=str, default=os.environ.get("PAPERAUDIT_MODEL") or "gpt-4.1-mini")
    parser.add_argument("--concurrency", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("A", "B"), help="Compare two benchmark.json files")
    args = parser.parse_args()

    if args.compare:
        bench_a = json.loads(args.compare[0].read_text(encoding="utf-8"))
        bench_b = json.loads(args.compare[1].read_text(encoding="utf-8"))
        comparison = compare_benchmarks(bench_a, bench_b)
        print(json.dumps(comparison, indent=2, ensure_ascii=False))
        return

    record = run_benchmark(
        args.collection,
        args.out,
        repeats=args.repeats,
        dry_run=args.dry_run,
        model_name=args.model,
        concurrency=args.concurrency,
    )
    print(render_benchmark_markdown(record))


if __name__ == "__main__":
    main()
