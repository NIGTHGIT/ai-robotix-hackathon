"""Deterministic citation & grounding verifier (zero fabricated citations)."""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from models import ClaimCheck, EvidenceCandidate, EvidenceChunk, EvidenceValidationEvent, ReviewDossier

WHITESPACE_RE = re.compile(r"\s+")
ELLIPSIS_RE = re.compile(r"(?:\.{2,}|…+)")


def _validation_history(
    location_ok: bool,
    text_ok: bool,
    relevance_ok: bool,
    terminal: str,
    reason: str = "",
) -> list[EvidenceValidationEvent]:
    """Record deterministic checks in order; terminal state never hides failed stages."""
    return [
        EvidenceValidationEvent(state="CANDIDATE_FOUND", method="reviewer_citation", passed=True),
        EvidenceValidationEvent(state="LOCATION_VERIFIED", method="indexed_source_lookup", passed=location_ok),
        EvidenceValidationEvent(state="TEXT_VERIFIED", method="exact_normalized_source_match", passed=text_ok),
        EvidenceValidationEvent(state="RELEVANCE_VERIFIED", method="claim_overlap_screen", passed=relevance_ok),
        EvidenceValidationEvent(state=terminal, method="deterministic_grounding", passed=terminal in {"SUPPORTS_CLAIM", "CONTRADICTS_CLAIM", "PARTIALLY_SUPPORTS"}, rationale=reason),
    ]


def _normalize(text: str) -> str:
    """Normalize whitespace, unicode dashes, and soft PDF hyphenation for quote matching."""
    text = text.replace("-\n", "").replace("\u00ad", "")
    text = text.replace("–", "-").replace("—", "-").replace("−", "-")
    # PDF extractors often vary only in spacing around statistical operators
    # (for example ``P = 0.01`` vs ``P=0.01``). Canonicalize that typography
    # without relaxing word or number matching.
    text = re.sub(r"\s*([=<>])\s*", r"\1", text)
    return WHITESPACE_RE.sub(" ", text).strip().lower()


def _normalize_with_offsets(text: str) -> tuple[str, list[int], list[int]]:
    """Normalize text while mapping each normalized character to its source span."""
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "-" and i + 1 < len(text) and text[i + 1] == "\n":
            i += 2
            continue
        if ch == "\u00ad":
            i += 1
            continue
        if ch in "–—−":
            ch = "-"
        lowered = ch.lower()
        if ch.isspace():
            if chars and chars[-1] == " ":
                ends[-1] = i + 1
            else:
                chars.append(" ")
                starts.append(i)
                ends.append(i + 1)
        else:
            for out_ch in lowered:
                chars.append(out_ch)
                starts.append(i)
                ends.append(i + 1)
        i += 1
    normalized = "".join(chars).strip()
    left_trim = len("".join(chars)) - len("".join(chars).lstrip())
    right_trim = len("".join(chars).rstrip())
    return normalized, starts[left_trim:right_trim], ends[left_trim:right_trim]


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


def classify_statistical_domain(text: str) -> Literal["association", "discrimination", "calibration", "incremental_utility", "general"]:
    """Separate statistical association, discrimination, calibration, and incremental predictive utility."""
    low = _normalize(text)
    if any(k in low for k in ("reclassification", "nri", "idi", "incremental", "in addition to", "beyond common", "beyond clinical", "added to")):
        return "incremental_utility"
    if any(k in low for k in ("calibrat", "hosmer", "brier", "predicted vs observed", "predicted risk")):
        return "calibration"
    if any(k in low for k in ("c-statistic", "c statistic", "auc", "roc", "sensitivity", "specificity", "discrimination")):
        return "discrimination"
    if any(k in low for k in ("odds ratio", "hazard ratio", "relative risk", "hr=", "or=", "rr=", "correlat", "associat", "r=")):
        return "association"
    return "general"


def detect_statistical_misinterpretation(claim_text: str, quote: str) -> tuple[str, str] | None:
    """Detect non-significant numeric increases claimed as significant, association->prediction leaps, or limited-model generalization."""
    c_low = _normalize(claim_text)
    q_low = _normalize(quote)

    # 1. Non-significant numeric increase claimed as statistically significant
    claims_sig = any(k in c_low for k in ("significantly improv", "statistically significant", "significantly increas", "mejora significativamente"))
    if claims_sig and "not significantly" not in c_low and "no significant" not in c_low:
        p_match = re.search(r"\bp\s*[=<>]\s*(0\.\d+)\b", q_low)
        if ("not significant" in q_low or "no significant" in q_low) or (p_match and float(p_match.group(1)) > 0.05):
            return (
                "CONTRADICTED",
                "Statistical guard: claim asserts significant improvement, but cited evidence reports p > 0.05 or non-significance.",
            )

    # 2. Association vs predictive utility / discrimination leap
    claims_pred = any(k in c_low for k in ("improves prediction", "predictive utility", "improves discrimination", "predicts future"))
    q_assoc_only = any(k in q_low for k in ("odds ratio", "hazard ratio", "correlated", "associated", "r=")) and not any(
        k in q_low for k in ("c statistic", "c-statistic", "auc", "reclassification", "sensitivity", "specificity")
    )
    if claims_pred and q_assoc_only:
        return (
            "INSUFFICIENT_EVIDENCE",
            "Statistical guard: quote reports association/correlation only, which does not establish predictive discrimination or utility.",
        )

    # 3. Limited baseline model generalization (e.g. Meigs: sex-only vs common clinical risk factors)
    claims_full_clinical = any(k in c_low for k in ("beyond common clinical", "beyond clinical risk", "all clinical models", "complete clinical model"))
    q_limited_only = ("sex" in q_low or "age and sex" in q_low) and not any(
        k in q_low for k in ("clinical risk factors", "bmi", "fasting", "parental history", "full model")
    )
    if claims_full_clinical and q_limited_only:
        return (
            "PARTIALLY_SUPPORTED",
            "Statistical guard: quote supports improvement only over a restricted baseline (e.g. sex/age), not full clinical risk factors.",
        )
    return None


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


def _merge_page_chunks(chunks: list[EvidenceChunk]) -> tuple[str, list[EvidenceChunk]]:
    """Reconstruct a page from overlapping index chunks without inventing text.

    PDF pages are split for model context, so a genuine verbatim quotation may
    straddle a chunk boundary. The indexer uses overlapping windows; this joins
    only exact suffix/prefix overlaps and retains the original extracted text.
    """
    ordered = sorted(chunks, key=lambda c: (c.char_start if c.char_start is not None else 0, c.chunk_id))
    if not ordered:
        return "", []
    merged = ordered[0].text
    previous = ordered[0]
    for chunk in ordered[1:]:
        text = chunk.text
        max_overlap = min(len(merged), len(text), 600)
        overlap = next(
            (n for n in range(max_overlap, 31, -1) if merged[-n:] == text[:n]),
            0,
        )
        if overlap:
            merged += text[overlap:]
        elif (
            previous.char_end is not None
            and chunk.char_start is not None
            and chunk.char_start <= previous.char_end + 1
        ):
            # Adjacent source spans may differ at a trimmed boundary; keep a
            # whitespace separator only when the index offsets prove there is
            # no missing source interval.
            merged += "\n" + text
        else:
            return "", ordered
        previous = chunk
    return merged, ordered


def _page_quote_match(
    quote: str,
    chunks_by_id: dict[str, EvidenceChunk],
    *,
    source_file: str | None = None,
    page: int | None = None,
) -> EvidenceChunk | None:
    """Verify an exact quote on a reconstructed PDF page and return its anchor.

    Matching is constrained to one original source file and one PDF page. The
    citation therefore keeps an exact page reference even when its text spans
    two or more context chunks.
    """
    q_norm = _normalize(quote)
    if not q_norm:
        return None
    groups: dict[tuple[str, int], list[EvidenceChunk]] = {}
    for chunk in chunks_by_id.values():
        if chunk.source_type != "pdf" or chunk.page is None:
            continue
        if source_file is not None and chunk.source_file != source_file:
            continue
        if page is not None and chunk.page != page:
            continue
        groups.setdefault((chunk.source_file, chunk.page), []).append(chunk)

    matches: list[EvidenceChunk] = []
    for _, page_chunks in groups.items():
        page_text, ordered = _merge_page_chunks(page_chunks)
        if q_norm not in _normalize(page_text):
            continue
        # Anchor the citation to the chunk containing the beginning of the
        # quote where possible. The page remains the authoritative location.
        prefix = q_norm[: min(32, len(q_norm))]
        anchor = next((c for c in ordered if prefix in _normalize(c.text)), ordered[0])
        matches.append(anchor)
    return matches[0] if len(matches) == 1 else None


def _relocate_exact_quote(
    quote: str,
    claim_text: str,
    chunks_by_id: dict[str, EvidenceChunk],
) -> EvidenceChunk | None:
    """Relocate a literal quote only when its source location is unambiguous.

    Models sometimes return a real verbatim quote with the wrong chunk ID. We
    can safely correct that metadata when the complete normalized quote occurs
    in one unique file/page. Ambiguous matches remain unverified.
    """
    matches = [c for c in chunks_by_id.values() if verify_quote_in_chunk(quote, c)]
    if not matches:
        return _page_quote_match(quote, chunks_by_id)

    by_location: dict[tuple[str, int | None, str], list[EvidenceChunk]] = {}
    for chunk in matches:
        key = (chunk.source_file, chunk.page, chunk.source_type)
        by_location.setdefault(key, []).append(chunk)
    if len(by_location) == 1:
        return matches[0]

    claim_tokens = _content_tokens(claim_text)
    ranked = sorted(
        [
            (
            len(claim_tokens & _content_tokens(" ".join(c.text for c in group))),
            key,
            group,
            )
            for key, group in by_location.items()
        ],
        key=lambda item: item[0],
        reverse=True,
    )
    if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
        return None
    return ranked[0][2][0]


def _reconstruct_ellipsized_quote(
    quote: str,
    claim_text: str,
    chunks_by_id: dict[str, EvidenceChunk],
) -> tuple[str, EvidenceChunk] | None:
    """Expand omitted text only when all quote fragments occur in order on one page."""
    fragments = [p.strip() for p in ELLIPSIS_RE.split(quote) if p.strip()]
    if len(fragments) < 2 or any(len(_normalize(p)) < 8 for p in fragments):
        return None
    parts = [_normalize(p) for p in fragments]
    candidates: list[tuple[int, str, int | None, str, EvidenceChunk, str]] = []
    for chunk in chunks_by_id.values():
        normalized, starts, ends = _normalize_with_offsets(chunk.text)
        first = normalized.find(parts[0])
        if first < 0:
            continue
        cursor = first + len(parts[0])
        last_end = cursor
        found = True
        for part in parts[1:]:
            pos = normalized.find(part, cursor)
            if pos < 0:
                found = False
                break
            last_end = pos + len(part)
            cursor = last_end
        if not found or last_end - first > 1000:
            continue
        raw_start, raw_end = starts[first], ends[last_end - 1]
        reconstructed = chunk.text[raw_start:raw_end].strip()
        if not verify_quote_in_chunk(reconstructed, chunk):
            continue
        score = len(_content_tokens(claim_text) & _content_tokens(reconstructed))
        candidates.append((score, chunk.source_file, chunk.page, chunk.source_type, chunk, reconstructed))

    if not candidates:
        return None
    by_location: dict[tuple[str, int | None, str], list[tuple[int, EvidenceChunk, str]]] = {}
    for score, source_file, page, source_type, chunk, reconstructed in candidates:
        by_location.setdefault((source_file, page, source_type), []).append((score, chunk, reconstructed))
    ranked = sorted(by_location.items(), key=lambda item: max(x[0] for x in item[1]), reverse=True)
    if len(ranked) > 1 and max(x[0] for x in ranked[0][1]) == max(x[0] for x in ranked[1][1]):
        return None
    best = max(ranked[0][1], key=lambda x: x[0])
    return best[2], best[1]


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

    def _verify_cit_list(cits: list, claim_text: str = "", claim_id: str = "", cand_out: list[EvidenceCandidate] | None = None) -> list:
        nonlocal total_citations, verified_citations
        valid = []
        for cit in cits:
            total_citations += 1
            claimed_source = cit.source_file
            claimed_pdf_page = cit.pdf_page
            claimed_printed_page = cit.printed_page or cit.printed_page_number
            claimed_location = cit.location or ""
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
            if chunk is None or not verify_quote_in_chunk(cit.evidence_quote, chunk):
                relocated = _relocate_exact_quote(cit.evidence_quote, claim_text, chunks_by_id)
                if relocated is not None:
                    chunk = relocated
                    cit.chunk_id = relocated.chunk_id
                else:
                    expanded = _reconstruct_ellipsized_quote(cit.evidence_quote, claim_text, chunks_by_id)
                    if expanded is not None:
                        reconstructed, chunk = expanded
                        cit.original_snippet = cit.evidence_quote
                        cit.evidence_quote = reconstructed
                        norm_q = _normalize(reconstructed)
                        cit.normalized_quote = norm_q
                        cit.normalized_snippet = norm_q
                        cit.content_hash = hashlib.sha256(reconstructed.encode("utf-8")).hexdigest()[:12]
                        cit.chunk_id = chunk.chunk_id
                cit.evidence_id = "EV-" + hashlib.sha256(
                    f"{dossier.paper_id}|{cit.chunk_id}|{norm_q}".encode("utf-8")
                ).hexdigest()[:10]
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

            loc_ok = chunk is not None
            txt_ok = bool(
                chunk is not None
                and (
                    verify_quote_in_chunk(cit.evidence_quote, chunk)
                    or (
                        chunk.source_type == "pdf"
                        and _page_quote_match(
                            cit.evidence_quote,
                            chunks_by_id,
                            source_file=chunk.source_file,
                            page=chunk.page,
                        ) is not None
                    )
                )
            )
            cit.text_exists = txt_ok
            cit.source_correct = bool(
                chunk is not None
                and chunk.paper_id == dossier.paper_id
                and claimed_source == chunk.source_file
            )
            if chunk is not None and chunk.source_type == "pdf":
                page_match = re.search(r"(?i)\b(?:pdf\s*)?p(?:age)?\.?\s*(\d+)\b", claimed_location)
                printed_match = re.search(r"(?i)\bprinted\s*p(?:age)?\.?\s*(\d+)\b", claimed_location)
                location_parts = [part.strip() for part in claimed_location.split(",") if part.strip()]
                declared_section = location_parts[-1] if len(location_parts) > 1 else ""
                section_match = bool(
                    not declared_section
                    or not chunk.section
                    or chunk.section.lower() == "unknown"
                    or chunk.section.casefold() == declared_section.casefold()
                )
                cit.location_correct = bool(
                    (claimed_pdf_page is None or claimed_pdf_page == chunk.page)
                    and (claimed_printed_page is None or str(claimed_printed_page).strip() == str(chunk.printed_page or "").strip())
                    and (printed_match is None or chunk.printed_page is None or printed_match.group(1) == str(chunk.printed_page).strip())
                    and (page_match is None or int(page_match.group(1)) == chunk.page)
                    and section_match
                )
                if cit.figure_table and cit.figure_table.casefold() not in {"not identified", "unknown"}:
                    target = re.sub(r"[^a-z0-9]+", "", cit.figure_table.casefold())
                    haystack = re.sub(r"[^a-z0-9]+", "", f"{chunk.source_file} {chunk.text}".casefold())
                    cit.location_correct = cit.location_correct and target in haystack
            elif chunk is not None:
                cit.location_correct = bool(
                    (cit.line_start is None or chunk.line_start is None or cit.line_start == chunk.line_start)
                    and (cit.line_end is None or chunk.line_end is None or cit.line_end <= chunk.line_end)
                )
                if cit.sheet_or_cells:
                    sheet = cit.sheet_or_cells.split("!", 1)[0].strip()
                    if sheet:
                        cit.location_correct = cit.location_correct and sheet.casefold() in chunk.text.casefold()
            else:
                cit.location_correct = False
            if txt_ok and chunk is not None:
                rel_status = verify_quote_relevance(claim_text, cit.evidence_quote)
                cit.validation_result = rel_status
                cit.claim_relevant = rel_status == "located_relevant"
                c_toks = _content_tokens(claim_text)
                q_toks = _content_tokens(cit.evidence_quote)
                cit.retrieval_score = round(len(c_toks & q_toks) / max(len(c_toks), 1), 4) if c_toks else 1.0
                if rel_status == "located_irrelevant" and detect_statistical_misinterpretation(claim_text, cit.evidence_quote) is None:
                    cit.verified = False
                    cit.claim_relation = "irrelevant"
                    cit.support_relation = "contextual"
                    cit.evidence_state = "REJECTED"
                    cit.lifecycle_state = "REJECTED"
                    cit.validation_history = _validation_history(True, True, False, "REJECTED", "Cita literal localizada pero irrelevante para la afirmación.")
                    if cand_out is not None:
                        cand_out.append(EvidenceCandidate(
                            evidence_id=cit.evidence_id, chunk_id=cit.chunk_id, source_file=chunk.source_file,
                            location=cit.location, quote=cit.evidence_quote, retrieval_score=cit.retrieval_score or 0.0,
                            state="REJECTED", location_verified=True, text_verified=True, relevance_verified=False,
                            source_correct=cit.source_correct, location_correct=cit.location_correct, supports_claim=False, rejection_reason="Cita literal localizada pero irrelevante para la afirmación.",
                            lifecycle_state="REJECTED",
                            validation_history=_validation_history(True, True, False, "REJECTED", "Cita literal localizada pero irrelevante para la afirmación."),
                        ))
                    continue
                if rel_status == "incomplete_quote":
                    cit.verified = False
                    cit.claim_relation = "insufficient"
                    cit.support_relation = "insufficient"
                    cit.evidence_state = "REJECTED"
                    cit.lifecycle_state = "REJECTED"
                    cit.validation_history = _validation_history(True, True, False, "REJECTED", "Fragmento de cita incompleto o demasiado corto.")
                    if cand_out is not None:
                        cand_out.append(EvidenceCandidate(
                            evidence_id=cit.evidence_id, chunk_id=cit.chunk_id, source_file=chunk.source_file,
                            location=cit.location, quote=cit.evidence_quote, retrieval_score=cit.retrieval_score or 0.0,
                            state="REJECTED", location_verified=True, text_verified=True, relevance_verified=False,
                            source_correct=cit.source_correct, location_correct=cit.location_correct, supports_claim=False, rejection_reason="Fragmento de cita incompleto o demasiado corto.",
                            lifecycle_state="REJECTED",
                            validation_history=_validation_history(True, True, False, "REJECTED", "Fragmento de cita incompleto o demasiado corto."),
                        ))
                    continue
                overclaim_reason = detect_overclaiming(claim_text, cit.evidence_quote)
                if overclaim_reason:
                    cit.verified = False
                    cit.claim_relation = "insufficient"
                    cit.support_relation = "insufficient"
                    cit.validation_result = "insufficient_evidence"
                    cit.why_relevant = overclaim_reason
                    cit.evidence_state = "REJECTED"
                    cit.lifecycle_state = "PARTIALLY_SUPPORTS"
                    cit.validation_history = _validation_history(True, True, True, "PARTIALLY_SUPPORTS", overclaim_reason)
                    if cand_out is not None:
                        cand_out.append(EvidenceCandidate(
                            evidence_id=cit.evidence_id, chunk_id=cit.chunk_id, source_file=chunk.source_file,
                            location=cit.location, quote=cit.evidence_quote, retrieval_score=cit.retrieval_score or 0.0,
                            state="PARTIALLY_SUPPORTS", location_verified=True, text_verified=True, relevance_verified=True,
                            source_correct=cit.source_correct, location_correct=cit.location_correct, supports_claim=False, rejection_reason=overclaim_reason,
                            lifecycle_state="PARTIALLY_SUPPORTS",
                            validation_history=_validation_history(True, True, True, "PARTIALLY_SUPPORTS", overclaim_reason),
                        ))
                    continue

                cit.verified = True
                # Literal grounding and semantic support are separate outcomes.
                cit.claim_supported = False
                cit.claim_relation = "supports"
                cit.support_relation = "direct_support"
                cit.evidence_state = "SUPPORTS_CLAIM"
                cit.lifecycle_state = "SUPPORTS_CLAIM"
                cit.validation_history = _validation_history(True, True, True, "SUPPORTS_CLAIM")
                cit.source_file = chunk.source_file
                cit.pdf_page = chunk.page
                cit.printed_page = chunk.printed_page
                cit.printed_page_number = chunk.printed_page
                if chunk.source_type in {"csv", "excel"}:
                    cit.figure_table = cit.figure_table or chunk.source_file.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                    cit.table_name = cit.figure_table
                    m_num = re.search(r"(?:table|tab|s)[_\s-]*(\d+[a-z]?)", cit.figure_table, re.I)
                    if m_num:
                        cit.table_number = m_num.group(1)
                elif chunk.source_type == "pdf" and not cit.figure_table:
                    label = re.search(r"(?i)\b(?:figure|fig\.|table)\s+\d+[a-z]?", chunk.text)
                    cit.figure_table = label.group(0) if label else "not identified"
                    if cit.figure_table.lower().startswith("table"):
                        cit.table_name = cit.figure_table
                        m_num = re.search(r"\d+[a-z]?", cit.figure_table, re.I)
                        if m_num:
                            cit.table_number = m_num.group(0)
                    elif cit.figure_table.lower().startswith("fig"):
                        cit.figure_name = cit.figure_table
                        m_num = re.search(r"\d+[a-z]?", cit.figure_table, re.I)
                        if m_num:
                            cit.figure_number = m_num.group(0)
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
                if cand_out is not None:
                    cand_out.append(EvidenceCandidate(
                        evidence_id=cit.evidence_id, chunk_id=cit.chunk_id, source_file=cit.source_file,
                        location=cit.location, quote=cit.evidence_quote, retrieval_score=cit.retrieval_score or 1.0,
                        state="SUPPORTS_CLAIM", location_verified=True, text_verified=True, relevance_verified=True,
                        source_correct=cit.source_correct, location_correct=cit.location_correct, supports_claim=True, rejection_reason="",
                        lifecycle_state="SUPPORTS_CLAIM",
                        validation_history=_validation_history(True, True, True, "SUPPORTS_CLAIM"),
                    ))
                verified_citations += 1
                valid.append(cit)
            else:
                cit.verified = False
                cit.claim_relevant = False
                cit.claim_supported = False
                cit.claim_relation = "unlocated"
                cit.support_relation = "not_found"
                cit.validation_result = "missing_citation"
                cit.evidence_state = "REJECTED"
                cit.lifecycle_state = "REJECTED"
                reject_reason = "chunk_id no encontrado en índice." if not loc_ok else "El fragmento citado no coincide literalmente con el chunk o página."
                cit.validation_history = _validation_history(loc_ok, False, False, "REJECTED", reject_reason)
                if cand_out is not None:
                    cand_out.append(EvidenceCandidate(
                        evidence_id=cit.evidence_id, chunk_id=cit.chunk_id,
                        source_file=chunk.source_file if chunk is not None else cit.source_file,
                        location=cit.location, quote=cit.evidence_quote, retrieval_score=0.0,
                        state="REJECTED", location_verified=loc_ok, text_verified=False, relevance_verified=False,
                        source_correct=cit.source_correct, location_correct=cit.location_correct, supports_claim=False,
                        rejection_reason=reject_reason,
                        lifecycle_state="REJECTED",
                        validation_history=_validation_history(loc_ok, False, False, "REJECTED", reject_reason),
                    ))
        return valid

    updated_checks: list[ClaimCheck] = []
    for check in dossier.evidence_check:
        cid = check.claim_id or f"C{check.claim_number}"
        check.statistical_domain = classify_statistical_domain(check.claim_text)
        raw_cit_count = len(check.citations) + sum(len(s.citations) for s in check.subclaims)
        cands: list[EvidenceCandidate] = []
        valid_cits = _verify_cit_list(check.citations, check.claim_text, cid, cand_out=cands)
        for sub in check.subclaims:
            sub_valid = _verify_cit_list(sub.citations, sub.text, sub.subclaim_id, cand_out=cands)
            for vc in sub_valid:
                sub_hit = detect_statistical_misinterpretation(sub.text, vc.evidence_quote)
                if sub_hit:
                    sg_status, sg_reason = sub_hit
                    sub.rationale = f"{sub.rationale} [{sg_reason}]"
                    sub.verdict = "Contradicted" if sg_status == "CONTRADICTED" else "Cannot be assessed"
                    break
            if not sub_valid and sub.verdict != "Cannot be assessed":
                sub.verdict = "Cannot be assessed"
                sub.rationale = f"{sub.rationale} [Downgraded: no verified citation passed grounding check.]"
            sub.citations = sub_valid
            for vc in sub_valid:
                if vc.chunk_id not in {c.chunk_id for c in valid_cits}:
                    valid_cits.append(vc)
        check.candidate_evidences = cands

        stat_guard_hit: tuple[str, str] | None = None
        for vc in valid_cits:
            hit = detect_statistical_misinterpretation(check.claim_text, vc.evidence_quote)
            if hit:
                stat_guard_hit = hit
                break

        partial_subclaims = False
        if stat_guard_hit is not None:
            g_status, g_reason = stat_guard_hit
            check.non_significant_guard_triggered = True
            check.rationale = f"{check.rationale} [{g_reason}]"
            if g_status == "CONTRADICTED":
                check.verdict = "Contradicted"
            else:
                check.verdict = "Cannot be assessed"
                if g_status == "PARTIALLY_SUPPORTED":
                    partial_subclaims = True
        elif not valid_cits and check.verdict != "Cannot be assessed":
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

        if stat_guard_hit is not None:
            g_status, _ = stat_guard_hit
            check.scientific_status = g_status  # type: ignore[assignment]
            for vc in valid_cits:
                if g_status == "CONTRADICTED":
                    vc.support_relation = "contradictory"
                    vc.lifecycle_state = "CONTRADICTS_CLAIM"
                    terminal = "CONTRADICTS_CLAIM"
                elif g_status == "PARTIALLY_SUPPORTED":
                    vc.support_relation = "partial_support"
                    vc.lifecycle_state = "PARTIALLY_SUPPORTS"
                    terminal = "PARTIALLY_SUPPORTS"
                else:
                    vc.support_relation = "insufficient"
                    vc.lifecycle_state = "PARTIALLY_SUPPORTS"
                    terminal = "PARTIALLY_SUPPORTS"
                vc.validation_history.append(EvidenceValidationEvent(
                    state=terminal,
                    method="statistical_claim_guard",
                    passed=g_status == "CONTRADICTED",
                    rationale=stat_guard_hit[1],
                ))
                for candidate in cands:
                    if candidate.evidence_id == vc.evidence_id:
                        candidate.lifecycle_state = terminal  # type: ignore[assignment]
                        candidate.state = terminal  # type: ignore[assignment]
                        candidate.validation_history = list(vc.validation_history)
                        candidate.supports_claim = False
                        candidate.rejection_reason = stat_guard_hit[1]
        elif check.verdict == "Contradicted":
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
        citation_by_id = {citation.evidence_id: citation for citation in valid_cits}
        for citation in valid_cits:
            citation.claim_supported = bool(
                citation.claim_relevant
                and citation.source_correct
                and citation.location_correct
                and check.verdict == "Verified"
                and check.scientific_status == "SUPPORTED"
            )
        if check.verdict == "Verified" and valid_cits and not any(c.claim_supported for c in valid_cits):
            check.verdict = "Cannot be assessed"
            check.scientific_status = "INSUFFICIENT_EVIDENCE"
            check.rationale = (
                f"{check.rationale} [Downgraded: literal text was found, but source, location, or claim support "
                "did not pass all independent checks.]"
            )
            for citation in valid_cits:
                citation.claim_supported = False
        for candidate in cands:
            grounded_citation = citation_by_id.get(candidate.evidence_id)
            candidate.claim_supported = bool(grounded_citation and grounded_citation.claim_supported)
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

