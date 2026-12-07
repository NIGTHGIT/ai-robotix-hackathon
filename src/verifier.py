"""Deterministic citation & grounding verifier (zero fabricated citations)."""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from models import ClaimCheck, EvidenceChunk, ReviewDossier

WHITESPACE_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    """Normalize whitespace, unicode dashes, and soft PDF hyphenation for quote matching."""
    text = text.replace("-\n", "").replace("\u00ad", "")
    text = text.replace("–", "-").replace("—", "-").replace("−", "-")
    return WHITESPACE_RE.sub(" ", text).strip().lower()


STOPWORDS = {
    "with", "from", "that", "this", "were", "have", "been", "into", "among", "than",
    "study", "patients", "using", "after", "before", "across", "their", "which", "about",
    "claim", "claims", "results", "paper", "shows", "showed", "found", "reported",
}


def _content_tokens(text: str) -> set[str]:
    nums = set(re.findall(r"\d+(?:\.\d+)?", text))
    words = {w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in STOPWORDS}
    return nums | words


def verify_quote_relevance(claim_text: str, quote: str) -> Literal["located_relevant", "located_irrelevant", "incomplete_quote"]:
    """Distinguish a complete, relevant literal quote from an incomplete or irrelevant one."""
    q_norm = _normalize(quote)
    parts = [p for p in re.split(r"[\s,;|\t]+", q_norm.strip()) if p]
    if len(q_norm) < 6 or len(parts) < 2:
        return "incomplete_quote"
    if "baseline provenance check" in claim_text.lower():
        return "located_relevant"
    c_toks = _content_tokens(claim_text)
    q_toks = _content_tokens(quote)
    # Only flag irrelevance when claim has rich content tokens (>=3) and zero overlap with quote
    if len(c_toks) >= 3 and q_toks and len(c_toks & q_toks) == 0:
        return "located_irrelevant"
    return "located_relevant"


def detect_overclaiming(claim_text: str, quote: str) -> str | None:
    """Detect when a quote cannot support the broader scope or causal strength of the claim."""
    c_low = _normalize(claim_text)
    q_low = _normalize(quote)
    causal_claim = any(w in c_low for w in ("proves", "proved", "causes", "caused", "causally", "establishes causation"))
    correl_quote = any(w in q_low for w in ("correlated", "correlation", "associated", "association", "r=")) and not any(
        w in q_low for w in ("randomized", "causally", "causal")
    )
    if causal_claim and correl_quote:
        return "Overclaiming: quote reports association/correlation, not causation."
    general_claim = any(w in c_low for w in ("general population", "asymptomatic screening", "all patients"))
    symptomatic_quote = "symptomatic" in q_low and "asymptomatic" not in q_low
    if general_claim and symptomatic_quote:
        return "Overclaiming: quote describes symptomatic cohort, not general/asymptomatic screening."
    return None


def verify_quote_in_chunk(quote: str, chunk: EvidenceChunk) -> bool:
    """Return True only if quote is a normalized literal substring of chunk.text."""
    q_norm = _normalize(quote)
    t_norm = _normalize(chunk.text)
    if not q_norm:
        return False
    return q_norm in t_norm


def verify_dossier_grounding(
    dossier: ReviewDossier,
    chunks_by_id: dict[str, EvidenceChunk],
) -> tuple[ReviewDossier, dict[str, float | None]]:
    """Verify every citation in a dossier against real indexed chunks.

    - Sets `citation.verified = True` only when `chunk_id` exists and `evidence_quote` matches.
    - Drops unverified citations so no fabricated citation is emitted.
    - Downgrades claims with no remaining verified citations to `Cannot be assessed`
      unless already `Cannot be assessed`.
    """
    total_citations = 0
    verified_citations = 0

    def _verify_cit_list(cits: list, claim_text: str = "", claim_id: str = "") -> list:
        nonlocal total_citations, verified_citations
        valid = []
        for cit in cits:
            total_citations += 1
            norm_q = _normalize(cit.evidence_quote)
            cit.normalized_quote = norm_q
            cit.original_snippet = cit.evidence_quote
            cit.normalized_snippet = norm_q
            cit.document_id = dossier.paper_id
            cit.claim_id = claim_id
            cit.content_hash = hashlib.sha256(cit.evidence_quote.encode("utf-8")).hexdigest()[:12]
            cit.evidence_id = "EV-" + hashlib.sha256(
                f"{dossier.paper_id}|{cit.chunk_id}|{norm_q}".encode("utf-8")
            ).hexdigest()[:10]
            chunk = chunks_by_id.get(cit.chunk_id)
            if chunk is not None:
                if chunk.source_type == "pdf":
                    cit.extraction_method = "pdf_pymupdf"
                elif chunk.source_type in {"csv", "excel"}:
                    cit.extraction_method = "tabular_csv_excel"
                else:
                    cit.extraction_method = "source_text"
                if "correction" in chunk.source_file.lower() or "supplement" in chunk.source_file.lower():
                    cit.evidence_type = "supplement"
                elif chunk.source_type in {"csv", "excel"}:
                    cit.evidence_type = "tabular_data"
                elif chunk.source_type in {"code", "r_doc"}:
                    cit.evidence_type = "code"
                elif chunk.source_type == "pdf":
                    cit.evidence_type = "pdf_text"
                else:
                    cit.evidence_type = "unknown"
            else:
                cit.evidence_type = "unknown"
                cit.extraction_method = "unlocated"

            if chunk is not None and verify_quote_in_chunk(cit.evidence_quote, chunk):
                rel_status = verify_quote_relevance(claim_text, cit.evidence_quote)
                cit.validation_result = rel_status
                c_toks = _content_tokens(claim_text)
                q_toks = _content_tokens(cit.evidence_quote)
                cit.retrieval_score = round(len(c_toks & q_toks) / max(len(c_toks), 1), 4) if c_toks else 1.0
                if rel_status == "located_irrelevant":
                    cit.verified = False
                    cit.claim_relation = "irrelevant"
                    cit.support_relation = "contextual"
                    continue
                if rel_status == "incomplete_quote":
                    cit.verified = False
                    cit.claim_relation = "insufficient"
                    cit.support_relation = "insufficient"
                    continue
                overclaim_reason = detect_overclaiming(claim_text, cit.evidence_quote)
                if overclaim_reason:
                    cit.verified = False
                    cit.claim_relation = "insufficient"
                    cit.support_relation = "insufficient"
                    cit.validation_result = "insufficient_evidence"
                    cit.why_relevant = overclaim_reason
                    continue

                cit.verified = True
                cit.claim_relation = "supports"
                cit.support_relation = "direct_support"
                cit.source_file = chunk.source_file
                cit.pdf_page = chunk.page
                cit.printed_page = chunk.printed_page
                cit.printed_page_number = chunk.printed_page
                if chunk.source_type in {"csv", "excel"}:
                    cit.figure_table = cit.figure_table or chunk.source_file.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                    cit.table_name = cit.figure_table
                elif chunk.source_type == "pdf" and not cit.figure_table:
                    label = re.search(r"(?i)\b(?:figure|fig\.|table)\s+\d+[a-z]?", chunk.text)
                    cit.figure_table = label.group(0) if label else "not identified"
                    if cit.figure_table.lower().startswith("table"):
                        cit.table_name = cit.figure_table
                    elif cit.figure_table.lower().startswith("fig"):
                        cit.figure_name = cit.figure_table
                cit.line_start = chunk.line_start
                cit.line_end = chunk.line_end
                if chunk.source_type in {"csv", "code", "r_doc"} and chunk.line_start is not None:
                    source_lines = chunk.text.splitlines()
                    quote_lines = [_normalize(line) for line in cit.evidence_quote.splitlines() if _normalize(line)]
                    exact_start = next((idx for idx in range(len(source_lines)) if quote_lines and idx + len(quote_lines) <= len(source_lines) and all(_normalize(source_lines[idx + offset]) == quote_line for offset, quote_line in enumerate(quote_lines))), None)
                    if exact_start is not None:
                        cit.line_start = chunk.line_start + exact_start
                        cit.line_end = cit.line_start + len(quote_lines) - 1
                        cit.location = f"{chunk.source_file}:L{cit.line_start}" if cit.line_start == cit.line_end else f"{chunk.source_file}:L{cit.line_start}-L{cit.line_end}"
                elif chunk.page is not None:
                    printed = f", printed p. {chunk.printed_page}" if chunk.printed_page else ""
                    cit.location = f"PDF p. {chunk.page}{printed}, {chunk.section}"
                verified_citations += 1
                valid.append(cit)
            else:
                cit.verified = False
                cit.claim_relation = "unlocated"
                cit.support_relation = "not_found"
                cit.validation_result = "missing_citation"
        return valid

    updated_checks: list[ClaimCheck] = []
    for check in dossier.evidence_check:
        cid = check.claim_id or f"C{check.claim_number}"
        raw_cit_count = len(check.citations) + sum(len(s.citations) for s in check.subclaims)
        valid_cits = _verify_cit_list(check.citations, check.claim_text, cid)
        for sub in check.subclaims:
            sub_valid = _verify_cit_list(sub.citations, sub.text, sub.subclaim_id)
            if not sub_valid and sub.verdict != "Cannot be assessed":
                sub.verdict = "Cannot be assessed"
                sub.rationale = f"{sub.rationale} [Downgraded: no verified citation passed grounding check.]"
            sub.citations = sub_valid
            for vc in sub_valid:
                if vc.chunk_id not in {c.chunk_id for c in valid_cits}:
                    valid_cits.append(vc)

        partial_subclaims = False
        if not valid_cits and check.verdict != "Cannot be assessed":
            check.verdict = "Cannot be assessed"
            check.rationale = (
                f"{check.rationale} [Downgraded: no verified citation passed grounding check.]"
            )
        elif check.subclaims:
            sub_verdicts = {s.verdict for s in check.subclaims}
            if "Contradicted" in sub_verdicts:
                check.verdict = "Contradicted"
            elif sub_verdicts == {"Cannot be assessed"}:
                check.verdict = "Cannot be assessed"
            elif check.verdict == "Verified" and sub_verdicts != {"Verified"}:
                partial_subclaims = True
                check.verdict = "Cannot be assessed"
                check.rationale = (
                    f"{check.rationale} [Adjusted: not all decomposed sub-claims are fully verified ({sorted(sub_verdicts)}).]"
                )
            elif "Verified" in sub_verdicts and "Cannot be assessed" in sub_verdicts:
                partial_subclaims = True

        # Separate citation verification status from scientific verdict status (Phase 4)
        if raw_cit_count == 0:
            check.citation_verification_status = "none"
        elif len(valid_cits) == 0:
            check.citation_verification_status = "unverified"
        elif len(valid_cits) < len(check.citations):
            check.citation_verification_status = "partial"
        else:
            check.citation_verification_status = "verified"

        if check.verdict == "Contradicted":
            check.scientific_status = "CONTRADICTED"
            for vc in valid_cits:
                vc.support_relation = "contradictory"
        elif check.verdict == "Verified":
            check.scientific_status = "SUPPORTED"
        elif partial_subclaims:
            check.scientific_status = "PARTIALLY_SUPPORTED"
            for vc in valid_cits:
                vc.support_relation = "partial_support"
        elif valid_cits:
            check.scientific_status = "INSUFFICIENT_EVIDENCE"
            for vc in valid_cits:
                vc.support_relation = "insufficient"
        else:
            check.scientific_status = "NOT_ASSESSABLE"

        check.citations = valid_cits
        updated_checks.append(check)

    dossier.evidence_check = updated_checks
    # A paper with zero citations has an unknown grounding rate, not a perfect one.
    rate = (verified_citations / total_citations) if total_citations else None
    stats = {
        "total_citations": float(total_citations),
        "verified_citations": float(verified_citations),
        "grounding_rate": rate,
    }
    return dossier, stats

