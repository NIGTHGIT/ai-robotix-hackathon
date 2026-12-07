"""Targeted evidence-recovery pass for claims that failed the first grounding check.

The pass is deliberately narrow: it only sees claims that are still unresolved
and a bounded set of candidate fragments retrieved from the whole paper folder
(main text, figures, tables, supplements, code/docs). Every returned citation is
re-verified against the indexed chunk; a single fabricated quote means that
citation is discarded. If no verified evidence remains, the claim stays
``Cannot be assessed``.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from models import ClaimCheck, ClaimRecoveryOutput, Citation, EvidenceRecovery, ReviewDossier
from precision import _citation_for_quote, search_evidence
from verifier import verify_quote_in_chunk


def claim_key(claim: ClaimCheck) -> str:
    return claim.claim_id or f"C{claim.claim_number}"


def unresolved_claims(dossier: ReviewDossier) -> list[ClaimCheck]:
    """Claims with no verified citation or an explicit Cannot-be-assessed verdict."""
    out: list[ClaimCheck] = []
    for claim in dossier.evidence_check:
        verified = [c for c in claim.citations if c.verified]
        if claim.verdict == "Cannot be assessed" or not verified:
            out.append(claim)
    return out


def build_candidates(
    claims: Iterable[ClaimCheck],
    chunks: Iterable[Any],
    limit_per_claim: int = 6,
) -> dict[str, list[dict[str, Any]]]:
    """Retrieve exact candidate quotes for each unresolved claim from all indexed evidence."""
    chunk_list = list(chunks)
    out: dict[str, list[dict[str, Any]]] = {}
    for claim in claims:
        queries = [claim.claim_text] + [sub.text for sub in claim.subclaims if sub.text]
        merged: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for query in queries:
            for candidate in search_evidence(query, chunk_list, limit=limit_per_claim):
                key = (candidate["chunk"].chunk_id, candidate["quote"])
                if key in seen:
                    continue
                seen.add(key)
                merged.append(candidate)
        merged.sort(key=lambda item: item.get("score", 0.0), reverse=True)
        out[claim_key(claim)] = merged[:limit_per_claim]
    return out


def build_recovery_prompt(
    paper_id: str,
    claims: list[ClaimCheck],
    candidates: dict[str, list[dict[str, Any]]],
) -> str:
    """Build a strict, bounded recovery prompt with exact candidate quotes."""
    blocks: list[str] = []
    used_chars = 0
    for claim in claims:
        key = claim_key(claim)
        lines = [
            f"### Claim {key}",
            f"Text: {claim.claim_text}",
            f"Current verdict: {claim.verdict}",
        ]
        for sub in claim.subclaims:
            lines.append(f"  - Sub-claim {sub.subclaim_id}: {sub.text} (current: {sub.verdict})")
        lines.append("Candidate evidence (verbatim, from the indexed paper folder):")
        for candidate in candidates.get(key, []):
            chunk = candidate["chunk"]
            quote = candidate["quote"]
            location = f"PDF p. {chunk.page}, {chunk.section}" if getattr(chunk, "page", None) else f"{chunk.source_file}:L{chunk.line_start}-L{chunk.line_end}"
            block = f"[{chunk.chunk_id}] ({chunk.source_file} | {location})\n{quote}"
            if used_chars + len(block) > 24000:
                break
            used_chars += len(block)
            lines.append(block)
        if not candidates.get(key):
            lines.append("(No candidate evidence was retrieved from the indexed files.)")
        blocks.append("\n".join(lines))

    return f"""You are a strict scientific evidence-recovery reviewer working on paper `{paper_id}`.
The first review could not ground the claims below. Search ONLY the candidate fragments provided.
Your job is to decide whether any candidate is sufficient, and to return exact citations.

NON-NEGOTIABLE RULES:
- Use only the candidate fragments below. Never use external knowledge or invent a citation, page, table, figure, line, or quote.
- `chunk_id` MUST be copied exactly from a `[...]` label. `evidence_quote` MUST be copied VERBATIM from that fragment.
- If a candidate directly verifies the entire claim, use `Verified`.
- If it contradicts the claim, use `Contradicted` and quote the contradiction.
- If it supports only part of the claim, is indirect, or no candidate is sufficient, use `Cannot be assessed`, explain exactly what is verified vs missing, and set `outcome` to `no_evidence` or `insufficient_evidence`. Do NOT invent evidence to fill the report.
- For every claim, set `outcome` to `evidence_found` only if at least one citation you return is a verbatim, relevant quote.
- Do not change the claim text. Do not add new claims.

Return JSON matching the ClaimRecoveryOutput schema.

Claims and candidates:
{chr(10).join(blocks)}
"""


def _verify_citation(cit: Citation, chunks_by_id: dict[str, Any]) -> bool:
    chunk = chunks_by_id.get(cit.chunk_id)
    if chunk is None or not verify_quote_in_chunk(cit.evidence_quote, chunk):
        return False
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
    if chunk.page is not None:
        printed = f", printed p. {chunk.printed_page}" if chunk.printed_page else ""
        cit.location = f"PDF p. {chunk.page}{printed}, {chunk.section}"
    elif chunk.line_start is not None:
        cit.location = f"{chunk.source_file}:L{chunk.line_start}-L{chunk.line_end}"
    return True


def apply_recovery_output(
    dossier: ReviewDossier,
    output: ClaimRecoveryOutput | None,
    chunks_by_id: dict[str, Any],
    candidates: dict[str, list[dict[str, Any]]],
) -> ReviewDossier:
    """Apply a recovery answer without ever accepting an unverified citation."""
    by_key: dict[str, Any] = {}
    by_number: dict[int, Any] = {}
    if output is not None:
        for item in output.claims:
            if item.claim_id:
                by_key[item.claim_id] = item
            if item.claim_number is not None:
                by_number[item.claim_number] = item

    existing_recovery = {rec.claim_id: rec for rec in dossier.evidence_recovery}
    for claim in dossier.evidence_check:
        key = claim_key(claim)
        if claim.verdict != "Cannot be assessed" and any(c.verified for c in claim.citations):
            claim.recovery_status = "not_needed"
            continue
        item = by_key.get(key) or by_number.get(claim.claim_number)
        before = claim.verdict
        candidate_cits = [
            _citation_for_quote(c["chunk"], c["quote"], "Candidato de la búsqueda adicional")
            for c in candidates.get(key, [])
        ]
        valid: list[Citation] = []
        if item is not None:
            for cit in item.citations:
                if _verify_citation(cit, chunks_by_id):
                    valid.append(cit)

        if item is not None and valid and item.verdict != "Cannot be assessed":
            claim.verdict = item.verdict
            claim.rationale = item.rationale or claim.rationale
            existing = {c.chunk_id for c in claim.citations if c.verified}
            claim.citations = [c for c in claim.citations if c.verified] + [c for c in valid if c.chunk_id not in existing]
            claim.recovery_status = "evidence_found"
            claim.recovery_note = (
                "Evidencia recuperada en una segunda búsqueda sobre todo el artículo, figuras, tablas y suplementos. "
                "La cita fue verificada literalmente contra el fragmento indexado."
            )
            outcome = "evidence_found"
            explanation = claim.recovery_note
        elif item is not None and valid:
            claim.recovery_status = "insufficient_evidence"
            claim.recovery_note = (
                "La segunda búsqueda encontró fragmentos relacionados, pero no suficientes para cambiar el veredicto. "
                "Se conserva Cannot be assessed."
            )
            outcome = "insufficient_evidence"
            explanation = claim.recovery_note
        else:
            claim.recovery_status = "no_evidence"
            claim.recovery_note = (
                "Se buscó de nuevo en todo el artículo, secciones relacionadas, figuras, tablas y documentos complementarios; "
                "no se encontró evidencia verificable suficiente. Se conserva Cannot be assessed y no se inventó ninguna cita."
            )
            outcome = "no_evidence"
            explanation = claim.recovery_note

        if before != "Cannot be assessed" and claim.verdict == before and not valid:
            claim.recovery_status = "not_needed"

        record = EvidenceRecovery(
            claim_id=key,
            claim_text=claim.claim_text,
            outcome=outcome,  # type: ignore[arg-type]
            searched_scope=sorted({c["chunk"].source_file for c in candidates.get(key, [])}) or ["todos los fragmentos indexados"],
            candidate_citations=valid or candidate_cits,
            verdict_before=before,
            verdict_after=claim.verdict,
            explanation=explanation,
        )
        existing_recovery[key] = record

    dossier.evidence_recovery = list(existing_recovery.values())
    return dossier
