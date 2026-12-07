"""Deterministic citation & grounding verifier (zero fabricated citations)."""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from models import ClaimCheck, EvidenceChunk, ReviewDossier

WHITESPACE_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    """Normalize whitespace and soft PDF hyphenation for quote matching."""
    text = text.replace("-\n", "").replace("\u00ad", "")
    return WHITESPACE_RE.sub(" ", text).strip().lower()


def verify_quote_in_chunk(quote: str, chunk: EvidenceChunk) -> bool:
    """Return True if quote is a verbatim (or >=0.92 normalized) match inside chunk.text."""
    q_norm = _normalize(quote)
    t_norm = _normalize(chunk.text)
    if not q_norm or len(q_norm) < 8:
        return False
    if q_norm in t_norm:
        return True
    # Sliding-window fallback only for minor PDF extraction whitespace/punctuation diffs
    if len(q_norm) <= len(t_norm):
        matcher = SequenceMatcher(None, q_norm, t_norm)
        match = matcher.find_longest_match(0, len(q_norm), 0, len(t_norm))
        if match.size / len(q_norm) >= 0.90:
            return True
    return False


def verify_dossier_grounding(
    dossier: ReviewDossier,
    chunks_by_id: dict[str, EvidenceChunk],
) -> tuple[ReviewDossier, dict[str, float]]:
    """Verify every citation in a dossier against real indexed chunks.

    - Sets `citation.verified = True` only when `chunk_id` exists and `evidence_quote` matches.
    - Drops unverified citations so no fabricated citation is emitted.
    - Downgrades claims with no remaining verified citations to `Cannot be assessed`
      unless already `Cannot be assessed`.
    """
    total_citations = 0
    verified_citations = 0

    updated_checks: list[ClaimCheck] = []
    for check in dossier.evidence_check:
        valid_cits = []
        for cit in check.citations:
            total_citations += 1
            chunk = chunks_by_id.get(cit.chunk_id)
            if chunk is not None and verify_quote_in_chunk(cit.evidence_quote, chunk):
                cit.verified = True
                verified_citations += 1
                valid_cits.append(cit)

        if not valid_cits and check.verdict != "Cannot be assessed":
            check.verdict = "Cannot be assessed"
            check.rationale = (
                f"{check.rationale} [Downgraded: no verified citation passed grounding check.]"
            )
        check.citations = valid_cits
        updated_checks.append(check)

    dossier.evidence_check = updated_checks
    rate = (verified_citations / total_citations) if total_citations else 1.0
    stats = {
        "total_citations": float(total_citations),
        "verified_citations": float(verified_citations),
        "grounding_rate": rate,
    }
    return dossier, stats

