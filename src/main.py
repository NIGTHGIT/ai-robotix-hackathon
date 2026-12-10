"""Single-command async CLI entrypoint for PaperAudit (AI Robotix Hackathon)."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent import run_agent_plan
from data_checker import inspect_paper_assets
from decision import QUANTITATIVE_OUTCOMES, classify_metric_comparison
from indexer import discover_paper_dirs, index_paper_folder, is_prohibited_assessment_file
from models import ClaimCheck, CollectionSummary, DataCodeCheck, EvidenceChunk, ReportingGaps, ReviewDossier, RunManifest
from precision import apply_reported_statistics, finalize_dossier
from reviewer import (
    build_collection_summary,
    classify_api_error,
    configure_run_budget,
    estimate_cost_usd,
    render_dossier_markdown,
    resolve_provider,
    run_budget_limit,
    review_paper_dry_run,
    review_paper_llm_with_usage,
    run_budget_spent,
)
from stability import (
    LLM_DETERMINISTIC_CONFIG,
    PROMPT_VERSION,
    build_canonical_claim_registry,
    claim_metrics_payload,
    classify_run_kind,
    compute_chunks_hash,
    compute_documents_hash,
    compute_grounding_stats,
    summarize_claim_outcomes,
)
from verifier import verify_dossier_grounding
from version import ENGINE_VERSION


def _load_dotenv(override: bool = False) -> None:
    """Load key=value pairs from .env if present (optionally overriding existing env vars)."""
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
                if override:
                    os.environ[key] = val
                else:
                    os.environ.setdefault(key, val)


def _git_commit() -> str:
    """Current commit SHA read from .git without spawning a process."""
    root = Path(__file__).resolve().parent.parent
    git_dir = root / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            ref_path = git_dir / head[5:]
            if ref_path.is_file():
                return ref_path.read_text(encoding="utf-8").strip()[:12]
            packed = git_dir / "packed-refs"
            if packed.is_file():
                for line in packed.read_text(encoding="utf-8").splitlines():
                    if line.endswith(head[5:]):
                        return line.split()[0][:12]
        return head[:12]
    except Exception:
        return ""


def _generation_metadata(model_name: str, use_dry_run: bool, input_hash: str) -> dict[str, object]:
    """Verifiable provenance of one exported dossier."""
    return {
        "git_commit": _git_commit(),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "command": " ".join(sys.argv),
        "model": "dry-run" if use_dry_run else model_name,
        "engine_version": ENGINE_VERSION,
        "prompt_version": PROMPT_VERSION,
        "input_hash": input_hash,
    }


def _hash_paper_dir(paper_dir: Path, model_name: str, use_dry_run: bool) -> str:
    """Hash actual input bytes plus mode/model so cache validity is content-based."""
    h = hashlib.sha256()
    h.update(f"mode={'dry' if use_dry_run else model_name}".encode("utf-8"))
    for p in sorted(paper_dir.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        rel = p.relative_to(paper_dir).as_posix()
        if is_prohibited_assessment_file(Path(rel), file_path=p):
            continue
        h.update(rel.encode("utf-8"))
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()[:16]


def _clamp_summary_150_words(summary: str) -> str:
    """Ensure summary is strictly <= 150 words without discarding it."""
    words = summary.split()
    if len(words) <= 150:
        return summary
    clipped = " ".join(words[:150])
    last_period = clipped.rfind(".")
    if last_period > len(clipped) // 2:
        return clipped[: last_period + 1]
    return clipped + "..."


def _is_contingency_dossier(dossier: ReviewDossier) -> bool:
    """Return True if the dossier is a fallback/error placeholder rather than a full review."""
    return dossier.audit_status == "contingency" or "fallback" in (dossier.recommendation_rationale or "").lower()


def _llm_skipped_dossier(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
    reason: str,
) -> ReviewDossier:
    """Keep deterministic checks while explicitly abstaining from an LLM review."""
    dossier = review_paper_dry_run(paper_id, chunks, assets)
    dossier.audit_status = "contingency"
    dossier.summary = f"Deterministic checks completed for {paper_id}; semantic claim review was not started. {reason}"
    dossier.main_claims = ["No scientific claims were assessed by the LLM reviewer; see deterministic checks below."]
    dossier.evidence_check = [
        ClaimCheck(
            claim_number=1,
            claim_text="Scientific claim review status",
            verdict="Cannot be assessed",
            rationale=f"The LLM evidence review was skipped: {reason} Deterministic checks remain listed separately.",
            citations=[],
        )
    ]
    dossier.recommendation = "Major revision"
    dossier.confidence = "Low"
    dossier.recommendation_rationale = f"Technical stop only; no editorial recommendation was made. {reason}"
    note = reason
    dossier.data_and_code_check.could_not_run.append(note)
    dossier.reporting_gaps.missing_information.append(note)
    return dossier


def _process_single_paper(
    paper_dir: Path,
    out_dir: Path,
    model_name: str,
    use_dry_run: bool,
    use_cache: bool,
    agent_plan: bool = False,
    fast_mode: bool = False,
    llm_skip_reason: str | None = None,
) -> tuple[ReviewDossier, dict[str, float | None], float, dict[str, object]]:
    """Index, inspect, review, verify, cache, and export one paper."""
    paper_started = time.perf_counter()
    paper_id = paper_dir.name
    cache_dir = out_dir / ".cache"
    cache_key = _hash_paper_dir(paper_dir, model_name, use_dry_run)
    cache_file = cache_dir / f"{paper_id}_{cache_key}.json"

    if use_cache and cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        dossier = ReviewDossier.model_validate(cached["dossier"])
        if _is_contingency_dossier(dossier):
            cache_file.unlink(missing_ok=True)
        else:
            stats = cached["stats"]
            elapsed = round(time.perf_counter() - paper_started, 3)
            return dossier, stats, elapsed, {
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "cached": 1,
                "retries": 0,
                "retry_wait_seconds": 0.0,
                "rate_limit_429_count": 0,
                "error_cause": None,
                "is_transient_error": False,
                "is_contingency": False,
                "repaired_on_retry": False,
                "omitted_chunks": 0,
            }

    chunks: list[EvidenceChunk] = []
    usage: dict[str, object] = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
        "cached": 0,
        "model_used": "dry-run" if use_dry_run else model_name,
        "fallback_used": False,
        "retries": 0,
        "retry_wait_seconds": 0.0,
        "rate_limit_429_count": 0,
        "error_cause": None,
        "is_transient_error": False,
        "is_contingency": False,
        "repaired_on_retry": False,
        "omitted_chunks": 0,
        "llm_calls": 0,
        "llm_attempts": 0,
        "selected_chunk_ids": set(),
        "llm_cache_hits": 0,
        "stage_timings": {"extract_and_assets_s": 0.0, "review_s": 0.0, "verify_s": 0.0},
    }
    assets: dict[str, list[str]] = {
        "csv_checks": [],
        "excel_checks": [],
        "r_and_code_checks": [],
        "unreadable_or_binary": [],
        "generic_checks": [],
        "golden_findings": [],
    }
    t_rev0: float | None = None
    try:
        from concurrent.futures import ThreadPoolExecutor

        t_ext0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=2) as io_pool:
            f_chunks = io_pool.submit(index_paper_folder, paper_dir)
            f_assets = io_pool.submit(inspect_paper_assets, paper_dir)
            chunks = f_chunks.result()
            assets = f_assets.result()
        usage["stage_timings"]["extract_and_assets_s"] = round(time.perf_counter() - t_ext0, 3)  # type: ignore[index]
        chunks_by_id = {c.chunk_id: c for c in chunks}
        t_rev0 = time.perf_counter()
        if not any(c.source_type == "pdf" for c in chunks):
            usage["error_cause"] = "missing_primary_pdf"
            dossier = review_paper_dry_run(paper_id, chunks, assets)
        elif use_dry_run:
            dossier = review_paper_dry_run(paper_id, chunks, assets)
        elif fast_mode and llm_skip_reason:
            usage["error_cause"] = "timeout_circuit_open"
            usage["is_contingency"] = True
            dossier = _llm_skipped_dossier(paper_id, chunks, assets, llm_skip_reason)
        elif fast_mode and run_budget_limit() is not None and run_budget_spent() >= float(run_budget_limit() or 0.0):
            limit = float(run_budget_limit() or 0.0)
            reason = f"LLM review was not performed because MAX_RUN_COST_USD=${limit:.2f} was reached."
            usage["error_cause"] = "budget_exceeded"
            usage["budget_exceeded"] = True
            usage["is_contingency"] = True
            dossier = _llm_skipped_dossier(paper_id, chunks, assets, reason)
        else:
            dossier, g_usage = review_paper_llm_with_usage(
                paper_id, chunks, assets, model_name=model_name, fast_mode=fast_mode
            )
            usage["input_tokens"] = int(usage["input_tokens"]) + int(g_usage["input_tokens"])
            usage["output_tokens"] = int(usage["output_tokens"]) + int(g_usage["output_tokens"])
            usage["cost_usd"] = round(float(usage["cost_usd"]) + float(g_usage["cost_usd"]), 6)
            usage["model_used"] = g_usage.get("model_used", model_name)
            usage["fallback_used"] = bool(g_usage.get("fallback_used", False))
            usage["retries"] = int(g_usage.get("retries", 0))
            usage["retry_wait_seconds"] = float(g_usage.get("retry_wait_seconds", 0.0))
            usage["rate_limit_429_count"] = int(g_usage.get("rate_limit_429_count", 0))
            usage["llm_calls"] = int(g_usage.get("llm_calls", 1) or 1)
            usage["llm_attempts"] = int(g_usage.get("api_attempts", 0) or 0)
            usage["budget_exceeded"] = bool(g_usage.get("budget_exceeded", False))
            usage["llm_cache_hits"] = int(g_usage.get("llm_cache_hits", 0) or 0)
            omitted_n = int(g_usage.get("omitted_chunks", 0))
            usage["omitted_chunks"] = omitted_n
            usage["selected_chunk_ids"] = set(g_usage.get("selected_chunk_ids") or [])
            if omitted_n > 0:
                sample = ", ".join(g_usage.get("omitted_files_sample") or [])
                usage["context_note"] = (
                    f"Initial prompt context selected {len(usage['selected_chunk_ids'])} chunks and omitted "
                    f"{omitted_n} chunks ({sample}); all {len(chunks)} chunks remained available for staged recovery."
                )
        if t_rev0 is not None:
            usage["stage_timings"]["review_s"] = round(time.perf_counter() - t_rev0, 3)  # type: ignore[index]
    except Exception as exc:
        chunks_by_id = {c.chunk_id: c for c in chunks}
        cause, is_transient = classify_api_error(exc)
        tele = getattr(exc, "paper_telemetry", {}) or {}
        usage["retries"] = int(tele.get("retries", 0))
        usage["retry_wait_seconds"] = float(tele.get("retry_wait_seconds", 0.0))
        usage["rate_limit_429_count"] = int(tele.get("rate_limit_429_count", 0))
        usage["llm_attempts"] = int(tele.get("api_attempts", 0) or 0)
        usage["omitted_chunks"] = int(tele.get("omitted_chunks", 0) or 0)
        usage["selected_chunk_ids"] = set(tele.get("selected_chunk_ids") or [])
        usage["context_chars"] = int(tele.get("context_chars", 0) or 0)
        if t_rev0 is not None:
            usage["stage_timings"]["review_s"] = round(time.perf_counter() - t_rev0, 3)  # type: ignore[index]
        if usage["omitted_chunks"]:
            sample = ", ".join(tele.get("omitted_files_sample") or [])
            usage["context_note"] = (
                f"Initial prompt context selected {len(usage['selected_chunk_ids'])} chunks and omitted "
                f"{usage['omitted_chunks']} chunks ({sample}); all {len(chunks)} chunks remained available for staged recovery."
            )
        # A rejected response still consumed tokens; keep them in the ledger instead of reporting $0.
        failed_in = int(tele.get("input_tokens", 0) or 0)
        failed_out = int(tele.get("output_tokens", 0) or 0)
        usage["input_tokens"] = int(usage["input_tokens"]) + failed_in
        usage["output_tokens"] = int(usage["output_tokens"]) + failed_out
        if failed_in or failed_out:
            usage["cost_usd"] = round(
                float(usage["cost_usd"]) + estimate_cost_usd(model_name, failed_in, failed_out), 6
            )
        usage["error_cause"] = cause
        usage["is_transient_error"] = is_transient
        usage["is_contingency"] = True
        if cause == "daily_quota_exhausted":
            raise
        dossier = ReviewDossier(
            paper_id=paper_id,
            summary="Audit failed before evidence review; conclusions cannot be assessed.",
            main_claims=["No claims could be assessed because paper processing failed."],
            evidence_check=[
                ClaimCheck(
                    claim_number=1,
                    claim_text="Paper processing status",
                    verdict="Cannot be assessed",
                    rationale=f"Processing error ({cause}, retries={usage['retries']}): {type(exc).__name__}: {exc}",
                    citations=[],
                )
            ],
            data_and_code_check=DataCodeCheck(could_not_run=[f"Paper processing error ({cause}): {type(exc).__name__}: {exc}"]),
            reporting_gaps=ReportingGaps(missing_information=[f"Paper processing failed ({cause}); inspect run_stats.json and source files."]),
            questions_for_authors=["Please provide readable source files and confirm the paper folder is complete."],
            recommendation="Major revision",
            confidence="Low",
            recommendation_rationale=f"Low-confidence fallback because ingestion/review failed ({cause}; retries={usage['retries']}).",
            audit_status="contingency",
        )

    if agent_plan:
        run_agent_plan(paper_id, dossier, chunks, assets)
    apply_reported_statistics(dossier, chunks, assets)
    t_ver0 = time.perf_counter()
    candidate = copy.deepcopy(dossier)
    dossier, stats = verify_dossier_grounding(dossier, chunks_by_id)
    usage["stage_timings"]["verify_s"] = round(time.perf_counter() - t_ver0, 3)  # type: ignore[index]
    if (
        not use_dry_run and not fast_mode
        and stats["verified_citations"] == 0 and (stats["total_citations"] or 0) > 0
    ):
        try:
            retry, r_usage = review_paper_llm_with_usage(
                paper_id, chunks, assets, model_name=model_name, repair_invalid_citations=True
            )
            usage["input_tokens"] += int(r_usage["input_tokens"])
            usage["output_tokens"] += int(r_usage["output_tokens"])
            usage["cost_usd"] = round(float(usage["cost_usd"]) + float(r_usage["cost_usd"]), 6)
            usage["retries"] = int(usage.get("retries", 0)) + int(r_usage.get("retries", 0))
            retry, retry_stats = verify_dossier_grounding(retry, chunks_by_id)
            cur_verified_claims = sum(1 for c in dossier.evidence_check if c.verdict == "Verified")
            retry_verified_claims = sum(1 for c in retry.evidence_check if c.verdict == "Verified")
            if retry_stats["verified_citations"] > stats["verified_citations"] and retry_verified_claims >= cur_verified_claims:
                dossier, stats = retry, retry_stats
            elif stats["verified_citations"] == 0:
                dossier, stats = verify_dossier_grounding(candidate, chunks_by_id)
        except Exception:
            pass

    init_ids = usage.get("selected_chunk_ids") if isinstance(usage.get("selected_chunk_ids"), set) else None
    dossier = finalize_dossier(dossier, chunks, assets, initial_chunk_ids=init_ids)
    if usage.get("context_note") and dossier.context_coverage is not None:
        dossier.context_coverage.initial_selection_note = str(usage["context_note"])
    # Recompute grounding from the finalized dossier: post-processing can merge
    # claims and recover citations, so the pre-finalize counters would disagree
    # with what the user actually sees in the dossier and inspector.
    stats = compute_grounding_stats(dossier)
    canonical_records = build_canonical_claim_registry(paper_id, dossier)
    dossier.summary = _clamp_summary_150_words(dossier.summary)

    paper_out = out_dir / paper_id
    paper_out.mkdir(parents=True, exist_ok=True)
    (paper_out / "canonical_claims.json").write_text(
        json.dumps([r.model_dump() for r in canonical_records], indent=2),
        encoding="utf-8",
    )
    (paper_out / "chunks.jsonl").write_text(
        "\n".join(c.model_dump_json() for c in chunks),
        encoding="utf-8",
    )
    dossier.generation_metadata = _generation_metadata(model_name, use_dry_run, cache_key)
    dossier_json = dossier.model_dump_json(indent=2)
    markdown = render_dossier_markdown(dossier)
    (paper_out / "dossier.json").write_text(dossier_json, encoding="utf-8")
    (paper_out / "dossier.md").write_text(markdown, encoding="utf-8")
    (paper_out / "report.md").write_text(markdown, encoding="utf-8")
    (paper_out / "report.json").write_text(dossier_json, encoding="utf-8")

    if use_cache and not _is_contingency_dossier(dossier) and usage.get("error_cause") in (None, "missing_primary_pdf"):
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps({"dossier": dossier.model_dump(), "stats": stats}, indent=2),
            encoding="utf-8",
        )

    # Incremental per-paper checkpoint (Phase 7 §8)
    ckpt_dir = out_dir / ".checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    (ckpt_dir / f"{paper_id}.json").write_text(
        json.dumps({"paper_id": paper_id, "status": "done", "stage_timings": usage["stage_timings"]}),
        encoding="utf-8",
    )

    elapsed = round(time.perf_counter() - paper_started, 3)
    return dossier, stats, elapsed, usage


def run_pipeline(
    collection_dir: Path,
    out_dir: Path,
    model_name: str = "gemini-3.5-flash-lite",
    dry_run: bool = False,
    use_cache: bool = False,
    max_concurrency: int | None = None,
    agent_plan: bool = False,
    fast_mode: bool = False,
) -> dict[str, object]:
    """Index, review, ground-verify, and export dossiers for all papers concurrently."""
    fast_mode = fast_mode or os.environ.get("PAPERAUDIT_FAST_MODE", "").strip().lower() in {"1", "true", "yes", "on"}
    provider = resolve_provider(model_name)
    if not dry_run:
        if provider == "openai" and not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError("OPENAI_API_KEY is not set. Export OPENAI_API_KEY or pass --dry-run.")
        if provider == "gemini" and not os.environ.get("GEMINI_API_KEY"):
            raise RuntimeError("GEMINI_API_KEY is not set. Export GEMINI_API_KEY or pass --dry-run.")

    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    max_run_cost = float(os.environ.get("MAX_RUN_COST_USD", "0.10") or 0.10)
    configure_run_budget(None if dry_run else max_run_cost)
    paper_dirs = discover_paper_dirs(collection_dir)

    default_conc = "5" if provider == "openai" else "3"
    if fast_mode:
        # Serialize model calls in the bounded-spend profile: once the cap is
        # reached, no concurrent request can already be in flight.
        conc = 1
    elif max_concurrency is not None:
        conc = max(1, max_concurrency)
    else:
        conc = max(1, int(os.environ.get("PAPERAUDIT_CONCURRENCY", default_conc)))
    use_dry_run = dry_run
    # A synchronous bounded pool is sufficient here: each paper worker is
    # already I/O-bound and owns its own extraction/data-check executors. This
    # avoids an asyncio.to_thread completion hang observed in offline runs and
    # keeps returned results in deterministic input order.
    from concurrent.futures import ThreadPoolExecutor

    if fast_mode:
        results = []
        fast_timeout_circuit_open = False
        for p_dir in paper_dirs:
            skip_reason = (
                "LLM review skipped because a previous paper exhausted its fast-mode timeout retries."
                if fast_timeout_circuit_open
                else None
            )
            result = _process_single_paper(
                p_dir,
                out_dir,
                model_name,
                use_dry_run,
                use_cache,
                agent_plan,
                fast_mode,
                skip_reason,
            )
            results.append(result)
            if str(result[3].get("error_cause")) == "timeout":
                fast_timeout_circuit_open = True
    else:
        with ThreadPoolExecutor(max_workers=conc, thread_name_prefix="paper-audit") as pool:
            futures = [
                pool.submit(
                    _process_single_paper, p_dir, out_dir, model_name, use_dry_run,
                    use_cache, agent_plan, fast_mode
                )
                for p_dir in paper_dirs
            ]
            results = [future.result() for future in futures]

    budget_exceeded = any(
        bool((result[3] or {}).get("budget_exceeded"))
        or str((result[3] or {}).get("error_cause")) == "budget_exceeded"
        for result in results
    )

    # Retry transient contingency papers once sequentially at the end (effective concurrency = 1)
    if not use_dry_run and not budget_exceeded and not fast_mode:
        for idx, (dossier, stats, p_sec, usage) in enumerate(results):
            if usage.get("is_contingency") and usage.get("is_transient_error"):
                time.sleep(5.0)
                r_dossier, r_stats, r_sec, r_usage = _process_single_paper(
                    paper_dirs[idx], out_dir, model_name, use_dry_run,
                    use_cache=False, agent_plan=agent_plan, fast_mode=fast_mode
                )
                r_usage["retries"] = int(usage.get("retries", 0)) + int(r_usage.get("retries", 0)) + 1
                r_usage["llm_attempts"] = int(usage.get("llm_attempts", 0)) + int(r_usage.get("llm_attempts", 0))
                r_usage["retry_wait_seconds"] = round(
                    float(usage.get("retry_wait_seconds", 0.0)) + float(r_usage.get("retry_wait_seconds", 0.0)) + 5.0,
                    3,
                )
                r_usage["rate_limit_429_count"] = int(usage.get("rate_limit_429_count", 0)) + int(r_usage.get("rate_limit_429_count", 0))
                # Keep the tokens/cost of the failed attempt; the retry replaces the result tuple.
                r_usage["input_tokens"] = int(usage.get("input_tokens", 0)) + int(r_usage.get("input_tokens", 0))
                r_usage["output_tokens"] = int(usage.get("output_tokens", 0)) + int(r_usage.get("output_tokens", 0))
                r_usage["cost_usd"] = round(float(usage.get("cost_usd", 0.0)) + float(r_usage.get("cost_usd", 0.0)), 6)
                if not r_usage.get("is_contingency"):
                    r_usage["repaired_on_retry"] = True
                    if use_cache:
                        cache_dir = out_dir / ".cache"
                        cache_dir.mkdir(parents=True, exist_ok=True)
                        ck = _hash_paper_dir(paper_dirs[idx], model_name, use_dry_run)
                        (cache_dir / f"{paper_dirs[idx].name}_{ck}.json").write_text(
                            json.dumps({"dossier": r_dossier.model_dump(), "stats": r_stats}, indent=2),
                            encoding="utf-8",
                        )
                results[idx] = (r_dossier, r_stats, round(p_sec + r_sec, 3), r_usage)

    dossiers: list[ReviewDossier] = []
    grounding_stats: dict[str, dict[str, object]] = {}
    collection_claim_metrics = {
        "total": 0,
        "verified": 0,
        "partially_supported": 0,
        "contradicted": 0,
        "cannot_be_assessed": 0,
        "verdicts": {"verified": 0, "contradicted": 0, "cannot_be_assessed": 0},
        "scientific_status": {
            "supported": 0,
            "partially_supported": 0,
            "contradicted": 0,
            "insufficient_evidence": 0,
            "not_assessable": 0,
        },
    }
    collection_evidence_metrics = {
        "total_candidates": 0,
        "candidate_found": 0,
        "location_verified": 0,
        "text_verified": 0,
        "relevance_verified": 0,
        "supports_claim": 0,
        "rejected": 0,
    }
    verification_level_metrics = {
        name: {"papers_with_level": 0, "performed": 0, "not_performed": 0}
        for name in (
            "documental_validation",
            "quantitative_consistency",
            "independent_recalculation",
            "computational_reproduction",
        )
    }
    provenance_metrics: dict[str, object] = {
        "executions_total": 0,
        "executions_linked": 0,
        "quantitative_checks": 0,
        "checks_with_execution": 0,
        "operations": {},
    }
    control_metrics: dict[str, int] = {
        "applicable": 0,
        "passed": 0,
        "failed": 0,
        "inconclusive": 0,
        "not_applicable": 0,
        "cannot_evaluate": 0,
        "not_evaluated": 0,
    }
    evidence_match_metrics: dict[str, object] = {
        "literal": 0,
        "terms": 0,
        "bm25": 0,
        "semantic": 0,
        "none": 0,
        "rejected": 0,
        "rejection_reasons": {},
    }
    citation_stage_metrics = {
        name: {"numerator": 0, "denominator": 0}
        for name in ("text_exists", "location_correct", "source_correct", "claim_relevant", "claim_supported")
    }
    consistency_metrics = {
        "contradictions_detected": 0,
        "contradictions_resolved": 0,
        "contradictions_pending": 0,
        "summary_consistent": {"numerator": 0, "denominator": 0},
        "recommendation_consistent": {"numerator": 0, "denominator": 0},
        "confidence_calibrated": {"numerator": 0, "denominator": 0},
        "pre_publication_blocking_errors": 0,
        "pre_publication_passed": {"numerator": 0, "denominator": 0},
    }
    discrepancy_metrics = {"explained": 0, "unresolved": 0, "inconclusive": 0}
    sample_metrics = {"clarified": 0, "possible_discrepancy": 0, "confirmed_inconsistency": 0}
    quantitative_outcomes = {name: 0 for name in QUANTITATIVE_OUTCOMES}
    recalculation_metrics = {"recalculated": 0, "quantitative_checks": 0}
    per_paper_seconds: dict[str, float] = {}
    per_paper: dict[str, dict[str, object]] = {}
    total_in_tokens = 0
    total_out_tokens = 0
    total_cost = 0.0
    cache_hits = 0
    fallback_any = False
    completed_papers = 0

    total_retries = 0
    total_retry_wait = 0.0
    total_429 = 0

    for dossier, stats, p_sec, usage in results:
        dossiers.append(dossier)
        grounding_stats[dossier.paper_id] = stats
        claims = dossier.evidence_check or []
        claim_counts = claim_metrics_payload(summarize_claim_outcomes(claims))
        for key, value in claim_counts.items():
            if key in ("verdicts", "scientific_status"):
                source = collection_claim_metrics.setdefault(key, {})
                for sub_key, sub_value in value.items():
                    source[sub_key] = int(source.get(sub_key, 0)) + int(sub_value)
            else:
                collection_claim_metrics[key] = int(collection_claim_metrics.get(key, 0)) + int(value)
        for qcheck in dossier.data_and_code_check.quantitative_checks:
            if qcheck.category != "quantitative":
                continue
            recalculation_metrics["quantitative_checks"] += 1
            if (
                qcheck.status in {"verified", "discrepancy"}
                and qcheck.data_used.strip()
                and (qcheck.calculation_method or qcheck.procedure).strip()
                and qcheck.recomputed_result.strip()
            ):
                recalculation_metrics["recalculated"] += 1

        evidence_states = {
            "total_candidates": 0,
            "candidate_found": 0,
            "location_verified": 0,
            "text_verified": 0,
            "relevance_verified": 0,
            "supports_claim": 0,
            "rejected": 0,
        }
        for claim in claims:
            for candidate in claim.candidate_evidences:
                state = candidate.state.lower()
                evidence_states["total_candidates"] += 1
                evidence_states["candidate_found"] += 1
                evidence_states["location_verified"] += int(candidate.location_verified)
                evidence_states["text_verified"] += int(candidate.text_verified)
                evidence_states["relevance_verified"] += int(candidate.relevance_verified)
                evidence_states["supports_claim"] += int(candidate.supports_claim)
                evidence_states["rejected"] += int(state == "rejected")
                for stage, attr in (("text_exists", "text_verified"), ("location_correct", "location_correct"), ("source_correct", "source_correct"), ("claim_relevant", "relevance_verified")):
                    citation_stage_metrics[stage]["denominator"] += 1
                    citation_stage_metrics[stage]["numerator"] += int(bool(getattr(candidate, attr, False)))
            citation_stage_metrics["claim_supported"]["denominator"] += 1
            citation_stage_metrics["claim_supported"]["numerator"] += int(
                claim.verdict == "Verified" and claim.scientific_status == "SUPPORTED"
                and any(c.claim_supported for c in claim.candidate_evidences)
            )
        for record in dossier.sample_discrepancies:
            sample_metrics[record.classification] = sample_metrics.get(record.classification, 0) + 1
        for comparison in dossier.metric_comparisons:
            outcome, _reason = classify_metric_comparison(comparison)
            if outcome == "consistent":
                discrepancy_metrics["explained"] += 1
            elif outcome == "confirmed_discrepancy":
                discrepancy_metrics["unresolved"] += 1
            elif outcome in {"not_comparable", "insufficient_information"}:
                discrepancy_metrics["inconclusive"] += 1
        paper_quantitative_outcomes = {name: 0 for name in QUANTITATIVE_OUTCOMES}
        for record in (dossier.verification_register.records if dossier.verification_register else []):
            if record.outcome in quantitative_outcomes:
                quantitative_outcomes[record.outcome] += 1
                paper_quantitative_outcomes[record.outcome] += 1
        for key, value in evidence_states.items():
            collection_evidence_metrics[key] += value

        level_states: dict[str, dict[str, object]] = {}
        for level in dossier.verification_levels:
            slot = verification_level_metrics.get(level.level)
            if slot is None:
                continue
            slot["papers_with_level"] = int(slot["papers_with_level"]) + 1
            performed = bool(level.performed)
            slot["performed"] = int(slot["performed"]) + int(performed)
            slot["not_performed"] = int(slot["not_performed"]) + int(not performed)
            level_states[level.level] = {"performed": performed, "status": level.status}

        execution_ids = {rec.execution_id for rec in dossier.data_and_code_check.execution_records}
        provenance_metrics["executions_total"] = int(provenance_metrics["executions_total"]) + len(execution_ids)
        operations = provenance_metrics["operations"]
        assert isinstance(operations, dict)
        for record in dossier.data_and_code_check.execution_records:
            operations[record.operation] = int(operations.get(record.operation, 0)) + 1
        linked_ids: set[str] = set()
        for qc in dossier.data_and_code_check.quantitative_checks:
            provenance_metrics["quantitative_checks"] = int(provenance_metrics["quantitative_checks"]) + 1
            if qc.execution_id and qc.execution_id in execution_ids:
                linked_ids.add(qc.execution_id)
                provenance_metrics["checks_with_execution"] = int(provenance_metrics["checks_with_execution"]) + 1
        provenance_metrics["executions_linked"] = int(provenance_metrics["executions_linked"]) + len(linked_ids)

        for level in dossier.verification_levels:
            for control in level.controls:
                control_metrics[control.applicability] = control_metrics.get(control.applicability, 0) + 1
                control_metrics[control.status] = control_metrics.get(control.status, 0) + 1

        for check in dossier.evidence_check:
            for candidate in check.candidate_evidences:
                match_type = candidate.match_type or "none"
                evidence_match_metrics[match_type] = int(evidence_match_metrics.get(match_type, 0)) + 1
                if candidate.state == "REJECTED":
                    evidence_match_metrics["rejected"] = int(evidence_match_metrics["rejected"]) + 1
                    reasons = evidence_match_metrics["rejection_reasons"]
                    assert isinstance(reasons, dict)
                    reason = (candidate.rejection_reason or "sin motivo").split(".")[0][:90]
                    reasons[reason] = int(reasons.get(reason, 0)) + 1

        ics = dossier.internal_contradictions or []
        consistency_metrics["contradictions_detected"] = int(consistency_metrics["contradictions_detected"]) + len(ics)
        consistency_metrics["contradictions_resolved"] = int(consistency_metrics["contradictions_resolved"]) + sum(
            1 for ic in ics if ic.resolution_status == "reconciled"
        )
        consistency_metrics["contradictions_pending"] = int(consistency_metrics["contradictions_pending"]) + sum(
            1 for ic in ics if ic.resolution_status != "reconciled"
        )
        pp = dossier.pre_publication_report
        pp_checks = {c.check_id: c for c in (pp.checks if pp else [])}
        consistency_metrics["summary_consistent"]["denominator"] += 1
        if pp_checks.get("PP-01") and pp_checks["PP-01"].passed:
            consistency_metrics["summary_consistent"]["numerator"] += 1
        consistency_metrics["recommendation_consistent"]["denominator"] += 1
        if pp_checks.get("PP-05") and pp_checks["PP-05"].passed:
            consistency_metrics["recommendation_consistent"]["numerator"] += 1
        consistency_metrics["confidence_calibrated"]["denominator"] += 1
        if pp_checks.get("PP-06") and pp_checks["PP-06"].passed:
            consistency_metrics["confidence_calibrated"]["numerator"] += 1
        consistency_metrics["pre_publication_passed"]["denominator"] += 1
        if pp and pp.passed:
            consistency_metrics["pre_publication_passed"]["numerator"] += 1
        consistency_metrics["pre_publication_blocking_errors"] = int(consistency_metrics["pre_publication_blocking_errors"]) + len(
            pp.blocking_errors if pp else []
        )
        per_paper_seconds[dossier.paper_id] = p_sec
        p_in = int(usage["input_tokens"])
        p_out = int(usage["output_tokens"])
        p_cost = float(usage["cost_usd"])
        p_fb = bool(usage.get("fallback_used", False))
        p_retries = int(usage.get("retries", 0))
        p_wait = float(usage.get("retry_wait_seconds", 0.0))
        p_429 = int(usage.get("rate_limit_429_count", 0))
        total_retries += p_retries
        total_retry_wait += p_wait
        total_429 += p_429
        fallback_any = fallback_any or p_fb
        if not usage.get("is_contingency"):
            completed_papers += 1
        per_paper[dossier.paper_id] = {
            "elapsed_seconds": p_sec,
            "wall_time_seconds": p_sec,
            "retry_wait_seconds": round(p_wait, 3),
            "retries": p_retries,
            "llm_attempts": int(usage.get("llm_attempts", 0) or 0),
            "rate_limit_429_count": p_429,
            "input_tokens": p_in,
            "output_tokens": p_out,
            "cost_usd": p_cost,
            "model": usage.get("model_used", model_name),
            "fallback_used": p_fb,
            "llm_cache_hits": int(usage.get("llm_cache_hits", 0)),
            "status": "contingency" if usage.get("is_contingency") else "ok",
            "error_cause": usage.get("error_cause"),
            "repaired_on_retry": bool(usage.get("repaired_on_retry", False)),
            "omitted_chunks": int(usage.get("omitted_chunks", 0)),
            "verified_citations": int(stats.get("verified_citations", 0)),
            "total_citations": int(stats.get("total_citations", 0)),
            "grounding_rate": stats.get("grounding_rate"),
            "claim_metrics": claim_counts,
            "evidence_validation": evidence_states,
            "verification_levels": level_states,
            "reference_metrics": {
                "total": dossier.indicators.total_references if dossier.indicators else 0,
                "located": dossier.indicators.located_references if dossier.indicators else 0,
                "literal": dossier.indicators.literal_references if dossier.indicators else 0,
                "grounded": dossier.indicators.grounded_references if dossier.indicators else 0,
                "direct_support": dossier.indicators.directly_supporting_references if dossier.indicators else 0,
            },
            "quantitative_outcomes": paper_quantitative_outcomes,
        }
        total_in_tokens += p_in
        total_out_tokens += p_out
        total_cost += p_cost
        cache_hits += int(usage.get("cached", 0))

    try:
        summary = build_collection_summary(collection_dir.name, dossiers)
    except Exception as exc:
        # A synthesis failure must never abort the run or discard the dossiers.
        summary = CollectionSummary(
            collection_name=collection_dir.name,
            papers_reviewed=[dossier.paper_id for dossier in dossiers],
            further_evidence_needed=[
                f"Collection synthesis failed ({type(exc).__name__}: {exc}); individual dossiers are still available."
            ],
        )
    (out_dir / "collection_summary.json").write_text(summary.model_dump_json(indent=2), encoding="utf-8")

    collection_md = ["# Collection Summary", "", f"Papers reviewed: {len(dossiers)}", "", "## Conflicting findings"]
    collection_md.extend(f"- {x}" for x in summary.conflicting_findings)
    if not summary.conflicting_findings:
        collection_md.append("- No cross-paper contradiction was established from available reports.")
    collection_md.extend(["", "## Shared data"])
    collection_md.extend(f"- {x}" for x in summary.shared_data_studies)
    if not summary.shared_data_studies:
        collection_md.append("- No explicit shared cohort or accession identifier was found in the verified claim citations.")
    collection_md.extend(["", "## Further evidence needed", *(f"- {x}" for x in summary.further_evidence_needed)])

    collection_md.extend(["", "## Verification overview"])
    verification_keys = (
        ("total", "Total checks"),
        ("executed", "Executed"),
        ("satisfactory", "Satisfactory"),
        ("discrepancies", "Discrepancies"),
        ("inconclusive", "Inconclusive"),
        ("not_performed", "Not performed"),
        ("execution_errors", "Execution errors"),
    )
    if summary.verification_overview:
        collection_md.extend(
            f"- {label}: {summary.verification_overview.get(key, 0)}"
            for key, label in verification_keys
        )
    else:
        collection_md.append("- No verification ledger was available.")

    collection_md.extend(["", "## Findings overview"])
    if summary.finding_overview:
        collection_md.extend(
            f"- {finding_type}: {count}"
            for finding_type, count in sorted(summary.finding_overview.items())
        )
    else:
        collection_md.append("- No classified findings were recorded.")

    collection_md.extend(["", "## Comparability notes"])
    if summary.comparability_notes:
        collection_md.extend(f"- {note}" for note in summary.comparability_notes)
    else:
        collection_md.append("- No cross-paper metric or sample-size comparability issue was recorded.")

    collection_md.extend(["", "## Economic analysis"])
    if summary.economic_analysis_notes:
        collection_md.extend(f"- {note}" for note in summary.economic_analysis_notes)
    else:
        collection_md.append("- No cost, cost-benefit, cost-effectiveness, or cost-utility claim was recorded.")

    (out_dir / "collection_summary.md").write_text("\n".join(collection_md) + "\n", encoding="utf-8")

    docs_hash = compute_documents_hash(paper_dirs)
    all_chunks: list[EvidenceChunk] = []
    for pdir in paper_dirs:
        cfile = out_dir / pdir.name / "chunks.jsonl"
        if cfile.is_file():
            for line in cfile.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    all_chunks.append(EvidenceChunk.model_validate_json(line))
    chunks_hash = compute_chunks_hash(all_chunks)
    prev_manifests: list[RunManifest] = []
    hist_dir = out_dir / ".history"
    if hist_dir.is_dir():
        for hsub in sorted(hist_dir.iterdir(), reverse=True):
            mf = hsub / "manifest.json"
            if mf.is_file():
                try:
                    prev_manifests.append(RunManifest.model_validate_json(mf.read_text(encoding="utf-8")))
                except Exception:
                    pass
    manifest = RunManifest(
        run_id=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"),
        created_at_iso=datetime.now(timezone.utc).isoformat(),
        model="dry-run" if use_dry_run else f"{provider}:{model_name}",
        prompt_version=PROMPT_VERSION,
        config={**LLM_DETERMINISTIC_CONFIG, "fast_mode": fast_mode},
        documents_hash=docs_hash,
        chunks_hash=chunks_hash,
    )
    run_kind, parent_rid = classify_run_kind(manifest, prev_manifests)
    manifest.run_kind = run_kind  # type: ignore[assignment]
    manifest.parent_run_id = parent_rid
    (out_dir / "manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    import resource

    peak_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)
    total_llm_calls = sum(int(r[3].get("llm_calls", 0) or 0) for r in results)
    total_llm_attempts = sum(int(r[3].get("llm_attempts", 0) or 0) for r in results)
    stage_totals = {
        "extract_and_assets_s": round(sum(float((r[3].get("stage_timings") or {}).get("extract_and_assets_s", 0.0)) for r in results), 3),
        "review_s": round(sum(float((r[3].get("stage_timings") or {}).get("review_s", 0.0)) for r in results), 3),
        "verify_s": round(sum(float((r[3].get("stage_timings") or {}).get("verify_s", 0.0)) for r in results), 3),
    }

    elapsed = round(time.perf_counter() - t0, 2)
    spent_usd = round(run_budget_spent(), 6)
    prov_label = "OpenAI" if provider == "openai" else "Google Gemini"
    run_meta = {
        "mode": "dry-run" if use_dry_run else f"{provider}:{model_name}",
        "provider": prov_label if not use_dry_run else None,
        "model": model_name if not use_dry_run else None,
        "prompt_version": PROMPT_VERSION,
        "run_kind": run_kind,
        "documents_hash": docs_hash,
        "chunks_hash": chunks_hash,
        "llm_config": LLM_DETERMINISTIC_CONFIG,
        "fast_mode": fast_mode,
        "fast_timeout_circuit_open": any(
            str(result[3].get("error_cause")) == "timeout_circuit_open"
            for result in results
        ),
        "concurrency": conc,
        "fallback_used": fallback_any,
        "papers_count": len(dossiers),
        "papers_completed": completed_papers,
        "papers_failed": len(dossiers) - completed_papers,
        "cache_hits": cache_hits,
        "llm_cache_hits": sum(int(row.get("llm_cache_hits", 0)) for row in per_paper.values()),
        "max_run_cost_usd": max_run_cost,
        "run_cost_spent_usd": spent_usd,
        "budget_exceeded": budget_exceeded,
        "total_llm_calls": total_llm_calls,
        "total_llm_attempts": total_llm_attempts,
        "peak_memory_mb": peak_mb,
        "stage_timings": stage_totals,
        "elapsed_seconds": elapsed,
        "wall_time_seconds": elapsed,
        "retry_wait_seconds": round(total_retry_wait, 3),
        "total_retries": total_retries,
        "rate_limit_429_count": total_429,
        "sum_paper_seconds": round(sum(per_paper_seconds.values()), 3),
        "per_paper_seconds": per_paper_seconds,
        "per_paper": per_paper,
        "input_tokens": total_in_tokens,
        "output_tokens": total_out_tokens,
        "cost_usd": round(total_cost, 6),
        "grounding_stats": grounding_stats,
        "claim_metrics": collection_claim_metrics,
        "evidence_validation": collection_evidence_metrics,
        "citation_validation": citation_stage_metrics,
        "quantitative_validation": {
            "values_recalculated": {
                "numerator": recalculation_metrics["recalculated"],
                "denominator": recalculation_metrics["quantitative_checks"],
            },
            "complete_reproductions": {
                "numerator": int(verification_level_metrics["computational_reproduction"]["performed"]),
                "denominator": int(verification_level_metrics["computational_reproduction"]["papers_with_level"]),
            },
            "discrepancies_explained": {"numerator": discrepancy_metrics["explained"], "denominator": discrepancy_metrics["explained"] + discrepancy_metrics["unresolved"] + discrepancy_metrics["inconclusive"]},
            "unresolved_problems": {"numerator": discrepancy_metrics["unresolved"], "denominator": discrepancy_metrics["explained"] + discrepancy_metrics["unresolved"] + discrepancy_metrics["inconclusive"]},
            "inconclusive_comparisons": {"numerator": discrepancy_metrics["inconclusive"], "denominator": discrepancy_metrics["explained"] + discrepancy_metrics["unresolved"] + discrepancy_metrics["inconclusive"]},
        },
        "verification_level_metrics": verification_level_metrics,
        "quantitative_outcomes": quantitative_outcomes,
        "sample_size_validation": sample_metrics,
        "provenance_metrics": provenance_metrics,
        "control_applicability_metrics": control_metrics,
        "evidence_match_metrics": evidence_match_metrics,
        "consistency_validation": consistency_metrics,
    }
    meta_json = json.dumps(run_meta, indent=2)
    (out_dir / "run_metrics.json").write_text(meta_json, encoding="utf-8")
    (out_dir / "run_stats.json").write_text(meta_json, encoding="utf-8")
    run_log = {
        "run_kind": run_kind,
        "mode": run_meta["mode"],
        "fast_mode": fast_mode,
        "engine_version": ENGINE_VERSION,
        "prompt_version": PROMPT_VERSION,
        "max_run_cost_usd": max_run_cost,
        "budget_exceeded": budget_exceeded,
        "cache_hits": cache_hits,
        "llm_cache_hits": run_meta["llm_cache_hits"],
        "papers": [
            {
                "paper_id": paper_id,
                "model": row.get("model"),
                "engine_version": ENGINE_VERSION,
                "llm_attempts": row.get("llm_attempts", 0),
                "input_tokens": row.get("input_tokens"),
                "output_tokens": row.get("output_tokens"),
                "cost_usd": row.get("cost_usd"),
                "elapsed_seconds": row.get("elapsed_seconds"),
                "llm_cache_hits": row.get("llm_cache_hits", 0),
                "status": row.get("status"),
                "error_cause": row.get("error_cause"),
            }
            for paper_id, row in per_paper.items()
        ],
        "totals": {
            "papers": len(per_paper),
            "llm_attempts": total_llm_attempts,
            "input_tokens": total_in_tokens,
            "output_tokens": total_out_tokens,
            "cost_usd": round(total_cost, 6),
        },
    }
    (out_dir / "run_log.json").write_text(json.dumps(run_log, indent=2), encoding="utf-8")
    paper_metrics = {
        "mode": run_meta["mode"],
        "fast_mode": fast_mode,
        "engine_version": ENGINE_VERSION,
        "measurement_kind": {
            "elapsed_seconds": "measured",
            "tokens": "measured_from_provider_usage",
            "cost_usd": "estimated_from_token_pricing",
        },
        "papers": {
            pid: {
                "elapsed_seconds": row.get("elapsed_seconds"),
                "input_tokens": row.get("input_tokens"),
                "output_tokens": row.get("output_tokens"),
                "cost_usd": row.get("cost_usd"),
                "verified_citations": row.get("verified_citations"),
                "total_citations": row.get("total_citations"),
                "claim_metrics": row.get("claim_metrics"),
            }
            for pid, row in per_paper.items()
        },
        "totals": {
            "papers": len(per_paper),
            "elapsed_seconds": elapsed,
            "input_tokens": total_in_tokens,
            "output_tokens": total_out_tokens,
            "cost_usd": round(total_cost, 6),
        },
    }
    (out_dir / "paper_metrics.json").write_text(json.dumps(paper_metrics, indent=2), encoding="utf-8")
    configure_run_budget(None)
    return run_meta


def write_bench_report(meta: dict[str, object], dest_path: Path) -> None:
    """Write measured per-paper benchmark table, averages, and totals to RUN_DETAILS.md."""
    from datetime import datetime, timezone

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    per_paper: dict[str, dict[str, object]] = meta.get("per_paper", {})  # type: ignore[assignment]
    n = max(len(per_paper), 1)
    provider = str(meta.get("provider") or "Offline")
    model_name = str(meta.get("model") or "")
    is_openai = "openai" in provider.lower() or model_name.startswith(("gpt-", "o1-", "o3-", "o4-"))
    pricing = (
        "`$0.40 / 1M` input tokens, `$1.60 / 1M` output tokens (OpenAI gpt-4.1-mini)"
        if is_openai
        else "`$0.075 / 1M` input tokens, `$0.30 / 1M` output tokens (Gemini Flash-Lite)"
    )
    completed = int(meta.get("papers_completed", len(per_paper) - sum(1 for r in per_paper.values() if r.get("status") == "contingency")) or 0)
    failed = int(meta.get("papers_failed", sum(1 for r in per_paper.values() if r.get("status") == "contingency")) or 0)
    lines = [
        f"# Run details (measured {now_str})",
        "",
        f"- **Mode / Model**: `{meta.get('mode')}` (fallback used: `{meta.get('fallback_used')}`)",
        f"- **Provider**: {provider}",
        f"- **Pricing assumption (estimated USD)**: {pricing}",
        f"- **Wall-clock collection time (measured)**: **{meta.get('elapsed_seconds')} s**",
        f"- **Sum of per-paper times (measured)**: **{meta.get('sum_paper_seconds')} s**",
        f"- **Papers completed**: **{completed} / {len(per_paper)}** (technical failures: **{failed}**)",
        "",
        "| Paper | Status | Time (s) [measured] | Input tokens [measured] | Output tokens [measured] | Cost USD [estimated] | Model | Verified / Total citations [measured] |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :--- | :---: |",
    ]
    for pid, row in per_paper.items():
        status = str(row.get("status") or "ok")
        lines.append(
            f"| `{pid}` | {status} | {row['elapsed_seconds']} | {row['input_tokens']} | {row['output_tokens']} | "
            f"${float(row['cost_usd']):.6f} | `{row['model']}` | {row['verified_citations']}/{row['total_citations']} |"
        )
    avg_sec = round(float(meta.get("sum_paper_seconds", 0.0)) / n, 2)
    avg_in = round(int(meta.get("input_tokens", 0)) / n, 1)
    avg_out = round(int(meta.get("output_tokens", 0)) / n, 1)
    avg_cost = float(meta.get("cost_usd", 0.0)) / n
    tot_ver = sum(int(r["verified_citations"]) for r in per_paper.values())
    tot_cit = sum(int(r["total_citations"]) for r in per_paper.values())
    lines.append(f"| **Average** | — | **{avg_sec}** | **{avg_in}** | **{avg_out}** | **${avg_cost:.6f}** | — | — |")
    lines.append(
        f"| **Total** | — | **{meta.get('elapsed_seconds')} (wall)** | **{meta.get('input_tokens')}** | "
        f"**{meta.get('output_tokens')}** | **${float(meta.get('cost_usd', 0.0)):.6f}** | — | **{tot_ver}/{tot_cit}** |"
    )
    if failed:
        lines.extend(
            [
                "",
                f"> **Nota de honestidad:** {failed} paper(s) con estado `contingency` fallaron antes de revisar la evidencia. "
                "No reciben recomendación editorial y no cuentan como papers completados.",
            ]
        )
        if any(
            str(r.get("status")) == "contingency" and int(r.get("input_tokens", 0) or 0) == 0
            for r in per_paper.values()
        ):
            lines.append(
                "> Los papers `contingency` con 0 tokens provienen de una ejecución anterior a la corrección "
                "de contabilidad; las ejecuciones actuales conservan los tokens y el costo del intento fallido."
            )
    dest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    _load_dotenv()
    default_prov = resolve_provider(os.environ.get("PAPERAUDIT_MODEL"))
    default_model = os.environ.get("PAPERAUDIT_MODEL") or (
        "gpt-4.1-mini" if default_prov == "openai" else os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    )
    parser = argparse.ArgumentParser(description="PaperAudit — AI Robotix Scientific Paper Reviewer")
    parser.add_argument("--collection", type=Path, default=Path("data"), help="Collection directory")
    parser.add_argument("--out", type=Path, default=Path("outputs"), help="Output directory")
    parser.add_argument("--model", type=str, default=default_model, help="Gemini model")
    parser.add_argument("--dry-run", action="store_true", help="Run offline without LLM API calls")
    parser.add_argument(
        "--fast", action="store_true",
        help="Fast LLM mode: one review pass, at most one request retry, no whole-paper timeout retry",
    )
    parser.add_argument("--use-cache", action="store_true", help="Enable disk hash cache")
    parser.add_argument("--bench", action="store_true", help="Sequential no-cache benchmark and update RUN_DETAILS.md")
    parser.add_argument("--fetch-cited-data", action="store_true", help="Opt-in download of public cited accessions (off by default)")
    parser.add_argument("--agent-plan", action="store_true", help="Enable the extensible audit-agent plan (off by default)")
    args = parser.parse_args()

    prov = resolve_provider(args.model)
    if not args.dry_run:
        if prov == "openai" and not os.environ.get("OPENAI_API_KEY"):
            print("ERROR: OPENAI_API_KEY is not set. Export OPENAI_API_KEY or pass --dry-run.", file=sys.stderr)
            sys.exit(1)
        if prov == "gemini" and not os.environ.get("GEMINI_API_KEY"):
            print("ERROR: GEMINI_API_KEY is not set. Export GEMINI_API_KEY or pass --dry-run.", file=sys.stderr)
            sys.exit(1)

    meta = run_pipeline(
        args.collection,
        args.out,
        model_name=args.model,
        dry_run=args.dry_run,
        use_cache=False if args.bench else args.use_cache,
        max_concurrency=1 if args.bench else None,
        agent_plan=args.agent_plan,
        fast_mode=args.fast,
    )
    if args.bench:
        write_bench_report(meta, Path(__file__).resolve().parent.parent / "RUN_DETAILS.md")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
