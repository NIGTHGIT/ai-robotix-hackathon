"""Review dossier and collection summary generator (Gemini API + offline dry-run)."""

from __future__ import annotations

import json
import math
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, deque
from pathlib import Path
from pydantic import BaseModel, Field, ValidationError

from models import (
    Citation,
    ClaimCheck,
    ClaimRecoveryOutput,
    CollectionSummary,
    DataCodeCheck,
    EvidenceChunk,
    ReportingGaps,
    ReviewDossier,
)
from recovery import apply_recovery_output, build_candidates, build_recovery_prompt, unresolved_claims
from verifier import verify_dossier_grounding


EVIDENCE_TERMS = (
    "table", "figure", "ci", "confidence", "p=", "p<", "p =", "p <",
    "odds", "hazard", "ratio", "sensitivity", "specificity", "auc",
    "n=", "participants", "patients", "cohort", "limitation", "bias",
    "reproduc",
)


# ---------------------------------------------------------------------------
# Budget guard and LLM response cache (no API call is made twice)
# ---------------------------------------------------------------------------


class RunBudgetExceeded(RuntimeError):
    """Raised when the accumulated LLM cost of a run exceeds MAX_RUN_COST_USD."""


_BUDGET_LOCK = threading.Lock()
_RUN_BUDGET: dict[str, float | None] = {"limit": None, "spent": 0.0}
_LLM_CACHE_LOCK = threading.Lock()


def configure_run_budget(limit_usd: float | None) -> None:
    """Set the per-run USD cap (None or <= 0 disables it) and reset the counter."""
    with _BUDGET_LOCK:
        _RUN_BUDGET["limit"] = limit_usd if (limit_usd is not None and limit_usd > 0) else None
        _RUN_BUDGET["spent"] = 0.0


def run_budget_spent() -> float:
    with _BUDGET_LOCK:
        return float(_RUN_BUDGET["spent"] or 0.0)


def run_budget_limit() -> float | None:
    """Return the configured per-run cap, if budget enforcement is enabled."""
    with _BUDGET_LOCK:
        limit = _RUN_BUDGET["limit"]
        return float(limit) if limit is not None else None


def charge_run_budget(
    cost_usd: float,
    *,
    telemetry: dict[str, object] | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    keep_current_response: bool = False,
) -> None:
    """Accumulate cost and abort (without retries) once the run cap is exceeded."""
    with _BUDGET_LOCK:
        limit = _RUN_BUDGET["limit"]
        _RUN_BUDGET["spent"] = round(float(_RUN_BUDGET["spent"] or 0.0) + max(0.0, float(cost_usd)), 6)
        spent = float(_RUN_BUDGET["spent"])
    if limit is not None and spent > float(limit):
        if keep_current_response:
            if telemetry is not None:
                telemetry["budget_exceeded"] = True
            return
        err = RunBudgetExceeded(
            f"MAX_RUN_COST_USD={float(limit):.4f} exceeded (spent ${spent:.4f}); aborting without retries."
        )
        if telemetry is not None:
            setattr(err, "paper_telemetry", {**telemetry, "input_tokens": input_tokens, "output_tokens": output_tokens})
        raise err


def _llm_cache_enabled() -> bool:
    return os.environ.get("PAPERAUDIT_LLM_CACHE", "").strip().lower() in {"1", "true", "yes", "on"}


def _llm_cache_dir() -> Path:
    return Path(os.environ.get("PAPERAUDIT_LLM_CACHE_DIR") or ".cache/llm")


def _llm_cache_key(model_name: str, prompt: str, schema_cls: type[BaseModel], params: dict[str, object]) -> str:
    import hashlib

    payload = json.dumps(
        {"model": model_name, "prompt": prompt, "schema": schema_cls.__name__, "params": params},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _llm_cache_read(key: str) -> dict[str, object] | None:
    if not _llm_cache_enabled():
        return None
    path = _llm_cache_dir() / f"{key}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _llm_cache_write(key: str, content: str, meta: dict[str, object]) -> None:
    if not _llm_cache_enabled():
        return
    with _LLM_CACHE_LOCK:
        directory = _llm_cache_dir()
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{key}.json").write_text(
            json.dumps({"content": content, **meta}, ensure_ascii=False),
            encoding="utf-8",
        )



def _bm25_score(chunk: EvidenceChunk, avg_len: float) -> float:
    """Lightweight BM25-style evidence density score for chunk selection."""
    tokens = re.findall(r"[a-z0-9=%.<>]+", chunk.text.lower())
    if not tokens:
        return 0.0
    counts = Counter(tokens)
    dl = len(tokens)
    k1, b = 1.5, 0.75
    score = 0.0
    for term in EVIDENCE_TERMS:
        tf = counts.get(term, 0)
        if tf:
            score += (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / max(avg_len, 1.0)))
    if chunk.section.lower() in {"abstract", "methods", "materials and methods", "results"}:
        score += 1.5
    return score


class _RateLimiter:
    """Thread-safe sliding-window RPM/TPM rate limiter using stdlib only."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._req_times: deque[float] = deque()
        self._tok_events: deque[tuple[float, int]] = deque()

    def acquire(self, est_tokens: int = 4000) -> float:
        rpm = int(os.environ.get("PAPERAUDIT_RPM", "40") or "0")
        tpm = int(os.environ.get("PAPERAUDIT_TPM", "500000") or "0")
        if rpm <= 0 and tpm <= 0:
            return 0.0
        waited = 0.0
        while True:
            sleep_for = 0.0
            with self._lock:
                now = time.monotonic()
                cutoff = now - 60.0
                while self._req_times and self._req_times[0] < cutoff:
                    self._req_times.popleft()
                while self._tok_events and self._tok_events[0][0] < cutoff:
                    self._tok_events.popleft()

                if rpm > 0 and len(self._req_times) >= rpm:
                    sleep_for = max(sleep_for, self._req_times[0] + 60.05 - now)
                used_tok = sum(t for _, t in self._tok_events)
                if tpm > 0 and used_tok + est_tokens > tpm and self._tok_events:
                    sleep_for = max(sleep_for, self._tok_events[0][0] + 60.05 - now)

                if sleep_for <= 0.0:
                    self._req_times.append(now)
                    self._tok_events.append((now, est_tokens))
                    return round(waited, 3)

            time.sleep(min(sleep_for, 5.0))
            waited += min(sleep_for, 5.0)


_RATE_LIMITER = _RateLimiter()


def classify_api_error(exc: Exception) -> tuple[str, bool]:
    """Classify an API exception into (cause, is_transient)."""
    msg = str(exc).lower()
    if isinstance(exc, RunBudgetExceeded) or "max_run_cost_usd" in msg:
        return "budget_exceeded", False
    if isinstance(exc, ValidationError) or "validation error" in msg or "literal_error" in msg:
        return "schema_validation", True
    if any(k in msg for k in ("perday", "per_day", "requestsperday", "daily quota", "daily limit")):
        return "daily_quota_exhausted", False
    if any(k in msg for k in ("context length", "token limit", "too many tokens", "maximum context", "413")):
        return "context_too_large", False
    if any(k in msg for k in ("429", "resource_exhausted", "rate limit", "too many requests")):
        return "rate_limit", True
    if any(k in msg for k in ("timeout", "timed out", "deadline exceeded")):
        return "timeout", True
    if any(k in msg for k in ("500", "502", "503", "504", "unavailable", "high demand", "overloaded")):
        return "server_unavailable", True
    return "api_error", False


def _extract_retry_after(exc: Exception) -> float | None:
    """Extract Retry-After seconds from response headers or error text if present."""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else None
    if headers and isinstance(headers, dict):
        ra = headers.get("Retry-After") or headers.get("retry-after")
        if ra is not None:
            try:
                return max(0.5, min(float(ra), 90.0))
            except ValueError:
                pass
    m = re.search(r"retry(?:\s+in|\s+after)?\s+(\d+(?:\.\d+)?)\s*s", str(exc), flags=re.IGNORECASE)
    if m:
        return max(0.5, min(float(m.group(1)), 90.0))
    return None


def _select_context_chunks(
    chunks: list[EvidenceChunk],
    max_chunks: int = 28,
    max_chars: int = 42000,
) -> tuple[list[EvidenceChunk], dict[str, object]]:
    """Balance context across tabular/code summaries, early PDF pages, and BM25 Results/Methods chunks."""
    chunks = sorted(chunks, key=lambda c: (c.source_file, c.page or 0, c.line_start or 0, c.chunk_id))
    non_pdf_all = [c for c in chunks if c.source_type != "pdf"]
    non_pdf_priority = sorted(
        non_pdf_all,
        key=lambda c: (
            0 if ("readme" in c.source_file.lower() or "summary" in c.section.lower() or "overview" in c.section.lower()) else 1,
            c.line_start or 0,
        ),
    )[:8]
    pdf_early = [c for c in chunks if c.source_type == "pdf" and (c.page or 0) <= 3][:6]
    pdf_rest = [c for c in chunks if c.source_type == "pdf" and (c.page or 0) > 3]

    if pdf_rest:
        avg_len = sum(len(c.text.split()) for c in pdf_rest) / len(pdf_rest)
        pdf_rest = sorted(pdf_rest, key=lambda c: _bm25_score(c, avg_len), reverse=True)

    selected: list[EvidenceChunk] = []
    seen: set[str] = set()
    used_chars = 0
    for pool in (non_pdf_priority, pdf_early, pdf_rest):
        for chunk in pool:
            if chunk.chunk_id in seen:
                continue
            chunk_len = min(len(chunk.text), 1500)
            if selected and used_chars + chunk_len > max_chars:
                continue
            selected.append(chunk)
            seen.add(chunk.chunk_id)
            used_chars += chunk_len
            if len(selected) >= max_chunks:
                break
        if len(selected) >= max_chunks:
            break

    omitted_files = sorted({c.source_file for c in chunks if c.chunk_id not in seen})
    meta = {
        "total_chunks": len(chunks),
        "selected_chunks": len(selected),
        "selected_chunk_ids": sorted(seen),
        "omitted_chunks": max(0, len(chunks) - len(selected)),
        "omitted_files_sample": omitted_files[:5],
    }
    return selected, meta


def _format_chunks_for_prompt(chunks: list[EvidenceChunk]) -> str:
    """Format indexed chunks with exact chunk_ids for strict citation grounding."""
    blocks = []
    for c in chunks:
        loc = f"page {c.page}, {c.section}" if c.page else f"{c.section} (L{c.line_start}-{c.line_end})"
        blocks.append(f"[{c.chunk_id}] ({c.source_file} | {loc})\n{c.text[:1500]}")
    return "\n\n---\n\n".join(blocks)


def review_paper_dry_run(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
) -> ReviewDossier:
    """Deterministic offline review dossier for pipeline smoke-testing without API calls."""
    first_pdf = next((c for c in chunks if c.source_type == "pdf"), None)
    if first_pdf is None:
        return ReviewDossier(
            paper_id=paper_id,
            summary=f"Insufficient primary evidence for {paper_id}: no manuscript PDF was indexed.",
            main_claims=["No primary manuscript claims could be extracted because paper.pdf is missing."],
            evidence_check=[
                ClaimCheck(
                    claim_number=1,
                    claim_text="Primary manuscript availability check.",
                    verdict="Cannot be assessed",
                    rationale="Missing primary manuscript PDF; auxiliary files alone cannot support scientific claims.",
                    citations=[],
                )
            ],
            data_and_code_check=DataCodeCheck(
                could_not_run=["Primary manuscript PDF missing; full assessment skipped."] + assets.get("r_and_code_checks", []),
            ),
            reporting_gaps=ReportingGaps(
                documented_problems=[],
                missing_information=["Missing primary manuscript PDF (paper.pdf)."] + assets.get("unreadable_or_binary", []),
            ),
            questions_for_authors=["Please provide a readable primary manuscript PDF (paper.pdf)."],
            recommendation="Major revision",
            confidence="Low",
            recommendation_rationale="Low-confidence abstention: primary manuscript PDF is missing.",
        )
    quote = " ".join(first_pdf.text.split()[:20]) if first_pdf else ""
    cits = (
        [
            Citation(
                chunk_id=first_pdf.chunk_id,
                source_file=first_pdf.source_file,
                location=f"page {first_pdf.page or 1}, {first_pdf.section}",
                evidence_quote=quote,
            )
        ]
        if first_pdf and quote
        else []
    )

    generic = assets.get("generic_checks", [])
    verified_items = assets["csv_checks"] + assets["excel_checks"] + [x.split(": ", 1)[1] for x in generic if x.startswith("PASS: ")]

    return ReviewDossier(
        paper_id=paper_id,
        summary=(
            f"Dry-run structural audit for {paper_id}. Indexed {len(chunks)} evidence fragments "
            f"across paper PDFs, supplementary tables, and documentation."
        ),
        main_claims=[f"Primary study claims from {first_pdf.source_file if first_pdf else 'N/A'} (dry-run mode)."],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Baseline provenance check against indexed source text.",
                verdict="Verified" if cits else "Cannot be assessed",
                rationale="Dry-run mode verified fragment indexing and verbatim quote grounding.",
                citations=cits,
            )
        ],
        data_and_code_check=DataCodeCheck(
            verified=verified_items,
            failed=[x.split(": ", 1)[1] for x in generic if x.startswith(("FAIL: ", "PROBLEM: "))],
            could_not_run=assets["r_and_code_checks"] + assets["unreadable_or_binary"] + [x.split(": ", 1)[1] for x in generic if x.startswith("UNASSESSED: ")],
        ),
        reporting_gaps=ReportingGaps(
            documented_problems=[x.split(": ", 1)[1] for x in generic if x.startswith(("PROBLEM: ", "FAIL: "))],
            missing_information=["Full semantic claim audit requires LLM pass (--dry-run disabled)."] + [x.split(": ", 1)[1] for x in generic if x.startswith("UNASSESSED: ")],
        ),
        questions_for_authors=[
            "Can all headline numerical claims be reproduced directly from the supplied supplementary tables?"
        ],
        recommendation="Major revision" if any(x.startswith(("FAIL:", "PROBLEM:")) for x in generic) else "Minor revision",
        confidence="Low",
        recommendation_rationale="Generated in offline --dry-run mode to validate indexing and grounding.",
    )


class CriticPassOutput(BaseModel):
    """Adversarial methodological critic findings."""

    overstated_or_biased_issues: list[str] = Field(default_factory=list)
    extra_questions_for_authors: list[str] = Field(default_factory=list)


def _extract_usage(response: object) -> tuple[int, int]:
    """Extract (input_tokens, output_tokens) from google-genai response usage_metadata."""
    meta = getattr(response, "usage_metadata", None)
    if not meta:
        return 0, 0
    in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
    out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
    return in_tok, out_tok


def _generate_with_backoff(
    client: object,
    telemetry: dict[str, object] | None = None,
    est_tokens: int = 4000,
    fast_mode: bool = False,
    **kwargs: object,
) -> object:
    """Call Gemini generate_content with rate limiting, Retry-After support, and exponential backoff + jitter."""
    max_retries = max(0, int(os.environ.get("PAPERAUDIT_MAX_RETRIES", "5")))
    if fast_mode:
        max_retries = min(max_retries, 1)
    base_delays = (2.0, 5.0, 10.0, 20.0, 35.0)
    last_exc: Exception | None = None

    for attempt in range(max_retries + 1):
        if telemetry is not None:
            telemetry["api_attempts"] = int(telemetry.get("api_attempts", 0)) + 1
        wait_rl = _RATE_LIMITER.acquire(est_tokens=est_tokens)
        if telemetry is not None and wait_rl > 0:
            telemetry["retry_wait_seconds"] = round(float(telemetry.get("retry_wait_seconds", 0.0)) + wait_rl, 3)
        try:
            return client.models.generate_content(**kwargs)  # type: ignore[attr-defined]
        except Exception as exc:
            cause, is_transient = classify_api_error(exc)
            if telemetry is not None:
                telemetry["last_error_cause"] = cause
                if cause == "rate_limit":
                    telemetry["rate_limit_429_count"] = int(telemetry.get("rate_limit_429_count", 0)) + 1
            if cause == "daily_quota_exhausted":
                raise RuntimeError(f"Daily API quota exhausted ({exc}). Enable billing or switch model.") from exc
            if not is_transient or attempt >= max_retries:
                raise
            last_exc = exc
            retry_after = _extract_retry_after(exc)
            delay = retry_after if retry_after is not None else base_delays[min(attempt, len(base_delays) - 1)]
            sleep_s = delay + random.uniform(0.25, 1.35)
            if telemetry is not None:
                telemetry["retries"] = int(telemetry.get("retries", 0)) + 1
                telemetry["retry_wait_seconds"] = round(float(telemetry.get("retry_wait_seconds", 0.0)) + sleep_s, 3)
            time.sleep(sleep_s)
    raise last_exc  # pragma: no cover


def _call_with_model_fallback(
    client: object,
    primary_model: str,
    fallback_model: str | None,
    telemetry: dict[str, object] | None = None,
    est_tokens: int = 4000,
    fast_mode: bool = False,
    **kwargs: object,
) -> tuple[object, str, bool]:
    """Call primary model; on 404/403 model-access error, switch to fallback_model and warn."""
    try:
        resp = _generate_with_backoff(
            client, telemetry=telemetry, est_tokens=est_tokens, fast_mode=fast_mode,
            model=primary_model, **kwargs
        )
        return resp, primary_model, False
    except Exception as exc:
        msg = str(exc)
        is_model_err = any(code in msg for code in ("404", "403", "NOT_FOUND", "PERMISSION_DENIED"))
        if is_model_err and fallback_model and fallback_model != primary_model:
            print(
                f"WARNING: Primary model '{primary_model}' unavailable ({exc}); switching to fallback '{fallback_model}'.",
                file=sys.stderr,
            )
            resp = _generate_with_backoff(
                client, telemetry=telemetry, est_tokens=est_tokens, fast_mode=fast_mode,
                model=fallback_model, **kwargs
            )
            return resp, fallback_model, True
        raise


def resolve_provider(model_name: str | None = None) -> str:
    """Resolve active LLM provider ('openai' or 'gemini') from env and model name."""
    explicit = (os.environ.get("PAPERAUDIT_PROVIDER") or "").strip().lower()
    if explicit in {"openai", "gemini"}:
        return explicit
    m = (model_name or "").strip().lower()
    if m.startswith(("gpt-", "o1-", "o3-", "o4-")) and os.environ.get("OPENAI_API_KEY"):
        return "openai"
    if os.environ.get("OPENAI_API_KEY") and not os.environ.get("GEMINI_API_KEY"):
        return "openai"
    return "gemini"


def estimate_cost_usd(model_name: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate USD cost for a model call using the same pricing table as the review paths."""
    m = (model_name or "").lower()
    if "4o-mini" in m:
        return round((input_tokens * 0.15 + output_tokens * 0.60) / 1_000_000.0, 6)
    if m.startswith(("gpt-", "o1-", "o3-", "o4-")) or "/gpt-" in m or resolve_provider(model_name) == "openai":
        return round((input_tokens * 0.40 + output_tokens * 1.60) / 1_000_000.0, 6)
    return round((input_tokens * 0.075 + output_tokens * 0.30) / 1_000_000.0, 6)


def _repair_note(schema_cls: type[BaseModel], exc: Exception) -> str:
    """Build a corrective instruction for a model response that failed schema validation."""
    hints = ""
    if schema_cls is ReviewDossier:
        hints = (
            ' Use exactly these values: `evidence_check[].verdict` and `subclaims[].verdict` in '
            '["Verified", "Contradicted", "Cannot be assessed"]; '
            '`recommendation` in ["Accept", "Minor revision", "Major revision", "Reject"]; '
            '`confidence` in ["High", "Medium", "Low"]; '
            '`data_and_code_check.quantitative_checks[].status` in '
            '["verified", "discrepancy", "not_reproducible"].'
        )
    return (
        "Your previous JSON response did not match the required schema. "
        f"Validation error:\n{str(exc)[:1500]}\n"
        "Return the COMPLETE corrected JSON object only, keeping every required field."
        f"{hints}"
    )


def _openai_chat_json(
    prompt: str,
    schema_cls: type[BaseModel],
    model_name: str,
    telemetry: dict[str, object],
    est_tokens: int,
    fast_mode: bool = False,
) -> tuple[BaseModel, int, int]:
    """Call an OpenAI-compatible /chat/completions endpoint.

    JSON mode only guarantees syntactically valid JSON, so responses are validated
    locally. Invalid ones get a repair turn that includes the validation error, and
    token usage from failed validations is preserved in telemetry so a rejected
    dossier is never accounted as a $0 call.
    """
    api_key = os.environ["OPENAI_API_KEY"]
    base_url = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    url = f"{base_url}/chat/completions"

    schema_json = json.dumps(schema_cls.model_json_schema(), ensure_ascii=False)
    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": (
                "You are a scientific peer reviewer. Respond ONLY with a single valid JSON object "
                f"conforming strictly to this JSON Schema:\n{schema_json}"
            ),
        },
        {"role": "user", "content": prompt},
    ]

    max_retries = max(0, int(os.environ.get("PAPERAUDIT_MAX_RETRIES", "5")))
    if fast_mode:
        max_retries = min(max_retries, 1)
    base_delays = (2.0, 5.0, 10.0, 20.0, 35.0)
    last_exc: Exception | None = None

    cache_params = {
        "temperature": 0.0,
        "top_p": 1.0,
        "seed": 42,
        "max_tokens": 16384,
        "response_format": "json_object",
    }
    cache_key = _llm_cache_key(model_name, prompt, schema_cls, cache_params)
    cached = _llm_cache_read(cache_key)
    if cached and isinstance(cached.get("content"), str):
        try:
            parsed_cached = schema_cls.model_validate_json(str(cached["content"]))
        except Exception:
            parsed_cached = None
        if parsed_cached is not None:
            telemetry["llm_cache_hit"] = int(telemetry.get("llm_cache_hit", 0)) + 1
            return parsed_cached, 0, 0

    for attempt in range(max_retries + 1):
        telemetry["api_attempts"] = int(telemetry.get("api_attempts", 0)) + 1
        wait_rl = _RATE_LIMITER.acquire(est_tokens=est_tokens)
        if wait_rl > 0:
            telemetry["retry_wait_seconds"] = round(float(telemetry.get("retry_wait_seconds", 0.0)) + wait_rl, 3)

        payload = json.dumps(
            {
                "model": model_name,
                "temperature": 0.0,
                "top_p": 1.0,
                "seed": 42,
                "max_tokens": 16384,
                "response_format": {"type": "json_object"},
                "messages": messages,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            wrapped = RuntimeError(f"HTTP {exc.code}: {err_body}")
            cause, is_transient = classify_api_error(wrapped)
            telemetry["last_error_cause"] = cause
            if cause == "rate_limit":
                telemetry["rate_limit_429_count"] = int(telemetry.get("rate_limit_429_count", 0)) + 1
            if cause == "daily_quota_exhausted":
                raise RuntimeError(f"Daily API quota exhausted ({err_body}).") from exc
            if not is_transient or attempt >= max_retries:
                raise wrapped from exc
            last_exc = wrapped
            ra = exc.headers.get("Retry-After") if exc.headers else None
            delay = float(ra) if (ra and ra.replace(".", "", 1).isdigit()) else base_delays[min(attempt, len(base_delays) - 1)]
            sleep_s = min(delay, 90.0) + random.uniform(0.25, 1.25)
            telemetry["retries"] = int(telemetry.get("retries", 0)) + 1
            telemetry["retry_wait_seconds"] = round(float(telemetry.get("retry_wait_seconds", 0.0)) + sleep_s, 3)
            time.sleep(sleep_s)
            continue
        except Exception as exc:
            cause, is_transient = classify_api_error(exc)
            telemetry["last_error_cause"] = cause
            if not is_transient or attempt >= max_retries:
                raise
            last_exc = exc
            sleep_s = base_delays[min(attempt, len(base_delays) - 1)] + random.uniform(0.25, 1.25)
            telemetry["retries"] = int(telemetry.get("retries", 0)) + 1
            telemetry["retry_wait_seconds"] = round(float(telemetry.get("retry_wait_seconds", 0.0)) + sleep_s, 3)
            time.sleep(sleep_s)
            continue

        try:
            content = raw["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            telemetry["last_error_cause"] = "malformed_response"
            if attempt >= max_retries:
                raise RuntimeError(f"Malformed chat completion response: {raw!r}") from exc
            last_exc = RuntimeError(f"Malformed chat completion response: {raw!r}")
            time.sleep(1.0)
            continue

        usage = raw.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)

        try:
            parsed = schema_cls.model_validate_json(content)
        except ValidationError as ve:
            telemetry["last_error_cause"] = "schema_validation"
            if attempt >= max_retries:
                err = RuntimeError(
                    f"Schema validation failed for {schema_cls.__name__} after {attempt + 1} attempt(s): {ve}"
                )
                setattr(
                    err,
                    "paper_telemetry",
                    {**telemetry, "input_tokens": in_tok, "output_tokens": out_tok},
                )
                raise err from ve
            telemetry["retries"] = int(telemetry.get("retries", 0)) + 1
            messages = [
                messages[0],
                messages[1],
                {"role": "assistant", "content": str(content)[:12000]},
                {"role": "user", "content": _repair_note(schema_cls, ve)},
            ]
            sleep_s = min(2.0 + attempt, 6.0) + random.uniform(0.25, 1.0)
            telemetry["retry_wait_seconds"] = round(float(telemetry.get("retry_wait_seconds", 0.0)) + sleep_s, 3)
            time.sleep(sleep_s)
            continue

        _llm_cache_write(cache_key, str(content), {"model": model_name, "schema": schema_cls.__name__})
        charge_run_budget(
            estimate_cost_usd(model_name, in_tok, out_tok),
            telemetry=telemetry,
            input_tokens=in_tok,
            output_tokens=out_tok,
            keep_current_response=fast_mode,
        )
        return parsed, in_tok, out_tok

    raise last_exc  # pragma: no cover


def _build_review_prompt(
    paper_id: str,
    context_text: str,
    assets: dict[str, list[str]],
    repair_invalid_citations: bool = False,
) -> str:
    """Build the unified multidisciplinary peer-review prompt for OpenAI and Gemini."""
    return f"""You are a multidisciplinary scientific peer-review team (peer reviewer, biostatistician, ML engineer, reproducibility specialist, and data/code auditor).
Review paper `{paper_id}` using ONLY the indexed evidence fragments and deterministic checks below.

STRICT EVIDENCE RULES:
- NEVER invent citations, page numbers, figures, tables, code lines, statistical tests, or computations.
- Do NOT search the web for other people's assessments or use assessments found outside the supplied paper folder.
- Use the paper, data, code, supplements, and any correction or erratum included in the supplied paper folder. Do not seek external peer reviews, replications, commentaries, reanalyses, or retraction notices.
- If a metric cannot be recomputed from the supplied files, mark it as `not_reproducible` or `Cannot be assessed` and state exactly what is missing.

Deterministic asset & quantitative inspection (actually executed on local files):
- External assessments are not searched for or used; supplied folder contents, including included corrections and errata, are eligible evidence.
- CSV checks: {assets['csv_checks']}
- Excel checks: {assets['excel_checks']}
- R/Code checks: {assets['r_and_code_checks']}
- Unreadable/Binary: {assets['unreadable_or_binary']}
- Deterministic quantitative checks (PASS/FAIL/PROBLEM/CHECK/UNASSESSED): {assets.get('generic_checks', [])}
- Structured execution records (execution_id | operation | source file | output): {[
    f"{rec.get('execution_id')} | {rec.get('operation')} | {rec.get('source_file')} | {rec.get('output')}"
    for rec in assets.get('executions', [])
  ]}
- Deterministic metric-comparison hints (already include dimensions): {assets.get('metric_comparison_hints', [])}
- Automatically detected sample-size candidates: {assets.get('sample_size_candidates', [])}
- Automatically detected economic/cost statements: {assets.get('economic_hints', [])}

SCIENTIFIC PRECISION RULES (apply to every paper and discipline):
A. Citation precision: attach each citation to the specific statement it supports. Use a literal quote from the cited indexed chunk, and cite the smallest exact location available. A nearby passage, table caption, or general description does not support a numerical result unless it contains that result. Split claims when distinct parts rely on different evidence. If no supplied chunk directly supports a statement, say `Cannot be assessed` and identify the missing evidence; never add a citation just to make a claim look sourced.
B. Metric comparability: before calling two values a discrepancy, verify that they share definition, unit, denominator, population, inclusion criteria, calculation method, aggregation level, and (when applicable) confidence interval. If any dimension differs, set `comparability` to `not_equivalent` and `status` to `not_comparable`; explain the difference. If dimensions are missing, set `comparability` to `uncertain` and `status` to `inconclusive`. NEVER declare a discrepancy between different metrics just because their names look similar.
B. Cost vs cost-effectiveness: distinguish (1) an intervention cost/price estimate, (2) a cost comparison, (3) cost-benefit analysis, (4) cost-effectiveness analysis, and (5) cost-utility analysis. A paper that only estimates a price/cost does NOT demonstrate cost-effectiveness. Only mark cost-effectiveness supported when the source documents a comparator, a health outcome, and an incremental analysis (ICER/QALY, perspective, time horizon as applicable). Otherwise use `cannot_be_assessed` or `not_supported` and add a `missing_information` or `methodological_limitation` finding.
C. Sample sizes: when several N values appear, identify each population, the exact location of each number, which analysis uses it, exclusions, and subcohorts. Distinguish `different_populations`, `apparent_discrepancy`, `confirmed_contradiction`, and `insufficient_info`. A confirmed contradiction requires the same population and analysis, plus at least two verified citations. Do not turn a subcohort difference into an error.
D. Findings classification: use exactly `confirmed_error`, `confirmed_contradiction`, `apparent_discrepancy`, `methodological_limitation`, `missing_information`, `not_reproducible`, or `insufficient_evidence`. Do not put methodological limitations or missing information in `documented_problems` or `confirmed_error`. Confirmed errors/contradictions require verified citations or a concrete file/table location.
E. Do not modify a verdict, omit a problem, or soften a finding to make the report look better. Absence of evidence is `Cannot be assessed` / `insufficient_evidence`, never invented support.

Requirements:
1. `summary`: <= 150 words summarizing what the paper claims and found.
2. `main_claims`: numbered core claims.
3. `evidence_check`: for each claim, set `claim_id` (e.g. "C1"), `claim_number`, `claim_text`, `verdict` ("Verified", "Contradicted", "Cannot be assessed"), `rationale`, and `subclaims` (if a claim contains multiple propositions, decompose into atomic `subclaims` like "1a", "1b", each with its own verdict, rationale, and verbatim citations). If a claim cannot be grounded or is only partially supported, set `verdict` to `Cannot be assessed` and explain what is verified vs missing in `subclaims`/`rationale`; a later recovery pass will search the whole folder again. Keep a measured value and a test of significance as separate claims (or at least separate sub-claims): a verified measurement must not be hidden by an unverifiable significance statement, and a significance statement must not inherit support from the measurement.
4. Traceability: do NOT reuse one generic front-matter citation across multiple claims when specific Results, Table, Figure, or Excel chunks exist. Every `Citation` MUST use an exact `chunk_id` from `[...]` below. Use one short, continuous verbatim substring (preferably 20–300 characters) from that exact chunk as `evidence_quote`; never join separate passages with ellipses or paraphrase. Fill `paragraph`, `figure_table`, `sheet_or_cells` (for Excel/CSV), and `why_relevant`.
5. `data_and_code_check`: populate `verified`, `failed`, `could_not_run`, plus `quantitative_checks` ONLY from the deterministic checks above (never invent numbers), `reproducible_with_available_data`, and `missing_for_full_reproduction`. For every quantitative check, set `category` to `structural`, `quantitative`, `methodological`, or `computational`, and fill the metric dimensions (`metric_definition`, `unit`, `denominator`, `population`, `inclusion_criteria`, `calculation_method`, `aggregation_level`, `confidence_interval`, `comparability`, `comparability_reason`) whenever the check compares two values. Distinguish Excel structural checks from full end-to-end scientific reproduction. For every quantitative check that comes from an execution record, set `execution_id` to the exact ID from the structured list; never set it for a value copied from a published table or taken from a method description. Never invent `execution_records`: the deterministic engine writes them and the pipeline discards any record not produced by it.
6. `metric_comparisons`: add one entry for every published-vs-recomputed or published-vs-published metric comparison. Each entry has `published` and `recomputed` MetricSpec objects, `comparability`, `comparability_reason`, `differences`, `status`, `explanation`, and citations when available. If the metrics are not equivalent, `status` MUST be `not_comparable`; if equivalence is not established, `status` MUST be `inconclusive`. Only `equivalent` metrics may receive `status: discrepancy`.
7. `sample_size_investigations`: add one entry per reported population/sample size with `population`, `sample_size`, `location`, `analysis_use`, `exclusions`, `subcohort`, `assessment`, `explanation`, and citations. If the evidence is insufficient, use `insufficient_info`; never guess.
8. `economic_analysis`: classify each cost/economic statement with `claimed_type`, `evidence_quote`, `components_present`, `assessment`, `explanation`, and citations. A price estimate is `intervention_cost`, not `cost_effectiveness`.
9. `findings`: classified findings using the seven types in rule D, with `statement`, `evidence_source`, `locations`, `citations`, `severity`, `confidence`, `explanation`, and `recommended_action`. Keep this register separate from `reporting_gaps`.
10. `reporting_gaps`:
   - `documented_problems`: confirmed problems in the permitted paper/data/code only (no external assessments, methodological limitations, or missing information).
   - `possible_inconsistencies`: investigate apparent denominator/sample-size differences and classify each as `confirmed_error`, `apparent_discrepancy`, `different_populations`, or `insufficient_info` with `evidence_source`, `locations`, `explanation`, `severity`, `confidence`. Do NOT label distinct analytical populations as errors without proof.
   - `missing_information`: absent files, code, thresholds, parameters, or economic-analysis components (do not treat missing code as a scientific error).
   - `experimental_design_limitations`: e.g. case-control vs asymptomatic screening cohort, selection bias, external validity, association vs causation.
11. `questions_for_authors`: specific questions grounded in actual evidence, stating what needs clarification, which evidence triggered it, and why it matters.
12. `recommendation` ("Accept", "Minor revision", "Major revision", "Reject"), `confidence` ("High", "Medium", "Low" based on evidence strength), `recommendation_rationale`, `strengths`, `weaknesses`, and `audit_limitations`.
13. {"A previous citation attempt failed deterministic grounding; repair citations using exact source substrings only. Reassess any claim for which recovered evidence is provided." if repair_invalid_citations else "Do not cite text outside the indexed chunks."}
14. `reported_statistics`: ONLY when the paper explicitly gives two group frequencies with a test statistic (Z, chi-square or Fisher), transcribe `frequencies`, `denominators` (or `standard_errors` when the paper reports mean ± SE and no denominator), `statistic`, `published_value`, `published_p`, `estimator_declared` and a literal `evidence_quote`. NEVER compute the statistic yourself and never invent a denominator; leave the list empty otherwise. The engine will recompute it and may ask the authors about an undeclared estimator.
15. `main_claims` and `evidence_check`: when the paper supplies a main results table (CSV, Excel or a PDF table) and the text discusses its values, add one claim that summarizes the table's principal result and cite the exact table chunk with a literal row or cell quote. Do not enumerate every table or every cell, and never introduce a value that is not in the supplied file or PDF.
   Coverage: capture each distinct primary endpoint or key result that materially supports the abstract/conclusion, including separate cohorts and outcomes when they answer different questions. Do not merge unrelated outcomes into one vague claim. Include essential effect sizes, denominators, uncertainty intervals, and p-values only when stated in the evidence. Keep secondary/exploratory results concise, and do not create a claim for every table row or cite a broad chunk that does not literally support the result.
16. `main_claims` and `evidence_check`: when the paper reports the composition of its study sample (subgroups, onset types, family counts or strata), add one claim that states the reported counts and labels exactly, with a literal citation. Do not infer a split, merge populations or round counts. This is separate from the main table claim when the table reports different variables.
17. `findings`: when the Methods define the control group (source, relatedness or matching variables) and the paper describes it differently elsewhere (for example "age-matched" in the abstract versus a named registry or grandparents in the Methods), record a low-severity finding with both literal descriptions. Do not call it a confirmed error; if the descriptions are compatible, do not create a finding. Add a concise author question asking to reconcile the definitions.

Indexed Evidence Chunks:
{context_text}
"""


def review_paper_openai_with_usage(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
    model_name: str = "gpt-4.1-mini",
    critic_model_name: str | None = None,
    repair_invalid_citations: bool = False,
    fast_mode: bool = False,
) -> tuple[ReviewDossier, dict[str, object]]:
    """Generate a structured ReviewDossier via OpenAI Chat Completions."""
    selected, ctx_meta = _select_context_chunks(chunks)
    context_text = _format_chunks_for_prompt(selected)
    est_tokens = max(1000, len(context_text) // 4)
    telemetry: dict[str, object] = {
        "retries": 0,
        "retry_wait_seconds": 0.0,
        "rate_limit_429_count": 0,
        "last_error_cause": None,
        "omitted_chunks": ctx_meta["omitted_chunks"],
        "selected_chunks": ctx_meta["selected_chunks"],
        "selected_chunk_ids": ctx_meta["selected_chunk_ids"],
        "context_chars": len(context_text),
    }

    prompt = _build_review_prompt(paper_id, context_text, assets, repair_invalid_citations=repair_invalid_citations)
    try:
        dossier_obj, in_tok, out_tok = _openai_chat_json(
            prompt, ReviewDossier, model_name, telemetry, est_tokens, fast_mode=fast_mode
        )
    except Exception as exc:
        existing = getattr(exc, "paper_telemetry", {}) or {}
        setattr(exc, "paper_telemetry", {**telemetry, **existing})
        raise

    dossier = ReviewDossier.model_validate(dossier_obj)

    if not repair_invalid_citations and not fast_mode:
        critic_model = critic_model_name or os.environ.get("OPENAI_CRITIC_MODEL") or model_name
        critic_prompt = f"""You are an adversarial methodological critic.
Inspect this draft review of `{paper_id}` and the deterministic checks.
Identify ONLY concrete methodological biases (selection, confounding, multiplicity, overfitting, generalizability) or overstated conclusions supported by the draft/checks.
Draft summary: {dossier.summary}
Deterministic checks: {assets.get('generic_checks', [])}
"""
        try:
            critic_obj, c_in, c_out = _openai_chat_json(
                critic_prompt, CriticPassOutput, critic_model, telemetry, 1500
            )
            in_tok += c_in
            out_tok += c_out
            critic_out = CriticPassOutput.model_validate(critic_obj)
            for issue in critic_out.overstated_or_biased_issues[:3]:
                if issue not in dossier.reporting_gaps.documented_problems:
                    dossier.reporting_gaps.documented_problems.append(f"[Critic] {issue}")
            for q in critic_out.extra_questions_for_authors[:2]:
                if q not in dossier.questions_for_authors:
                    dossier.questions_for_authors.append(q)
        except Exception:
            pass

    # Approximate OpenAI mini pricing ($0.40/1M in, $1.60/1M out for gpt-4.1-mini; $0.15/$0.60 for 4o-mini)
    cost_usd = estimate_cost_usd(model_name, in_tok, out_tok)

    return dossier, {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_usd": cost_usd,
        "model_used": model_name,
        "fallback_used": False,
        "retries": int(telemetry["retries"]),
        "api_attempts": int(telemetry.get("api_attempts", 0)),
        "budget_exceeded": bool(telemetry.get("budget_exceeded", False)),
        "retry_wait_seconds": float(telemetry["retry_wait_seconds"]),
        "rate_limit_429_count": int(telemetry["rate_limit_429_count"]),
        "llm_cache_hits": int(telemetry.get("llm_cache_hit", 0)),
        "omitted_chunks": int(telemetry["omitted_chunks"]),
        "omitted_files_sample": ctx_meta["omitted_files_sample"],
        "selected_chunks": int(telemetry.get("selected_chunks", 0) or 0),
        "selected_chunk_ids": list(telemetry.get("selected_chunk_ids", []) or []),
    }


def review_paper_llm_with_usage(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
    model_name: str = "gemini-3.5-flash-lite",
    critic_model_name: str | None = None,
    repair_invalid_citations: bool = False,
    fast_mode: bool = False,
) -> tuple[ReviewDossier, dict[str, object]]:
    """Route review generation to OpenAI or Google Gemini based on env/model."""
    if resolve_provider(model_name) == "openai":
        return review_paper_openai_with_usage(
            paper_id,
            chunks,
            assets,
            model_name=model_name,
            critic_model_name=critic_model_name,
            repair_invalid_citations=repair_invalid_citations,
            fast_mode=fast_mode,
        )
    return review_paper_gemini_with_usage(
        paper_id,
        chunks,
        assets,
        model_name=model_name,
        critic_model_name=critic_model_name,
        repair_invalid_citations=repair_invalid_citations,
        fast_mode=fast_mode,
    )


def review_paper_gemini_with_usage(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
    model_name: str = "gemini-3.5-flash-lite",
    critic_model_name: str | None = None,
    repair_invalid_citations: bool = False,
    fast_mode: bool = False,
) -> tuple[ReviewDossier, dict[str, int | float]]:
    """Generate a structured ReviewDossier + adversarial critic pass and return token usage."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    selected, ctx_meta = _select_context_chunks(chunks)
    context_text = _format_chunks_for_prompt(selected)
    est_tokens = max(1000, len(context_text) // 4)
    telemetry: dict[str, object] = {
        "retries": 0,
        "retry_wait_seconds": 0.0,
        "rate_limit_429_count": 0,
        "last_error_cause": None,
        "omitted_chunks": ctx_meta["omitted_chunks"],
        "selected_chunks": ctx_meta["selected_chunks"],
        "selected_chunk_ids": ctx_meta["selected_chunk_ids"],
        "context_chars": len(context_text),
    }

    prompt = _build_review_prompt(paper_id, context_text, assets, repair_invalid_citations=repair_invalid_citations)
    fallback_model = os.environ.get("PAPERAUDIT_FALLBACK_MODEL", "gemini-3.6-flash")
    try:
        response, model_used, fallback_used = _call_with_model_fallback(
            client,
            primary_model=model_name,
            fallback_model=fallback_model,
            telemetry=telemetry,
            est_tokens=est_tokens,
            fast_mode=fast_mode,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=ReviewDossier,
                temperature=0.0,
                top_p=1.0,
            ),
        )
    except Exception as exc:
        setattr(exc, "paper_telemetry", telemetry)
        raise
    in_tok, out_tok = _extract_usage(response)
    try:
        dossier = ReviewDossier.model_validate_json(response.text)
    except ValidationError as ve:
        setattr(ve, "paper_telemetry", {**telemetry, "input_tokens": in_tok, "output_tokens": out_tok})
        raise

    # Adversarial critic second pass (skip during citation-repair retry to save cost)
    if not repair_invalid_citations and not fast_mode:
        critic_model = critic_model_name or os.environ.get("GEMINI_CRITIC_MODEL") or model_name
        critic_prompt = f"""You are an adversarial methodological critic.
Inspect this draft review of `{paper_id}` and the deterministic checks.
Identify ONLY concrete methodological biases (selection, confounding, multiplicity, overfitting, generalizability) or overstated conclusions supported by the draft/checks.
Draft summary: {dossier.summary}
Deterministic checks: {assets.get('generic_checks', [])}
"""
        try:
            critic_resp = _generate_with_backoff(
                client,
                telemetry=telemetry,
                est_tokens=1500,
                fast_mode=fast_mode,
                model=critic_model,
                contents=critic_prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=CriticPassOutput,
                    temperature=0.0,
                    top_p=1.0,
                ),
            )
            c_in, c_out = _extract_usage(critic_resp)
            in_tok += c_in
            out_tok += c_out
            critic_out = CriticPassOutput.model_validate_json(critic_resp.text)
            for issue in critic_out.overstated_or_biased_issues[:3]:
                if issue not in dossier.reporting_gaps.documented_problems:
                    dossier.reporting_gaps.documented_problems.append(f"[Critic] {issue}")
            for q in critic_out.extra_questions_for_authors[:2]:
                if q not in dossier.questions_for_authors:
                    dossier.questions_for_authors.append(q)
        except Exception:
            pass

    # Approximate Gemini Flash-Lite pricing ($0.075 / 1M input, $0.30 / 1M output)
    cost_usd = estimate_cost_usd(model_used, in_tok, out_tok)
    charge_run_budget(
        cost_usd,
        telemetry=telemetry,
        input_tokens=in_tok,
        output_tokens=out_tok,
        keep_current_response=fast_mode,
    )
    return dossier, {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_usd": cost_usd,
        "model_used": model_used,
        "fallback_used": fallback_used,
        "retries": int(telemetry["retries"]),
        "api_attempts": int(telemetry.get("api_attempts", 0)),
        "budget_exceeded": bool(telemetry.get("budget_exceeded", False)),
        "retry_wait_seconds": float(telemetry["retry_wait_seconds"]),
        "rate_limit_429_count": int(telemetry["rate_limit_429_count"]),
        "omitted_chunks": int(telemetry["omitted_chunks"]),
        "omitted_files_sample": ctx_meta["omitted_files_sample"],
        "selected_chunks": int(telemetry.get("selected_chunks", 0) or 0),
        "selected_chunk_ids": list(telemetry.get("selected_chunk_ids", []) or []),
    }


def review_paper_gemini(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
    model_name: str = "gemini-3.5-flash-lite",
    repair_invalid_citations: bool = False,
) -> ReviewDossier:
    """Generate a structured ReviewDossier using the Google GenAI SDK."""
    dossier, _ = review_paper_gemini_with_usage(
        paper_id,
        chunks,
        assets,
        model_name=model_name,
        repair_invalid_citations=repair_invalid_citations,
    )
    return dossier


def recover_claims_openai_with_usage(
    paper_id: str,
    dossier: ReviewDossier,
    chunks: list[EvidenceChunk],
    model_name: str = "gpt-4.1-mini",
) -> tuple[ReviewDossier, dict[str, object]]:
    """Targeted second evidence search via OpenAI, with strict citation re-verification."""
    claims = unresolved_claims(dossier)
    chunks_by_id = {c.chunk_id: c for c in chunks}
    candidates = build_candidates(claims, chunks)
    empty_usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
        "model_used": model_name,
        "recovery_calls": 0,
    }
    if not claims:
        return dossier, empty_usage
    if not any(candidates.values()):
        return apply_recovery_output(dossier, None, chunks_by_id, candidates), {
            **empty_usage,
            "recovery_calls": 1,
        }

    prompt = build_recovery_prompt(paper_id, claims, candidates)
    telemetry: dict[str, object] = {
        "retries": 0,
        "retry_wait_seconds": 0.0,
        "rate_limit_429_count": 0,
        "last_error_cause": None,
        "omitted_chunks": 0,
    }
    est_tokens = max(1000, len(prompt) // 4)
    try:
        output_obj, in_tok, out_tok = _openai_chat_json(
            prompt, ClaimRecoveryOutput, model_name, telemetry, est_tokens
        )
    except Exception as exc:
        setattr(exc, "paper_telemetry", {**telemetry, "input_tokens": 0, "output_tokens": 0})
        raise
    output = ClaimRecoveryOutput.model_validate(output_obj)
    dossier = apply_recovery_output(dossier, output, chunks_by_id, candidates)
    return dossier, {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_usd": estimate_cost_usd(model_name, in_tok, out_tok),
        "model_used": model_name,
        "recovery_calls": 1,
    }


def recover_claims_gemini_with_usage(
    paper_id: str,
    dossier: ReviewDossier,
    chunks: list[EvidenceChunk],
    model_name: str = "gemini-3.5-flash-lite",
) -> tuple[ReviewDossier, dict[str, object]]:
    """Targeted second evidence search via Gemini, with strict citation re-verification."""
    claims = unresolved_claims(dossier)
    chunks_by_id = {c.chunk_id: c for c in chunks}
    candidates = build_candidates(claims, chunks)
    empty_usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
        "model_used": model_name,
        "recovery_calls": 0,
    }
    if not claims:
        return dossier, empty_usage
    if not any(candidates.values()):
        return apply_recovery_output(dossier, None, chunks_by_id, candidates), {
            **empty_usage,
            "recovery_calls": 1,
        }

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = build_recovery_prompt(paper_id, claims, candidates)
    telemetry: dict[str, object] = {
        "retries": 0,
        "retry_wait_seconds": 0.0,
        "rate_limit_429_count": 0,
        "last_error_cause": None,
        "omitted_chunks": 0,
    }
    try:
        response = _generate_with_backoff(
            client,
            telemetry=telemetry,
            est_tokens=max(1000, len(prompt) // 4),
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=ClaimRecoveryOutput,
                temperature=0.0,
                top_p=1.0,
            ),
        )
    except Exception as exc:
        setattr(exc, "paper_telemetry", telemetry)
        raise
    in_tok, out_tok = _extract_usage(response)
    output = ClaimRecoveryOutput.model_validate_json(response.text)
    dossier = apply_recovery_output(dossier, output, chunks_by_id, candidates)
    return dossier, {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_usd": estimate_cost_usd(model_name, in_tok, out_tok),
        "model_used": model_name,
        "recovery_calls": 1,
    }


def recover_claims_with_usage(
    paper_id: str,
    dossier: ReviewDossier,
    chunks: list[EvidenceChunk],
    model_name: str = "gpt-4.1-mini",
) -> tuple[ReviewDossier, dict[str, object]]:
    """Route the targeted evidence-recovery pass to the active provider."""
    if resolve_provider(model_name) == "openai":
        return recover_claims_openai_with_usage(paper_id, dossier, chunks, model_name=model_name)
    return recover_claims_gemini_with_usage(paper_id, dossier, chunks, model_name=model_name)


def build_collection_summary(
    collection_name: str,
    dossiers: list[ReviewDossier],
) -> CollectionSummary:
    """Cross-paper synthesis: contradictions, shared datasets/cohorts, shared methods, and evidence gaps."""
    stop = {"with", "from", "that", "this", "were", "have", "been", "into", "among", "than", "study", "patients", "using", "after", "before", "across"}
    method_terms = (
        "logistic regression", "random forest", "cox proportional", "kaplan-meier",
        "chi-square", "fisher", "cross-validation", "single-nucleus rna", "rnaseq",
        "transformer", "neural network", "bootstrap", "meta-analysis", "gwas",
    )
    claims = []
    entity_mentions: dict[str, list[tuple[str, str]]] = {}
    method_mentions: dict[str, list[str]] = {}
    further = []

    for dossier in dossiers:
        doc_corpus_parts = [dossier.summary, *dossier.main_claims]
        for check in dossier.evidence_check:
            terms = set(re.findall(r"[a-z]{4,}", check.claim_text.lower())) - stop
            values = set(re.findall(r"(?<!\w)\d+(?:\.\d+)?", check.claim_text))
            claims.append((dossier, check, terms, values))
            sources = check.citations or []
            corpus = " ".join([check.claim_text, check.rationale, *(c.evidence_quote for c in sources)])
            doc_corpus_parts.append(corpus)
            ids = set(re.findall(r"\b(?:GSE\d+|PRJNA\d+|phs\d+|NCT\d+|10\.\d{4,9}/[^\s,)]+|TCGA|MIMIC(?:-III|-IV)?|UK Biobank|ImageNet|CIFAR-\d+)\b", corpus, re.I))
            for m in re.finditer(r"\b([A-Z][A-Za-z0-9'-]+(?:\s+[A-Z][A-Za-z0-9'-]+){0,2}\s+(?:Study|Cohort|Dataset|Database|Biobank|Consortium))\b", corpus):
                ids.add(m.group(1))
            for entity in ids:
                source = sources[0].source_file if sources else "report text"
                entity_mentions.setdefault(entity, []).append((dossier.paper_id, source))

        full_doc_text = " ".join(doc_corpus_parts).lower()
        for mt in method_terms:
            if mt in full_doc_text:
                method_mentions.setdefault(mt, []).append(dossier.paper_id)

        no_code_papers = 0
        for gap in dossier.reporting_gaps.missing_information[:6]:
            low = gap.lower()
            if gap.startswith("Initial prompt context selected"):
                continue  # run metadata, not missing paper information
            if "no analysis code" in low:
                no_code_papers += 1
                continue
            citation_location = next(
                (
                    citation.location
                    for check in dossier.evidence_check
                    for citation in (check.citations or [])
                    if citation.location
                ),
                f"outputs/{dossier.paper_id}/report.md",
            )
            further.append(f"{dossier.paper_id} [{citation_location}]: {gap}")
        if no_code_papers:
            further.insert(
                0,
                f"No analysis code was supplied for {no_code_papers} of {len(dossiers)} papers; "
                "full computational reproduction cannot be assessed.",
            )

    conflicts = []
    for i, (paper_a, claim_a, terms_a, values_a) in enumerate(claims):
        for paper_b, claim_b, terms_b, values_b in claims[i + 1:]:
            if paper_a.paper_id == paper_b.paper_id or not values_a or not values_b:
                continue
            similarity = len(terms_a & terms_b) / max(1, len(terms_a | terms_b))
            if similarity >= 0.55 and values_a != values_b:
                src_a = ", ".join(c.chunk_id for c in claim_a.citations) or "no verified citation"
                src_b = ", ".join(c.chunk_id for c in claim_b.citations) or "no verified citation"
                conflicts.append(
                    f"Possible numeric disagreement ({similarity:.0%} text overlap): {paper_a.paper_id} claim {claim_a.claim_number} ({claim_a.claim_text}; {src_a}) versus {paper_b.paper_id} claim {claim_b.claim_number} ({claim_b.claim_text}; {src_b})."
                )

    shared = []
    for entity, mentions in sorted(entity_mentions.items()):
        papers = sorted(set(p for p, _ in mentions))
        if len(papers) > 1:
            evidence = "; ".join(f"{pid}: {source}" for pid, source in mentions)
            shared.append(f"Shared dataset/cohort `{entity}` across {len(papers)} papers ({evidence}).")

    for mt, pids in sorted(method_mentions.items()):
        uniq = sorted(set(pids))
        if len(uniq) > 1:
            shared.append(f"Shared methodology `{mt}` used in: {', '.join(uniq)}.")

    verification_overview: dict[str, int] = {}
    finding_overview: dict[str, int] = {}
    comparability_notes: list[str] = []
    economic_analysis_notes: list[str] = []
    seen_comparability: set[tuple[str, str, str, str]] = set()
    seen_sample_notes: set[tuple[str, str, str]] = set()
    for dossier in dossiers:
        register = dossier.verification_register
        if register:
            summary = register.summary
            for key, value in (
                ("total", summary.total),
                ("executed", summary.executed),
                ("satisfactory", summary.satisfactory),
                ("discrepancies", summary.discrepancies),
                ("inconclusive", summary.inconclusive),
                ("not_performed", summary.not_performed),
                ("execution_errors", summary.execution_errors),
                ("informational", summary.informational),
            ):
                verification_overview[key] = verification_overview.get(key, 0) + int(value)
        for finding in dossier.findings:
            finding_overview[finding.finding_type] = finding_overview.get(finding.finding_type, 0) + 1
        for comparison in dossier.metric_comparisons:
            if comparison.comparability == "equivalent" and comparison.status == "consistent":
                continue
            reason = " ".join((comparison.explanation or "").lower().split())
            reason_key = (dossier.paper_id, comparison.status, comparison.comparability, reason)
            if reason_key in seen_comparability:
                continue
            seen_comparability.add(reason_key)
            note = (
                f"{dossier.paper_id} {comparison.comparison_id or 'metric'}: "
                f"{comparison.status} ({comparison.comparability})"
            )
            if comparison.explanation:
                note += f" — {comparison.explanation}"
            comparability_notes.append(note)
        for investigation in dossier.sample_size_investigations:
            reason = " ".join((investigation.explanation or "").lower().split())
            reason_key = (dossier.paper_id, investigation.assessment, reason)
            if reason_key in seen_sample_notes:
                continue
            seen_sample_notes.add(reason_key)
            note = f"{dossier.paper_id} sample size: {investigation.assessment}"
            if investigation.explanation:
                note += f" — {investigation.explanation}"
            comparability_notes.append(note)
        for item in dossier.economic_analysis:
            note = f"{dossier.paper_id} {item.analysis_id or 'economic'}: {item.claimed_type} → {item.assessment}"
            if item.explanation:
                note += f" — {item.explanation}"
            economic_analysis_notes.append(note)

    return CollectionSummary(
        collection_name=collection_name,
        papers_reviewed=[d.paper_id for d in dossiers],
        conflicting_findings=conflicts,
        shared_data_studies=shared,
        further_evidence_needed=further,
        overall_notes=(
            f"Reviewed {len(dossiers)} papers; cross-paper synthesis tracks numeric contradictions, "
            f"shared cohorts/datasets, shared methodologies, and missing evidence. "
            f"Verification ledger: {verification_overview.get('total', 0)} checks, "
            f"{verification_overview.get('discrepancies', 0)} discrepancies, "
            f"{verification_overview.get('inconclusive', 0)} inconclusive."
        ),
        comparability_notes=comparability_notes,
        verification_overview=verification_overview,
        finding_overview=finding_overview,
        economic_analysis_notes=economic_analysis_notes,
    )


def render_dossier_markdown(dossier: ReviewDossier) -> str:
    """Render a ReviewDossier into clean, judge-readable Markdown."""
    lines = [
        f"# Review Dossier: {dossier.paper_id}",
        "",
    ]
    if dossier.audit_status == "contingency":
        lines.extend(
            [
                "> **Paper no evaluable:** la auditoría falló antes de revisar la evidencia. "
                "Este informe registra el fallo técnico; no es una revisión del paper.",
                "",
            ]
        )
    lines.extend(
        [
            "## Resumen",
            dossier.summary,
            "",
            "## Afirmaciones principales",
        ]
    )
    for i, claim in enumerate(dossier.main_claims, start=1):
        lines.append(f"{i}. {claim}")

    lines.extend(["", "## Verificación de evidencias"])
    for check in dossier.evidence_check:
        cid = f"[{check.claim_id}] " if check.claim_id else ""
        lines.append(f"### {cid}Claim {check.claim_number}: {check.verdict}")
        lines.append(f"- **Claim:** {check.claim_text}")
        lines.append(f"- **Rationale:** {check.rationale}")
        if check.subclaims:
            lines.append("- **Sub-claims:**")
            for sub in check.subclaims:
                lines.append(f"  - **{sub.subclaim_id}** ({sub.verdict}): {sub.text} — {sub.rationale}")
                for cit in sub.citations:
                    status = "VERIFIED" if cit.verified else "UNVERIFIED"
                    lines.append(f"    - [{status}] `{cit.chunk_id}` ({cit.location}): \"{cit.evidence_quote}\"")
        for cit in check.citations:
            status = "VERIFIED" if cit.verified else "UNVERIFIED"
            extra = f" | {cit.sheet_or_cells}" if cit.sheet_or_cells else ""
            why = f" — *{cit.why_relevant}*" if cit.why_relevant else ""
            lines.append(
                f"  - [{status}] `{cit.chunk_id}` ({cit.location}; {cit.figure_table or 'figure/table not identified'}{extra}): \"{cit.evidence_quote}\"{why}"
            )

    lines.extend(["", "## Verificación de datos y código"])
    lines.append(f"- **Verified:** {dossier.data_and_code_check.verified}")
    lines.append(f"- **Failed:** {dossier.data_and_code_check.failed}")
    lines.append(f"- **Could not run:** {dossier.data_and_code_check.could_not_run}")
    if dossier.data_and_code_check.quantitative_checks:
        lines.extend([
            "",
            "| Metric / Claim | Data Used | Recomputed | Published | Difference | Status |",
            "| :--- | :--- | :--- | :--- | :--- | :---: |",
        ])
        for qc in dossier.data_and_code_check.quantitative_checks:
            lines.append(
                f"| {qc.claim_or_metric} | {qc.data_used} | {qc.recomputed_result} | {qc.published_result} | {qc.difference} | {qc.status} |"
            )
    if dossier.data_and_code_check.reproducible_with_available_data:
        lines.append(f"- **Reproducible with available data:** {dossier.data_and_code_check.reproducible_with_available_data}")
    if dossier.data_and_code_check.missing_for_full_reproduction:
        lines.append(f"- **Missing for full reproduction:** {dossier.data_and_code_check.missing_for_full_reproduction}")

    lines.extend(["", "## Problemas de documentación", "", "### Problema encontrado"])
    lines.append(f"- {dossier.reporting_gaps.documented_problems or ['No documented problem confirmed.']}")
    if dossier.reporting_gaps.possible_inconsistencies:
        lines.extend(["", "### Posibles inconsistencias y poblaciones analíticas"])
        for inc in dossier.reporting_gaps.possible_inconsistencies:
            lines.append(
                f"- **[{inc.category} | {inc.severity} | {inc.confidence}]** {inc.description} — {inc.explanation} *(Source: {inc.evidence_source}; {', '.join(inc.locations)})*"
            )
    lines.extend(["", "### Información que falta"])
    lines.append(f"- {dossier.reporting_gaps.missing_information or ['No missing information recorded.']}")
    if dossier.reporting_gaps.experimental_design_limitations:
        lines.extend(["", "### Limitaciones del diseño experimental"])
        for lim in dossier.reporting_gaps.experimental_design_limitations:
            lines.append(f"- {lim}")

    lines.extend(["", "## Preguntas para los autores"])
    for q in dossier.questions_for_authors:
        lines.append(f"- {q}")

    lines.extend(["", "## Recomendación"])
    if dossier.audit_status == "contingency":
        lines.extend(
            [
                "**No evaluable** — fallo técnico durante la auditoría; no se emite recomendación editorial.",
                "",
                dossier.recommendation_rationale,
                "",
            ]
        )
    else:
        lines.extend(
            [
                f"**{dossier.recommendation}** (Confidence: {dossier.confidence})",
                "",
                dossier.recommendation_rationale,
                "",
            ]
        )
    if dossier.strengths:
        lines.append(f"- **Strengths:** {dossier.strengths}")
    if dossier.weaknesses:
        lines.append(f"- **Weaknesses:** {dossier.weaknesses}")
    if dossier.audit_limitations:
        lines.append(f"- **Audit limitations:** {dossier.audit_limitations}")

    register = dossier.verification_register
    has_precision = bool(
        (register and register.records)
        or dossier.metric_comparisons
        or dossier.sample_size_investigations
        or dossier.economic_analysis
        or dossier.findings
        or dossier.evidence_recovery
    )
    if has_precision:
        lines.extend(["", "## Anexo: auditoría de precisión"])
        if register and register.summary.total:
            summary = register.summary
            lines.append(
                f"- **Verificaciones:** {summary.executed}/{summary.total} ejecutadas; "
                f"{summary.satisfactory} satisfactorias; {summary.discrepancies} discrepancias; "
                f"{summary.inconclusive} no concluyentes; {summary.not_performed} no realizadas; "
                f"{summary.execution_errors} errores de ejecución."
            )
            category_parts = []
            for category, counts in sorted((summary.by_category or {}).items()):
                if counts:
                    category_parts.append(
                        f"{category}: " + ", ".join(f"{status}={count}" for status, count in sorted(counts.items()))
                    )
            if category_parts:
                lines.append("- **Por categoría:** " + "; ".join(category_parts))
            lines.extend(["", "### Registro de verificaciones"])
            for record in register.records:
                suffix = f" — *{record.method}*" if record.method else ""
                source = f" (source: {record.source})" if record.source else ""
                lines.append(
                    f"- `{record.check_id}` **[{record.category} | {record.status}]** "
                    f"{record.description}{suffix}{source}"
                )
        if dossier.findings:
            lines.extend(["", "### Hallazgos clasificados"])
            for finding in dossier.findings:
                detail = f" — {finding.explanation}" if finding.explanation else ""
                lines.append(
                    f"- **[{finding.finding_type} | {finding.severity} | {finding.confidence}]** "
                    f"{finding.statement}{detail}"
                )
        if dossier.metric_comparisons:
            lines.extend(["", "### Comparaciones de métricas"])
            for comparison in dossier.metric_comparisons:
                detail = f" — {comparison.explanation}" if comparison.explanation else ""
                lines.append(
                    f"- **{comparison.comparison_id or 'metric'}** "
                    f"[{comparison.comparability} | {comparison.status}] "
                    f"published `{comparison.published.value or '—'}` vs "
                    f"recomputed `{comparison.recomputed.value or '—'}`{detail}"
                )
        if dossier.sample_size_investigations:
            lines.extend(["", "### Tamaños de muestra"])
            for investigation in dossier.sample_size_investigations:
                detail = f" — {investigation.explanation}" if investigation.explanation else ""
                lines.append(
                    f"- **{investigation.investigation_id or 'sample'}** "
                    f"[{investigation.assessment}] population: {investigation.population or '—'}; "
                    f"n: {investigation.sample_size or '—'}; "
                    f"use: {investigation.analysis_use or '—'}{detail}"
                )
        if dossier.economic_analysis:
            lines.extend(["", "### Análisis económico"])
            for item in dossier.economic_analysis:
                detail = f" — {item.explanation}" if item.explanation else ""
                lines.append(
                    f"- **{item.analysis_id or 'economic'}** "
                    f"[{item.claimed_type} | {item.assessment}]{detail}"
                )
        if dossier.evidence_recovery:
            lines.extend(["", "### Recuperación de evidencia"])
            for recovery in dossier.evidence_recovery:
                detail = f" — {recovery.explanation}" if recovery.explanation else ""
                lines.append(
                    f"- **{recovery.claim_id or 'claim'}** [{recovery.outcome}] "
                    f"{recovery.verdict_before} → {recovery.verdict_after}{detail}"
                )
    return "\n".join(lines)

