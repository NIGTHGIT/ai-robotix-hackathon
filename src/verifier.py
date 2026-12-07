"""Deterministic citation & grounding verifier (zero fabricated citations)."""

from __future__ import annotations

import re

from models import ClaimCheck, EvidenceChunk, ReviewDossier

WHITESPACE_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    """Normalize whitespace, unicode dashes, and soft PDF hyphenation for quote matching."""
    text = text.replace("-\n", "").replace("\u00ad", "")
    text = text.replace("–", "-").replace("—", "-").replace("−", "-")
    return WHITESPACE_RE.sub(" ", text).strip().lower()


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

    def _verify_cit_list(cits: list) -> list:
        nonlocal total_citations, verified_citations
        valid = []
        for cit in cits:
            total_citations += 1
            chunk = chunks_by_id.get(cit.chunk_id)
            if chunk is not None and verify_quote_in_chunk(cit.evidence_quote, chunk):
                cit.verified = True
                cit.source_file = chunk.source_file
                cit.pdf_page = chunk.page
                cit.printed_page = chunk.printed_page
                if chunk.source_type in {"csv", "excel"}:
                    cit.figure_table = cit.figure_table or chunk.source_file.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                elif chunk.source_type == "pdf" and not cit.figure_table:
                    label = re.search(r"(?i)\b(?:figure|fig\.|table)\s+\d+[a-z]?", chunk.text)
                    cit.figure_table = label.group(0) if label else "not identified"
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
        return valid

    updated_checks: list[ClaimCheck] = []
    for check in dossier.evidence_check:
        valid_cits = _verify_cit_list(check.citations)
        for sub in check.subclaims:
            sub_valid = _verify_cit_list(sub.citations)
            if not sub_valid and sub.verdict != "Cannot be assessed":
                sub.verdict = "Cannot be assessed"
                sub.rationale = f"{sub.rationale} [Downgraded: no verified citation passed grounding check.]"
            sub.citations = sub_valid
            for vc in sub_valid:
                if vc.chunk_id not in {c.chunk_id for c in valid_cits}:
                    valid_cits.append(vc)

        if not valid_cits and check.verdict != "Cannot be assessed":
            check.verdict = "Cannot be assessed"
            check.rationale = (
                f"{check.rationale} [Downgraded: no verified citation passed grounding check.]"
            )
        elif check.subclaims:
            sub_verdicts = {s.verdict for s in check.subclaims}
            if sub_verdicts == {"Cannot be assessed"}:
                check.verdict = "Cannot be assessed"
            elif check.verdict == "Supported" and sub_verdicts != {"Supported"}:
                check.verdict = "Partially supported"
                check.rationale = (
                    f"{check.rationale} [Adjusted: not all decomposed sub-claims are fully supported ({sorted(sub_verdicts)}).]"
                )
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

