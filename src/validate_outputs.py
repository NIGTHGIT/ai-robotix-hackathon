"""Fail-closed validation of generated audit outputs.

Checks the invariants that unit tests cannot see in a real dossier:

1. every claim verdict equals the verdict derived from its sub-claims;
2. every kept citation matches its source chunk literally and is not cut
   mid-word;
3. rationale figures appear in at least one validated quote;
4. Major/Reject recommendations have a confirmed high-severity driver;
5. "Same as recomputed" never appears in the Published column;
6. no dossier reports "selected 0 chunks";
7. the collection summary exists;
8. dossier indicators match run_metrics for claims and references.

Usage:
    python src/validate_outputs.py --out outputs
    python src/validate_outputs.py --out /tmp/run --skip-collection-summary
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from decision import aggregate_claim_verdict  # noqa: E402
from models import EvidenceChunk, ReviewDossier  # noqa: E402
from verifier import (  # noqa: E402
    _expand_truncated_quote,
    _missing_numbers,
    _page_quote_match,
    _source_not_evidence,
    _substantive_rationale,
    verify_quote_in_chunk,
)

_SPANISH_FUNCTION_WORDS = {"el", "la", "los", "las", "de", "del", "que", "en", "y", "con", "por", "para", "una", "un", "se", "es", "son", "fue", "no", "al", "como", "más", "sin", "sobre", "pueden", "cuál", "cómo"}
_ENGLISH_FUNCTION_WORDS = {"the", "what", "why", "how", "which", "was", "were", "is", "are", "did", "does", "of", "in", "and", "could", "please", "paper", "states"}


def _mixed_language(text: str) -> bool:
    """True when one question mixes Spanish and English function words."""
    words = set(re.findall(r"[a-záéíóúñ]+", (text or "").lower()))
    return bool(words & _SPANISH_FUNCTION_WORDS) and bool(words & _ENGLISH_FUNCTION_WORDS)


def _load_chunks(paper_dir: Path) -> dict[str, EvidenceChunk]:
    chunks_path = paper_dir / "chunks.jsonl"
    if not chunks_path.is_file():
        return {}
    chunks: dict[str, EvidenceChunk] = {}
    for line in chunks_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            chunk = EvidenceChunk.model_validate_json(line)
            chunks[chunk.chunk_id] = chunk
    return chunks


def validate_dossier(dossier: ReviewDossier, paper_dir: Path) -> list[str]:
    """Return a list of invariant violations for one dossier (empty when valid)."""
    problems: list[str] = []
    chunks = _load_chunks(paper_dir)

    generation = getattr(dossier, "generation_metadata", {}) or {}
    if generation:
        required = {"git_commit", "generated_at_utc", "command", "model", "engine_version", "input_hash"}
        missing = sorted(required - set(generation))
        if missing:
            problems.append(f"generation metadata missing keys: {missing}")

    if dossier.audit_plan:
        plan_steps = dossier.audit_plan.get("steps") or []
        if plan_steps and not dossier.tool_executions and not dossier.tools_not_applicable:
            problems.append("audit_plan has steps but no tool execution or not-applicable reason was recorded")
        for tool in dossier.tool_executions:
            if tool.get("status") == "ok" and not tool.get("execution_id"):
                problems.append(f"tool {tool.get('tool_id')}: ok result without execution_id")

    for check in dossier.evidence_check or []:
        expected, _, _ = aggregate_claim_verdict(check)
        if check.verdict != expected:
            problems.append(
                f"claim {check.claim_number}: verdict '{check.verdict}' != derived '{expected}' "
                f"(sub-claims: {[sub.verdict for sub in check.subclaims]})"
            )

        citations = [
            *(check.citations or []),
            *[citation for sub in (check.subclaims or []) for citation in (sub.citations or [])],
        ]
        for citation in citations:
            chunk = chunks.get(citation.chunk_id)
            if chunk is None:
                problems.append(f"claim {check.claim_number}: citation chunk '{citation.chunk_id}' not in chunks.jsonl")
                continue
            exact_in_chunk = verify_quote_in_chunk(citation.evidence_quote, chunk)
            exact_on_pdf_page = bool(
                chunk.source_type == "pdf"
                and chunk.page is not None
                and _page_quote_match(
                    citation.evidence_quote,
                    chunks,
                    source_file=chunk.source_file,
                    page=chunk.page,
                ) is not None
            )
            if not exact_in_chunk and not exact_on_pdf_page:
                problems.append(
                    f"claim {check.claim_number}: quote is not literal in {citation.chunk_id}: {citation.evidence_quote[:80]!r}"
                )
                continue
            expanded = (
                _expand_truncated_quote(citation.evidence_quote, chunk)
                if exact_in_chunk
                else citation.evidence_quote
            )
            if expanded is None or expanded != citation.evidence_quote:
                problems.append(
                    f"claim {check.claim_number}: quote is truncated mid-word: {citation.evidence_quote[:80]!r}"
                )
            title_reason = _source_not_evidence(chunk, check.claim_text, citation.evidence_quote)
            if title_reason and "título" in title_reason:
                problems.append(
                    f"claim {check.claim_number}: accepted citation is only a title/heading: {citation.evidence_quote[:60]!r}"
                )
        quotes = [c.evidence_quote for c in citations if c.verified]
        for token in _missing_numbers(check.rationale or "", quotes):
            problems.append(f"claim {check.claim_number}: rationale number '{token}' has no validated quote")

        rationale_low = (check.rationale or "").lower()
        if check.verdict == "Verified" and any(
            marker in rationale_low
            for marker in ("downgraded", "degradada", "quedan subafirmaciones", "no verified citation")
        ):
            problems.append(f"claim {check.claim_number}: Verified rationale contradicts the verdict")
        if not _substantive_rationale(check.rationale or ""):
            problems.append(f"claim {check.claim_number}: rationale has no substantive content")
        for sub in check.subclaims or []:
            sub_quotes = [c.evidence_quote for c in (sub.citations or []) if c.verified]
            for token in _missing_numbers(sub.rationale or "", sub_quotes):
                problems.append(
                    f"claim {check.claim_number} sub {sub.subclaim_id}: rationale number '{token}' has no validated quote"
                )
            sub_low = (sub.rationale or "").lower()
            if sub.verdict == "Verified" and any(
                marker in sub_low for marker in ("downgraded", "degradada", "no verified citation")
            ):
                problems.append(
                    f"claim {check.claim_number} sub {sub.subclaim_id}: Verified rationale contradicts the verdict"
                )
            if sub.verdict == "Verified" and not any(c.claim_supported for c in (sub.citations or [])):
                problems.append(
                    f"claim {check.claim_number} sub {sub.subclaim_id}: Verified without a supported citation"
                )
            if not _substantive_rationale(sub.rationale or ""):
                problems.append(f"claim {check.claim_number} sub {sub.subclaim_id}: rationale has no substantive content")

    for question in dossier.questions_for_authors or []:
        if _mixed_language(question):
            problems.append(f"question mixes languages: {question[:90]!r}")

    for qc in dossier.data_and_code_check.quantitative_checks:
        if "same as recomputed" in (qc.published_result or "").lower():
            problems.append(f"quantitative check '{qc.claim_or_metric}': published_result says 'Same as recomputed'")

    for note in dossier.reporting_gaps.missing_information or []:
        if "selected 0 chunks" in note.lower():
            problems.append("dossier reports 'selected 0 chunks' while context was selected")
        if "initial prompt context" in note.lower():
            problems.append("run metadata 'Initial prompt context' appears in missing information")

    if dossier.recommendation in {"Major revision", "Reject"}:
        rationale_low = (dossier.recommendation_rationale or "").lower()
        if any(phrase in rationale_low for phrase in ("bien respaldad", "well supported", "bien conducido")):
            problems.append(
                f"recommendation '{dossier.recommendation}' but the rationale says the work is well supported"
            )
        confirmed_high = [
            finding for finding in (dossier.findings or [])
            if finding.severity == "high"
            and finding.finding_type in {"confirmed_error", "confirmed_contradiction"}
        ]
        contradicted = [check for check in dossier.evidence_check or [] if check.verdict == "Contradicted"]
        high_internal = [
            item for item in (dossier.internal_contradictions or [])
            if item.severity == "high" and item.resolution_status == "flagged_for_authors"
        ]
        if not (confirmed_high or contradicted or high_internal):
            problems.append(
                f"recommendation '{dossier.recommendation}' without a confirmed high-severity driver"
            )
    return problems


def validate_output_dir(out_dir: Path, *, require_collection_summary: bool = True) -> dict[str, list[str]]:
    """Validate every dossier under ``out_dir``; return {paper_id: problems}."""
    results: dict[str, list[str]] = {}
    if require_collection_summary and not (out_dir / "collection_summary.json").is_file():
        results["__collection__"] = ["collection_summary.json is missing"]
    summary_md_path = out_dir / "collection_summary.md"
    if require_collection_summary and summary_md_path.is_file():
        if "initial prompt context" in summary_md_path.read_text(encoding="utf-8").lower():
            results.setdefault("__collection__", []).append(
                "run metadata 'Initial prompt context' appears in the collection summary"
            )

    metrics_path = out_dir / "run_metrics.json"
    metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.is_file() else {}
    per_paper = metrics.get("per_paper") or {}

    for paper_dir in sorted(out_dir.iterdir()):
        dossier_path = paper_dir / "dossier.json"
        if not paper_dir.is_dir() or paper_dir.name.startswith(".") or not dossier_path.is_file():
            continue
        dossier = ReviewDossier.model_validate_json(dossier_path.read_text(encoding="utf-8"))
        problems = validate_dossier(dossier, paper_dir)
        row = per_paper.get(dossier.paper_id) or {}
        indicators = dossier.indicators
        if indicators and row:
            claim_metrics = row.get("claim_metrics") or {}
            statuses = claim_metrics.get("scientific_status") or {}
            if indicators.total_claims != claim_metrics.get("total"):
                problems.append("indicators.total_claims != run_metrics claim total")
            if statuses and indicators.supported_claims != statuses.get("supported"):
                problems.append("indicators.supported_claims != run_metrics status")
            if indicators.total_references != row.get("total_citations"):
                problems.append("indicators.total_references != run_metrics total citations")
            if indicators.verified_references != row.get("verified_citations"):
                problems.append("indicators.verified_references != run_metrics verified citations")
        results[dossier.paper_id] = problems
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate generated PaperAudit dossiers")
    parser.add_argument("--out", type=Path, default=Path("outputs"))
    parser.add_argument("--skip-collection-summary", action="store_true")
    args = parser.parse_args()

    results = validate_output_dir(args.out, require_collection_summary=not args.skip_collection_summary)
    failures = {paper: problems for paper, problems in results.items() if problems}
    for paper, problems in results.items():
        print(f"{'FAIL' if problems else 'OK  '} {paper}")
        for problem in problems:
            print(f"     - {problem}")
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
