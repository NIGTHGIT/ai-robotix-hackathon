"""Deterministic citation & grounding verifier (zero fabricated citations)."""

from __future__ import annotations

import hashlib
import difflib
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Literal

from models import Citation, ClaimCheck, EvidenceCandidate, EvidenceChunk, EvidenceValidationEvent, ReviewDossier
from decision import aggregate_claim_verdict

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


_CHAR_TRANSLATIONS = {
    "–": "-",
    "—": "-",
    "−": "-",
    "≤": "<=",
    "≥": ">=",
    "≦": "<=",
    "≧": ">=",
    "×": "x",
    "’": "'",
    "‘": "'",
    "“": '"',
    "”": '"',
}


def _source_chars(text: str) -> tuple[list[str], list[int], list[int]]:
    """Map every source character to its comparison form while keeping its span.

    NFKD folds ligatures, superscripts, full-width forms, and accents, so a PDF
    that extracted ``ﬁ`` still matches the same quote typed normally. Diacritics
    are dropped for comparison only; the original text is never modified.
    """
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
        mapped = _CHAR_TRANSLATIONS.get(ch)
        if mapped is None:
            mapped = unicodedata.normalize("NFKD", ch)
        for out_ch in mapped.lower():
            if unicodedata.combining(out_ch):
                continue
            chars.append(out_ch)
            starts.append(i)
            ends.append(i + 1)
        i += 1
    return chars, starts, ends


def _transform(
    text: str,
    starts: list[int],
    ends: list[int],
    pattern: re.Pattern[str],
    replacement,
) -> tuple[str, list[int], list[int]]:
    """Apply a regex rewrite while keeping a source span for every output char."""
    out_chars: list[str] = []
    out_starts: list[int] = []
    out_ends: list[int] = []
    cursor = 0
    for match in pattern.finditer(text):
        for idx in range(cursor, match.start()):
            out_chars.append(text[idx])
            out_starts.append(starts[idx])
            out_ends.append(ends[idx])
        new_text, source_indices = replacement(match)
        for out_ch, src_idx in zip(new_text, source_indices):
            out_chars.append(out_ch)
            out_starts.append(starts[src_idx])
            out_ends.append(ends[src_idx])
        cursor = match.end()
    for idx in range(cursor, len(text)):
        out_chars.append(text[idx])
        out_starts.append(starts[idx])
        out_ends.append(ends[idx])
    return "".join(out_chars), out_starts, out_ends


_OPERATOR_SPACING_RE = re.compile(r"\s*([=<>])\s*")
_LEADING_ZERO_RE = re.compile(r"(?<!\d)\.(\d)")
_PERCENT_SPACING_RE = re.compile(r"(\d)\s+%")
_PLUS_MINUS_SPACING_RE = re.compile(r"\s*±\s*")


def _normalize_with_offsets(text: str) -> tuple[str, list[int], list[int]]:
    """Normalize text while mapping each normalized character to its source span."""
    chars, starts, ends = _source_chars(text)
    text_u = "".join(chars)

    # PDF extractors often vary only in spacing around statistical operators
    # (``P = 0.01`` vs ``P=0.01``) or write ``.01`` instead of ``0.01``.
    text_u, starts, ends = _transform(
        text_u, starts, ends, _OPERATOR_SPACING_RE,
        lambda m: (m.group(1), [m.start(1)]),
    )
    text_u, starts, ends = _transform(
        text_u, starts, ends, _LEADING_ZERO_RE,
        lambda m: ("0." + m.group(1), [m.start(), m.start(), m.start(1)]),
    )
    text_u, starts, ends = _transform(
        text_u, starts, ends, _PERCENT_SPACING_RE,
        lambda m: (m.group(1) + "%", [m.start(1), m.end() - 1]),
    )
    text_u, starts, ends = _transform(
        text_u, starts, ends, _PLUS_MINUS_SPACING_RE,
        lambda m: ("±", [m.start() + m.group(0).index("±")]),
    )

    collapsed_chars: list[str] = []
    collapsed_starts: list[int] = []
    collapsed_ends: list[int] = []
    for idx, ch in enumerate(text_u):
        if ch.isspace():
            if collapsed_chars and collapsed_chars[-1] == " ":
                collapsed_ends[-1] = ends[idx]
            else:
                collapsed_chars.append(" ")
                collapsed_starts.append(starts[idx])
                collapsed_ends.append(ends[idx])
        else:
            collapsed_chars.append(ch)
            collapsed_starts.append(starts[idx])
            collapsed_ends.append(ends[idx])
    normalized = "".join(collapsed_chars).strip()
    left_trim = len("".join(collapsed_chars)) - len("".join(collapsed_chars).lstrip())
    right_trim = len("".join(collapsed_chars).rstrip())
    return normalized, collapsed_starts[left_trim:right_trim], collapsed_ends[left_trim:right_trim]


@lru_cache(maxsize=8192)
def _normalize(text: str) -> str:
    """Canonical comparison form shared by every grounding check."""
    return _normalize_with_offsets(text)[0]


def normalize_quote(text: str) -> str:
    """Public alias for the canonical quote normalization (used by metrics)."""
    return _normalize(text)


_OCR_DEHYPHEN_RE = re.compile(r"(?<=[a-z])-\s+(?=[a-z])")
_OCR_RN_RE = re.compile(r"rn")
_OCR_CHAR_FOLD = {
    "β": "b", "α": "a", "γ": "g", "δ": "d", "μ": "u",
    "1": "l", "i": "l", "|": "l", "0": "o", "5": "s",
}


@lru_cache(maxsize=4096)
def _ocr_normalize_with_offsets(text: str) -> tuple[str, tuple[int, ...], tuple[int, ...]]:
    """OCR-tolerant comparison form with source offsets (similarity only).

    It joins line-break hyphenation ("local- ized"), folds common OCR
    confusions and Greek letters, and keeps the span of every output character
    so a matching window can be mapped back to exact source text.
    """
    chars, starts, ends = _source_chars(text)
    stream = "".join(chars)
    stream, starts, ends = _transform(stream, starts, ends, _OCR_DEHYPHEN_RE, lambda m: ("", []))
    stream, starts, ends = _transform(stream, starts, ends, _OCR_RN_RE, lambda m: ("m", [m.start()]))

    folded_chars: list[str] = []
    folded_starts: list[int] = []
    folded_ends: list[int] = []
    for ch, start, end in zip(stream, starts, ends):
        folded_chars.append(_OCR_CHAR_FOLD.get(ch, ch))
        folded_starts.append(start)
        folded_ends.append(end)

    out_chars: list[str] = []
    out_starts: list[int] = []
    out_ends: list[int] = []
    for idx, ch in enumerate(folded_chars):
        if ch.isspace():
            if out_chars and out_chars[-1] == " ":
                out_ends[-1] = folded_ends[idx]
            else:
                out_chars.append(" ")
                out_starts.append(folded_starts[idx])
                out_ends.append(folded_ends[idx])
        else:
            out_chars.append(ch)
            out_starts.append(folded_starts[idx])
            out_ends.append(folded_ends[idx])
    raw = "".join(out_chars)
    normalized = raw.strip()
    left_trim = len(raw) - len(raw.lstrip())
    right_trim = len(raw.rstrip())
    return normalized, tuple(out_starts[left_trim:right_trim]), tuple(out_ends[left_trim:right_trim])


def _ocr_normalize(text: str) -> str:
    return _ocr_normalize_with_offsets(text)[0]


def _snap_ocr_quote(
    quote: str,
    chunks_by_id: dict[str, EvidenceChunk],
    *,
    source_file: str | None = None,
    min_ratio: float = 0.90,
) -> tuple[EvidenceChunk, str, float] | None:
    """Find the exact source span that best matches a quote from an OCR'd PDF.

    The returned text is always a raw substring of the chunk, so it remains
    literally verifiable. Guards: every number in the proposed quote must
    coincide exactly, and an ambiguous best match (two locations within 0.02
    similarity) is rejected.
    """
    q = _ocr_normalize(quote)
    if len(q) < 20:
        return None
    q_numbers = set(_NUM_TOKEN_RE.findall(_normalize(quote)))

    candidates: list[tuple[float, EvidenceChunk, str]] = []
    for chunk in chunks_by_id.values():
        if source_file and chunk.source_file != source_file:
            continue
        t, starts, ends = _ocr_normalize_with_offsets(chunk.text)
        if not t:
            continue
        matcher = difflib.SequenceMatcher(None, q, t, autojunk=False)
        block = matcher.find_longest_match(0, len(q), 0, len(t))
        if block.size < max(12, int(len(q) * 0.5)):
            continue
        window_start = max(0, block.b - block.a)
        window_end = min(len(t), window_start + len(q) + 20)
        window = t[window_start:window_end]
        ratio = difflib.SequenceMatcher(None, q, window, autojunk=False).ratio()
        if ratio < min_ratio:
            continue
        raw_start = starts[window_start]
        raw_end = ends[window_end - 1]
        raw = chunk.text[raw_start:raw_end].strip()
        if not raw:
            continue
        # Word-level guard: the differences must be character-level OCR noise,
        # not a different wording. Most of the proposed tokens must survive.
        quote_tokens = Counter(re.findall(r"[a-z0-9]+", q))
        raw_tokens = Counter(re.findall(r"[a-z0-9]+", _ocr_normalize(raw)))
        total_tokens = sum(quote_tokens.values())
        if total_tokens and sum((quote_tokens & raw_tokens).values()) / total_tokens < 0.9:
            continue
        if set(_NUM_TOKEN_RE.findall(_normalize(raw))) != q_numbers:
            continue  # a differing figure forbids the snap
        candidates.append((ratio, chunk, raw))

    if not candidates:
        return None
    candidates.sort(key=lambda item: -item[0])
    if len(candidates) > 1 and abs(candidates[0][0] - candidates[1][0]) < 0.02:
        return None  # ambiguous
    ratio, chunk, raw = candidates[0]
    return chunk, raw, ratio


_NUM_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?%?")


def _numeric_tokens(text: str, *, filter_incidental: bool = True) -> set[str]:
    """Statistically meaningful numbers in a claim.

    Decimals, percentages, and multi-digit counts (sample sizes) always count;
    small integers count only when attached to a statistical label (``p=0.01``,
    ``n=48``, ``OR 1.4``). This avoids downgrading a claim for an incidental
    number such as "type 4" while still requiring every reported statistic to
    appear in the cited text. On the evidence side no token is filtered: the
    question is only whether the claim's number appears anywhere in the quote.
    """
    normalized = _normalize(text)
    # Page/chunk/line references are locations, not statistics.
    normalized = re.sub(r"\b(?:pdf\s*)?p(?:age)?\.?\s*\d+(?:\s*[-,]\s*\d+)?(?:\s*c\d+)?", " ", normalized)
    normalized = re.sub(r"\bc\d+\b|\bl\d+(?:\s*-\s*l?\d+)?\b", " ", normalized)
    out: set[str] = set()
    for match in _NUM_TOKEN_RE.finditer(normalized):
        token = match.group(0)
        if not filter_incidental or "." in token or token.endswith("%"):
            out.add(token)
            continue
        try:
            value = float(token)
        except ValueError:
            continue
        prefix = normalized[max(0, match.start() - 8) : match.start()]
        if value >= 100 or re.search(r"(?:p|n|or|hr|rr|ci|auc|df)\s*[=<>:]?\s*$", prefix):
            out.add(token)
    return out


def _number_matches(token: str, available: set[str]) -> bool:
    """Match one claim number against evidence numbers, allowing rounding and %/fraction."""
    try:
        value = float(token.rstrip("%"))
    except ValueError:
        return True
    is_percent = token.endswith("%")
    decimals = len(token.rstrip("%").split(".")[1]) if "." in token else 0
    tolerance = 0.5 * (10 ** -decimals) + 1e-9
    for other in available:
        try:
            other_value = float(other.rstrip("%"))
        except ValueError:
            continue
        if abs(value - other_value) <= tolerance:
            return True
        if is_percent and abs(value - other_value * 100.0) <= tolerance:
            return True
        if not is_percent and other.endswith("%") and abs(value * 100.0 - other_value) <= tolerance:
            return True
    return False


def _missing_numbers(text: str, quotes: list[str]) -> list[str]:
    """Numbers asserted by a claim that no validated quote contains."""
    wanted = _numeric_tokens(text)
    available: set[str] = set()
    for quote in quotes:
        available |= _numeric_tokens(quote, filter_incidental=False)
    return sorted(token for token in wanted if not _number_matches(token, available))


_CONSTRUCT_TERMS = {
    "discrimination": ("c statistic", "c-statistic", "auc", "roc", "discrimination", "sensitivity", "specificity"),
    "reclassification": ("reclassification", "nri", "idi", "net reclassification"),
    "association": ("odds ratio", "hazard ratio", "relative risk", "correlation", "associated"),
    "calibration": ("calibration", "hosmer", "brier", "predicted risk"),
}


def _construct_conflict(claim_text: str, quote: str) -> str | None:
    """Detect when a quote measures a different statistical construct than the claim."""
    claim_low = _normalize(claim_text)
    quote_low = _normalize(quote)
    claim_groups = {group for group, terms in _CONSTRUCT_TERMS.items() if any(term in claim_low for term in terms)}
    quote_groups = {group for group, terms in _CONSTRUCT_TERMS.items() if any(term in quote_low for term in terms)}
    if not claim_groups or not quote_groups or (claim_groups & quote_groups):
        return None
    return (
        f"La cita mide {sorted(quote_groups)} pero la afirmación trata de {sorted(claim_groups)}; "
        "no es el mismo constructo."
    )


_SECTION_SYNONYMS = {
    "abstract": ("abstract",),
    "introduction": ("introduction",),
    "method": ("method", "materials and methods", "patients and methods"),
    "result": ("result",),
    "discussion": ("discussion",),
    "supplement": ("supplement", "appendix", "supporting"),
    "reference": ("reference",),
}


def _verified_section_label(chunk: EvidenceChunk, chunks_by_id: dict[str, EvidenceChunk]) -> str:
    """Return the section label only when the page text supports it.

    Section detection inherits headings across pages; a label that cannot be
    confirmed on the chunk's own page is omitted instead of being guessed.
    """
    section = (chunk.section or "").strip()
    if not section or section.lower() in {"unknown", "front matter"}:
        return ""
    key = section.lower()
    needles = next((values for prefix, values in _SECTION_SYNONYMS.items() if prefix in key), (key,))
    if chunk.page is not None:
        haystack = " ".join(
            other.text
            for other in chunks_by_id.values()
            if other.source_file == chunk.source_file and other.page == chunk.page
        ).lower()
    else:
        haystack = (chunk.text or "").lower()
    return section if any(needle in haystack for needle in needles) else ""


_AUTO_NOTE_RE = re.compile(
    r"\[(?:Downgraded|Adjusted|Consistencia|Compuesta|Grounding parcial|Se eliminaron cifras|"
    r"Cifras del claim sin cita validada|Cifras sin cita validada|El resumen del artículo no es evidencia|"
    r"Recuperación adaptativa|Degradada|Nota|Regla)[^\]]*\]"
    r"|\[(?:No verified citation|Pending support|Sub-claims pending|Numbers not cited|Abstract only|"
    r"Statistical guard|Contradicted):[^\]]*\]",
    re.IGNORECASE,
)


def _strip_uncited_numbers(rationale: str, missing: list[str]) -> str:
    """Remove sentences that use numbers no validated quote contains."""
    missing_set = set(missing)
    kept: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", rationale or ""):
        if _numeric_tokens(sentence, filter_incidental=False) & missing_set:
            continue
        kept.append(sentence)
    return " ".join(kept).strip()


def _substantive_rationale(rationale: str) -> str:
    """Remove every automatic bracketed note, keeping only substantive prose."""
    cleaned = _AUTO_NOTE_RE.sub(" ", rationale or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def finalize_verdict_rationale(entry, *, note_code: str = "", note_message: str = "") -> None:
    """Regenerate a rationale from substantive text plus at most one current note.

    Idempotent: running it twice produces the same text. It never leaves a note
    that contradicts the final verdict, and never returns an empty rationale.
    """
    citations = [c for c in (getattr(entry, "citations", None) or []) if getattr(c, "verified", False)]
    base = _substantive_rationale(getattr(entry, "rationale", ""))
    if not base:
        if citations:
            base = (
                f'Supported by {len(citations)} verified literal citation(s), e.g. '
                f'"{citations[0].evidence_quote[:140]}".'
            )
        else:
            base = "No verifiable evidence was found for this claim."
    note = f" [{note_code}: {note_message}]" if note_code and note_message else ""
    entry.rationale = (base + note).strip()


_TITLE_VERBS = {
    "is", "are", "was", "were", "has", "have", "had", "shows", "showed", "increased",
    "decreased", "associated", "predicted", "found", "observed", "compared", "remains",
}


def _source_not_evidence(chunk: EvidenceChunk, claim_text: str, quote: str = "") -> str | None:
    """Reject sources or quotes that describe the paper instead of reporting its results."""
    name = Path(chunk.source_file).stem.upper()
    claim_low = _normalize(claim_text)
    metadata_claim = any(k in claim_low for k in ("title", "doi", "readme", "metadata", "license", "author"))
    if name in {"README", "LICENSE", "DESCRIPTION"} and not metadata_claim:
        return "El README no es evidencia de un resultado del artículo."
    if chunk.source_type == "excel":
        first_line = (chunk.text or "").split("\n", 1)[0].lower()
        if not metadata_claim and any(k in first_line for k in ("summary", "readme", "description")):
            return "La hoja citada describe columnas; no contiene los resultados."
        if not re.search(r"\d", chunk.text or ""):
            return "La hoja citada no contiene valores numéricos."

    # A figure/table/document heading is not evidence of a result.
    stripped = (quote or "").strip()
    if stripped and chunk.source_type not in {"csv", "excel", "code", "r_doc"}:
        words = re.findall(r"[A-Za-z]+", stripped)
        first_line = next((line.strip() for line in (chunk.text or "").splitlines() if stripped in line), "")
        heading_like = bool(first_line) and len(first_line) <= 140 and not re.search(r"[.!?]\s*$", first_line)
        title_case = sum(1 for word in words if word[:1].isupper()) / max(len(words), 1)
        has_verb = any(word.lower() in _TITLE_VERBS for word in words)
        has_result = bool(re.search(r"\d+(?:\.\d+)?\s*%|p\s*[=<>]|±|\bCI\b|=", stripped))
        caption = bool(re.match(r"(?i)^(figure|fig\.?|table|appendix|supplementary)\b", first_line or stripped))
        result_claim = _asserts_result(claim_text) or any(
            k in claim_low for k in ("significant", "incidence", "increased", "decreased")
        )
        if heading_like and result_claim and not has_verb and not has_result and (title_case >= 0.6 or caption):
            return "La cita es un título/encabezado, no un resultado del artículo."
    return None


def _asserts_result(claim_text: str) -> bool:
    """True when a claim asserts a finding (not only a design or metadata fact)."""
    low = _normalize(claim_text)
    design_language = (
        "we used", "we performed", "we recruited", "study design", "aim of", "we aimed",
        "objective", "inclusion criteria", "participants were", "samples were collected",
        "was assessed", "were assessed", "assessed in", "was measured", "were measured",
        "was evaluated", "were evaluated",
    )
    if any(term in low for term in design_language) and not re.search(r"\d+\.\d+|\d+%|p\s*[=<>]", low):
        return False
    result_language = (
        "improve", "increas", "decreas", "elevat", "reduc", "associated", "association",
        "predict", "significant", "higher", "lower", "outcome", "survival", "accuracy",
        "sensitivity", "specificity", "correlat", "effect", "difference", "prevalence",
        "incidence", "mortality", "risk of",
        # Empirical assertions that are not "design" statements.
        "bind", "localiz", "express", "detect", "observ", "found", "measur", "frequency",
        "allele", "genotype", "activity", "concentration", "avidity", "affinity", "stain",
    )
    return any(term in low for term in result_language) or bool(
        re.search(r"\d+\.\d+|\d+%|p\s*[=<>]", low)
    )


def _expand_truncated_quote(quote: str, chunk: EvidenceChunk) -> str | None:
    """Extend a quote that starts/ends mid-word to the full sentence.

    Returns the original quote when it is already word-complete, the extended
    literal span when it can be extended inside the chunk, and ``None`` when the
    truncation cannot be repaired (the citation must be discarded).
    """
    q_norm = _normalize(quote)
    normalized, starts, ends = _normalize_with_offsets(chunk.text)
    position = normalized.find(q_norm)
    if position < 0:
        return None
    raw_start = starts[position]
    raw_end = ends[position + len(q_norm) - 1]
    text = chunk.text
    starts_mid_word = raw_start > 0 and text[raw_start - 1].isalnum() and text[raw_start].isalnum()
    ends_mid_word = raw_end < len(text) and text[raw_end - 1].isalnum() and text[raw_end].isalnum()
    ends_mid_number = (
        raw_end < len(text)
        and raw_end > 0
        and text[raw_end - 1].isdigit()
        and text[raw_end] in "0123456789."
    )
    dangling_end = bool(
        re.search(
            r"(?i)(?:\b(?:the|of|in|and|or|to|with|for|at|by|from|a|an|p|n|ci|sd|se)\s*|[=<>±(,]\s*)$",
            quote,
        )
    )
    if not starts_mid_word and not ends_mid_word and not ends_mid_number and not dangling_end:
        return quote
    left = raw_start
    while left > 0 and text[left - 1] not in ".!?\n":
        left -= 1
    right = raw_end
    while right < len(text):
        ch = text[right]
        if ch in ".!?\n":
            # A decimal point between digits is not a sentence boundary.
            if ch == "." and right + 1 < len(text) and text[right - 1].isdigit() and text[right + 1].isdigit():
                right += 1
                continue
            break
        right += 1
    if right < len(text) and text[right] in ".!?":
        right += 1
    expanded = text[left:right].strip()
    if not expanded or len(expanded) > 900:
        return None
    return expanded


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

    # A hypothesis or interpretation cannot be Verified just because the paper
    # asserts it: the quote must carry data-level support.
    speculative_claim = any(
        k in c_low
        for k in ("may ", "might ", "could ", "suggests", "suggest ", "possibly", "hypothes", "potential role", "functional role", "role in")
    )
    data_markers = (
        "p=", "p <", "p<", "odds ratio", "hazard ratio", "auc", "c statistic", "sensitivity",
        "specificity", "95% ci", "confidence interval", "n=", "n =", "table", "figure",
    )
    if speculative_claim and not any(marker in q_low for marker in data_markers):
        return "Overclaiming: speculative/interpretive claim cited without data-level support."
    return None


def verify_quote_in_chunk(quote: str, chunk: EvidenceChunk) -> bool:
    """Return True only if quote is a normalized literal substring of chunk.text."""
    q_norm = _normalize(quote)
    t_norm = _normalize(chunk.text)
    if not q_norm:
        return False
    return q_norm in t_norm


def _set_quote_offsets(citation: Citation, chunk: EvidenceChunk) -> None:
    """Record the exact source span of a verified quote for UI highlighting."""
    normalized, starts, ends = _normalize_with_offsets(chunk.text)
    q_norm = _normalize(citation.evidence_quote)
    if not q_norm:
        citation.quote_char_start = None
        citation.quote_char_end = None
        return
    pos = normalized.find(q_norm)
    if pos < 0:
        citation.quote_char_start = None
        citation.quote_char_end = None
        return
    citation.quote_char_start = starts[pos]
    citation.quote_char_end = ends[pos + len(q_norm) - 1]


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
        # Offsets prove the spans overlap; a shorter literal overlap is then
        # still safe. Without offset evidence keep the strict 32-char floor.
        offsets_overlap = (
            previous.char_end is not None
            and chunk.char_start is not None
            and chunk.char_start < previous.char_end
        )
        min_overlap = 8 if offsets_overlap else 32
        overlap = next(
            (n for n in range(max_overlap, min_overlap - 1, -1) if merged[-n:] == text[:n]),
            0,
        )
        if overlap:
            merged += text[overlap:]
        elif (
            previous.char_end is not None
            and chunk.char_start is not None
            and chunk.char_start in (previous.char_end, previous.char_end + 1)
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


def _multi_chunk_quote_match(
    quote: str,
    chunks_by_id: dict[str, EvidenceChunk],
    *,
    source_file: str | None = None,
    max_chunks: int = 4,
) -> tuple[EvidenceChunk, int, int] | None:
    """Locate a quote spread over adjacent chunks/pages of one source file.

    Chunks are concatenated in document order only when they are provably
    adjacent (same page with contiguous spans, or consecutive pages). Every
    character of the match therefore comes from indexed source text; nothing is
    interpolated. Ambiguous matches are rejected, as with single-chunk quotes.
    """
    q_norm = _normalize(quote)
    if not q_norm:
        return None
    by_file: dict[str, list[EvidenceChunk]] = {}
    for chunk in chunks_by_id.values():
        if source_file is not None and chunk.source_file != source_file:
            continue
        by_file.setdefault(chunk.source_file, []).append(chunk)

    matches: dict[tuple[str, int, int], tuple[int, EvidenceChunk]] = {}
    for file_name, chunks in by_file.items():
        ordered = sorted(
            chunks,
            key=lambda c: (c.page or 0, c.char_start if c.char_start is not None else 0, c.chunk_id),
        )
        for start in range(len(ordered)):
            parts: list[str] = []
            pages: list[int] = []
            for end in range(start, min(start + max_chunks, len(ordered))):
                chunk = ordered[end]
                if end > start:
                    previous = ordered[end - 1]
                    same_page = (
                        chunk.page == previous.page
                        and (
                            chunk.char_start is None
                            or previous.char_end is None
                            or chunk.char_start <= previous.char_end
                        )
                    )
                    next_page = (
                        chunk.page is not None
                        and previous.page is not None
                        and chunk.page == previous.page + 1
                    )
                    if not (same_page or next_page):
                        break
                parts.append(_normalize(chunk.text))
                pages.append(chunk.page or 0)
                joined = " ".join(parts)
                if q_norm not in joined and q_norm not in "".join(parts):
                    continue
                key = (file_name, pages[0], pages[-1])
                span = end - start
                if key not in matches or span < matches[key][0]:
                    prefix = q_norm[: min(24, len(q_norm))]
                    anchor = next(
                        (c for c in ordered[start : end + 1] if prefix in _normalize(c.text)),
                        ordered[start],
                    )
                    matches[key] = (span, anchor)
                break
    if len(matches) != 1:
        return None
    (file_name, first_page, last_page), (_, anchor) = next(iter(matches.items()))
    return anchor, first_page, last_page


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


def _ground_precision_citation(
    citation: Citation,
    paper_id: str,
    chunks_by_id: dict[str, EvidenceChunk],
) -> Citation | None:
    """Ground a citation attached to a finding, comparison, sample, cost, or recovery item.

    These records are created after the main claim-verification pass, so they
    need their own literal-only check. A non-literal quote is dropped rather
    than downgraded: the precision registers must never display an invented
    citation as verified.
    """
    claimed_source = citation.source_file
    claimed_page = citation.pdf_page
    claimed_line_start = citation.line_start
    chunk = chunks_by_id.get(citation.chunk_id)
    if chunk is None or not verify_quote_in_chunk(citation.evidence_quote, chunk):
        relocated = _relocate_exact_quote(citation.evidence_quote, "", chunks_by_id)
        if relocated is not None:
            chunk = relocated
            citation.chunk_id = relocated.chunk_id
        else:
            expanded = _reconstruct_ellipsized_quote(citation.evidence_quote, "", chunks_by_id)
            if expanded is not None:
                reconstructed, chunk = expanded
                citation.original_snippet = citation.evidence_quote
                citation.evidence_quote = reconstructed
            else:
                citation.verified = False
                citation.claim_relevant = False
                citation.claim_supported = False
                citation.claim_relation = "unlocated"
                citation.support_relation = "not_found"
                citation.evidence_state = "REJECTED"
                citation.lifecycle_state = "REJECTED"
                citation.validation_result = "missing_citation"
                citation.validation_history = _validation_history(
                    False,
                    False,
                    False,
                    "REJECTED",
                    "El fragmento citado no coincide literalmente con el chunk o página.",
                )
                return None

    norm_q = _normalize(citation.evidence_quote)
    citation.normalized_quote = norm_q
    citation.normalized_snippet = norm_q
    citation.original_snippet = citation.original_snippet or citation.evidence_quote
    citation.document_id = paper_id
    citation.content_hash = hashlib.sha256(citation.evidence_quote.encode("utf-8")).hexdigest()[:12]
    citation.evidence_id = "EV-" + hashlib.sha256(
        f"{paper_id}|{citation.chunk_id}|{norm_q}".encode("utf-8")
    ).hexdigest()[:10]
    citation.verified = True
    citation.text_exists = True
    _set_quote_offsets(citation, chunk)
    citation.source_correct = bool(not claimed_source or claimed_source == chunk.source_file)
    location_ok = True
    if claimed_page is not None and chunk.page is not None:
        location_ok = location_ok and claimed_page == chunk.page
    if claimed_line_start is not None and chunk.line_start is not None:
        location_ok = location_ok and chunk.line_start <= claimed_line_start <= (chunk.line_end or chunk.line_start)
    citation.location_correct = location_ok
    citation.source_file = chunk.source_file
    citation.pdf_page = chunk.page
    citation.printed_page = chunk.printed_page
    citation.printed_page_number = chunk.printed_page
    citation.line_start = chunk.line_start
    citation.line_end = chunk.line_end
    if chunk.source_type in {"csv", "excel"}:
        citation.figure_table = citation.figure_table or chunk.source_file.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        citation.table_name = citation.figure_table
    citation.claim_relevant = True
    citation.claim_supported = False
    citation.claim_relation = "supports"
    citation.support_relation = "direct_support"
    citation.evidence_state = "SUPPORTS_CLAIM"
    citation.lifecycle_state = "SUPPORTS_CLAIM"
    citation.validation_result = "located_relevant"
    citation.validation_history = _validation_history(location_ok, True, True, "SUPPORTS_CLAIM")
    if chunk.source_type == "pdf":
        citation.extraction_method = "pdf_pymupdf"
        citation.evidence_type = "pdf_text"
    elif chunk.source_type in {"csv", "excel"}:
        citation.extraction_method = "tabular_csv_excel"
        citation.evidence_type = "tabular_data"
    elif chunk.source_type in {"code", "r_doc"}:
        citation.extraction_method = "source_text"
        citation.evidence_type = "code"
    else:
        citation.extraction_method = "source_text"
        citation.evidence_type = "unknown"
    return citation


def verify_precision_citations(
    dossier: ReviewDossier,
    chunks_by_id: dict[str, EvidenceChunk],
) -> ReviewDossier:
    """Ground every citation attached to the precision layer and drop fabrications."""
    def _filter(citations: list[Citation]) -> list[Citation]:
        valid: list[Citation] = []
        seen: set[tuple[str, str]] = set()
        for citation in citations:
            # Work on a copy: precision-layer checks must never mutate the
            # claim evidence that may share this object.
            grounded = _ground_precision_citation(citation.model_copy(deep=True), dossier.paper_id, chunks_by_id)
            if grounded is None:
                continue
            key = (grounded.source_file, str(grounded.pdf_page), grounded.normalized_quote or "")
            if key in seen:
                continue
            seen.add(key)
            valid.append(grounded)
        return valid

    for finding in dossier.findings:
        finding.citations = _filter(finding.citations)
    for comparison in dossier.metric_comparisons:
        comparison.citations = _filter(comparison.citations)
    for investigation in dossier.sample_size_investigations:
        investigation.citations = _filter(investigation.citations)
    for item in dossier.economic_analysis:
        item.citations = _filter(item.citations)
    for recovery in dossier.evidence_recovery:
        recovery.candidate_citations = _filter(recovery.candidate_citations)
    return dossier


def ensure_subclaim_ids(check: ClaimCheck) -> None:
    """Give every sub-claim a stable, unique identifier.

    Existing non-empty unique IDs are preserved (stability across runs). Missing
    or duplicated IDs are derived from the normalized sub-claim text, so the
    same proposition keeps the same ID regardless of list order.
    """
    claim_id = check.claim_id or f"C{check.claim_number}"
    used: set[str] = set()
    for sub in check.subclaims or []:
        existing = (sub.subclaim_id or "").strip()
        if existing and existing not in used:
            used.add(existing)
            continue
        digest = hashlib.sha256(_normalize(sub.text).encode("utf-8")).hexdigest()[:6]
        candidate = f"{claim_id}-S{digest}"
        suffix = 2
        while candidate in used:
            candidate = f"{claim_id}-S{digest}-{suffix}"
            suffix += 1
        sub.subclaim_id = candidate
        used.add(candidate)


def stamp_citation_provenance(
    citation,
    chunk: EvidenceChunk,
    *,
    paper_id: str,
    claim_id: str,
    terminal: str = "SUPPORTS_CLAIM",
) -> None:
    """Fill the provenance fields the verifier writes for a recovered citation.

    Recovery finds a verbatim quote in an omitted chunk; stamping it with the
    same IDs and validation history keeps recovered evidence auditable and
    comparable with verifier-produced evidence.
    """
    norm_q = _normalize(citation.evidence_quote)
    citation.document_id = paper_id
    citation.claim_id = claim_id
    citation.normalized_quote = norm_q
    citation.original_snippet = citation.evidence_quote
    citation.normalized_snippet = norm_q
    citation.content_hash = hashlib.sha256(citation.evidence_quote.encode("utf-8")).hexdigest()[:12]
    citation.evidence_id = "EV-" + hashlib.sha256(
        f"{paper_id}|{chunk.chunk_id}|{norm_q}".encode("utf-8")
    ).hexdigest()[:10]
    if chunk.source_type == "pdf":
        citation.extraction_method = "pdf_pymupdf"
        citation.evidence_type = "pdf_text"
    elif chunk.source_type in {"csv", "excel"}:
        citation.extraction_method = "tabular_csv_excel"
        citation.evidence_type = "tabular_data"
    elif chunk.source_type in {"code", "r_doc"}:
        citation.extraction_method = "source_text"
        citation.evidence_type = "code"
    else:
        citation.extraction_method = "source_text"
        citation.evidence_type = "unknown"
    citation.validation_history = _validation_history(True, True, True, terminal)
    citation.lifecycle_state = terminal  # type: ignore[assignment]
    citation.evidence_state = "SUPPORTS_CLAIM" if terminal == "SUPPORTS_CLAIM" else citation.evidence_state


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
            claimed_chunk_id = cit.chunk_id
            relocated = False
            snapped = False
            page_span: tuple[int, int] | None = None
            if chunk is None or not verify_quote_in_chunk(cit.evidence_quote, chunk):
                relocated_chunk = _relocate_exact_quote(cit.evidence_quote, claim_text, chunks_by_id)
                if relocated_chunk is not None:
                    chunk = relocated_chunk
                    cit.chunk_id = relocated_chunk.chunk_id
                    relocated = cit.chunk_id != claimed_chunk_id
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
                        relocated = True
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

            if (
                chunk is not None
                and chunk.source_type == "pdf"
                and not verify_quote_in_chunk(cit.evidence_quote, chunk)
            ):
                # A genuine quote may span two context windows on one page or
                # cross a page boundary. Only provably adjacent chunks from the
                # same file are joined, and an ambiguous match is rejected.
                multi = _multi_chunk_quote_match(
                    cit.evidence_quote, chunks_by_id, source_file=chunk.source_file
                )
                if multi is not None:
                    anchor, first_page, last_page = multi
                    chunk = anchor
                    cit.chunk_id = anchor.chunk_id
                    if first_page != last_page:
                        page_span = (first_page, last_page)

            if chunk is None or not verify_quote_in_chunk(cit.evidence_quote, chunk):
                # Scanned PDFs garble characters ("local- ized", "13A4" for
                # βA4). Snap to the exact source span only when the match is
                # unambiguous and every figure coincides exactly.
                snapped_result = _snap_ocr_quote(
                    cit.evidence_quote,
                    chunks_by_id,
                    source_file=claimed_source or (chunk.source_file if chunk is not None else None),
                )
                if snapped_result is not None:
                    snapped_chunk, snapped_text, snap_ratio = snapped_result
                    cit.original_snippet = cit.evidence_quote
                    cit.evidence_quote = snapped_text
                    norm_q = _normalize(snapped_text)
                    cit.normalized_quote = norm_q
                    cit.normalized_snippet = norm_q
                    cit.content_hash = hashlib.sha256(snapped_text.encode("utf-8")).hexdigest()[:12]
                    cit.chunk_id = snapped_chunk.chunk_id
                    chunk = snapped_chunk
                    snapped = True
                    relocated = True
                    cit.match_type = "ocr_snapped"
                    cit.why_relevant = (
                        f"{cit.why_relevant or ''} [Ajustada al texto OCR de la fuente, similitud {snap_ratio:.2f}.]"
                    ).strip()
                    cit.evidence_id = "EV-" + hashlib.sha256(
                        f"{dossier.paper_id}|{cit.chunk_id}|{norm_q}".encode("utf-8")
                    ).hexdigest()[:10]

            loc_ok = chunk is not None
            txt_ok = bool(
                chunk is not None
                and (
                    verify_quote_in_chunk(cit.evidence_quote, chunk)
                    or (
                        chunk.source_type == "pdf"
                        and (
                            page_span is not None
                            or _page_quote_match(
                                cit.evidence_quote,
                                chunks_by_id,
                                source_file=chunk.source_file,
                                page=chunk.page,
                            ) is not None
                        )
                    )
                )
            )
            if txt_ok and verify_quote_in_chunk(cit.evidence_quote, chunk):
                expanded = _expand_truncated_quote(cit.evidence_quote, chunk)
                if expanded is None:
                    txt_ok = False
                elif expanded != cit.evidence_quote:
                    cit.original_snippet = cit.evidence_quote
                    cit.evidence_quote = expanded
                    norm_q = _normalize(expanded)
                    cit.normalized_quote = norm_q
                    cit.normalized_snippet = norm_q
                    cit.content_hash = hashlib.sha256(expanded.encode("utf-8")).hexdigest()[:12]
            cit.text_exists = txt_ok
            cit.source_correct = bool(
                chunk is not None
                and chunk.paper_id == dossier.paper_id
                and (claimed_source == chunk.source_file or relocated)
            )
            cit.source_relocated = relocated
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
                cit.location_section_verified = section_match
                page_ok = snapped or bool(
                    claimed_pdf_page is None
                    or claimed_pdf_page == chunk.page
                    or (page_span is not None and page_span[0] <= claimed_pdf_page <= page_span[1])
                )
                cit.location_correct = bool(
                    page_ok
                    and (claimed_printed_page is None or str(claimed_printed_page).strip() == str(chunk.printed_page or "").strip())
                    and (printed_match is None or chunk.printed_page is None or printed_match.group(1) == str(chunk.printed_page).strip())
                    and (
                        page_match is None
                        or int(page_match.group(1)) == chunk.page
                        or (page_span is not None and page_span[0] <= int(page_match.group(1)) <= page_span[1])
                    )
                )
                if not section_match:
                    cit.why_relevant = (
                        f"{cit.why_relevant + ' ' if cit.why_relevant else ''}"
                        f"[Ubicación: sección declarada '{declared_section}' no coincide con '{chunk.section}', "
                        "pero página/línea sí se verificaron.]"
                    )
                if cit.figure_table and cit.figure_table.casefold() not in {"not identified", "unknown"}:
                    target = re.sub(r"[^a-z0-9]+", "", cit.figure_table.casefold())
                    haystack = re.sub(r"[^a-z0-9]+", "", f"{chunk.source_file} {chunk.text}".casefold())
                    cit.location_correct = cit.location_correct and target in haystack
            elif chunk is not None:
                # File + fragment located: the declared line range is corrected
                # later from the literal quote, so it cannot invalidate a hit.
                cit.location_correct = True
                if chunk.source_type == "excel" and cit.sheet_or_cells:
                    sheet = cit.sheet_or_cells.split("!", 1)[0].strip()
                    if sheet:
                        cit.location_correct = sheet.casefold() in chunk.text.casefold()
            else:
                cit.location_correct = False
            if txt_ok and chunk is not None:
                rel_status = verify_quote_relevance(claim_text, cit.evidence_quote)
                cit.validation_result = rel_status
                cit.claim_relevant = rel_status == "located_relevant"
                c_toks = _content_tokens(claim_text)
                q_toks = _content_tokens(cit.evidence_quote)
                cit.retrieval_score = round(len(c_toks & q_toks) / max(len(c_toks), 1), 4) if c_toks else 1.0
                metadata_reason = _source_not_evidence(chunk, claim_text, cit.evidence_quote) or _construct_conflict(claim_text, cit.evidence_quote)
                if metadata_reason:
                    cit.verified = False
                    cit.claim_relation = "irrelevant"
                    cit.support_relation = "contextual"
                    cit.evidence_state = "REJECTED"
                    cit.lifecycle_state = "REJECTED"
                    cit.validation_history = _validation_history(True, True, False, "REJECTED", metadata_reason)
                    if cand_out is not None:
                        cand_out.append(EvidenceCandidate(
                            evidence_id=cit.evidence_id, chunk_id=cit.chunk_id, source_file=chunk.source_file,
                            location=cit.location, quote=cit.evidence_quote, retrieval_score=cit.retrieval_score or 0.0,
                            state="REJECTED", location_verified=True, text_verified=True, relevance_verified=False,
                            source_correct=cit.source_correct, location_correct=cit.location_correct, supports_claim=False,
                            rejection_reason=metadata_reason, lifecycle_state="REJECTED",
                            validation_history=_validation_history(True, True, False, "REJECTED", metadata_reason),
                        ))
                    continue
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
                cit.match_type = "literal"
                _set_quote_offsets(cit, chunk)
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
                    section_label = _verified_section_label(chunk, chunks_by_id)
                    section_suffix = f", {section_label}" if section_label else ""
                    if page_span is not None:
                        cit.location = f"PDF pp. {page_span[0]}-{page_span[1]}{printed}{section_suffix}"
                    else:
                        cit.location = f"PDF p. {chunk.page}{printed}{section_suffix}"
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
        ensure_subclaim_ids(check)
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
            # Single shared policy (decision.aggregate_claim_verdict): a composite
            # claim cannot stay Verified while a mandatory sub-claim is pending.
            policy_verdict, policy_status, policy_note = aggregate_claim_verdict(check)
            check.verdict = policy_verdict
            if policy_status != check.scientific_status:
                check.scientific_status = policy_status
            if policy_note:
                check.rationale = f"{check.rationale} {policy_note}"
            partial_subclaims = policy_status == "PARTIALLY_SUPPORTED"

        # Separate citation verification status from scientific verdict status (Phase 4)
        if raw_cit_count == 0:
            check.citation_verification_status = "none"
        elif len(valid_cits) == 0:
            check.citation_verification_status = "unverified"
        elif len(valid_cits) < len(check.citations):
            check.citation_verification_status = "partial"
        else:
            check.citation_verification_status = "verified"

        if check.citation_verification_status == "partial" and "grounding parcial" not in check.rationale.lower():
            check.rationale = (
                f"{check.rationale} [Grounding parcial: {len(valid_cits)}/{raw_cit_count} citas verificadas; "
                "el veredicto solo puede apoyarse en las que pasaron.]"
            )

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
        # Stage 4 (semantic support) is independent from stage 5 (claim verdict):
        # a citation supports a claim when it is literal, relevant and correctly
        # located, regardless of what the aggregate verdict later decides.
        citation_objects = [
            *valid_cits,
            *[citation for sub in check.subclaims for citation in (sub.citations or [])],
        ]
        for citation in {id(c): c for c in citation_objects}.values():
            citation.claim_supported = bool(
                citation.verified
                and citation.claim_relevant
                and citation.source_correct
                and citation.location_correct
            )
        # A sub-claim is Verified only when at least one of its citations
        # passed support, location, and relevance.
        for sub in check.subclaims:
            if sub.verdict == "Verified" and not any(c.claim_supported for c in (sub.citations or [])):
                sub.verdict = "Cannot be assessed"
                sub.rationale = (
                    f"{sub.rationale} [Degradada: ninguna cita de la subafirmación superó respaldo, ubicación y relevancia.]"
                )

        # Numbers asserted by the claim must appear in its validated quotes.
        claim_level_block = False
        main_quotes = [c.evidence_quote for c in valid_cits if c.verified]
        missing_claim_numbers = _missing_numbers(check.claim_text, main_quotes)
        missing_rationale_numbers = _missing_numbers(check.rationale or "", main_quotes)
        missing_main = sorted(set(missing_claim_numbers + missing_rationale_numbers))
        if missing_claim_numbers or (missing_rationale_numbers and not check.subclaims):
            claim_level_block = True
            if check.verdict == "Verified":
                check.verdict = "Cannot be assessed"
                check.scientific_status = "INSUFFICIENT_EVIDENCE"
                check.rationale = f"{check.rationale} [Cifras del claim sin cita validada: {', '.join(missing_main[:6])}.]"
        elif missing_rationale_numbers and check.subclaims:
            # A composite verdict is derived from its individually cited
            # subclaims. Do not let unsupported numbers in narrative rationale
            # overturn those checks; remove the numbers from the exported text.
            check.rationale = (
                "El veredicto global se deriva de las subafirmaciones evaluadas por separado; "
                "los detalles numéricos adicionales de la justificación original no quedaron respaldados."
            )
        for sub in check.subclaims:
            sub_quotes = [c.evidence_quote for c in (sub.citations or []) if c.verified]
            missing_sub = sorted(set(
                _missing_numbers(sub.text, sub_quotes)
                + _missing_numbers(sub.rationale or "", sub_quotes)
            ))
            if missing_sub and sub.verdict == "Verified":
                sub.verdict = "Cannot be assessed"
                sub.rationale = (
                    "La cita localizada no respalda todas las cifras de esta subafirmación; "
                    "se necesita una fuente que coincida con los valores declarados."
                )

        # The paper's own abstract is not evidence of its results. Design or
        # metadata claims are exempt: the cap targets asserted findings.
        abstract_only = False
        if valid_cits and _asserts_result(check.claim_text):
            cited_sections = {
                (chunks_by_id.get(c.chunk_id).section or "").lower() if chunks_by_id.get(c.chunk_id) else ""
                for c in valid_cits
            }
            abstract_only = bool(cited_sections and all("abstract" in section for section in cited_sections))
            if abstract_only:
                claim_level_block = True
                if check.verdict == "Verified":
                    check.verdict = "Cannot be assessed"
                    check.scientific_status = "INSUFFICIENT_EVIDENCE"
                    check.rationale = (
                        f"{check.rationale} [El resumen del artículo no es evidencia de sus resultados; "
                        "se requiere resultados, tablas, figuras o datos.]"
                    )

        # A sub-claim whose evidence fully supports it cannot stay Cannot.
        for sub in check.subclaims:
            sub_quotes = [c.evidence_quote for c in (sub.citations or []) if c.verified]
            missing_sub = (
                _missing_numbers(sub.text, sub_quotes)
                + _missing_numbers(sub.rationale or "", sub_quotes)
            )
            if (
                sub.verdict == "Cannot be assessed"
                and not missing_sub
                and any(c.claim_supported for c in (sub.citations or []))
            ):
                sub.verdict = "Verified"

        # Re-apply the single composite policy after sub-claim downgrades.
        if check.subclaims and not stat_guard_hit and not claim_level_block:
            policy_verdict, policy_status, policy_note = aggregate_claim_verdict(check)
            check.verdict = policy_verdict
            check.scientific_status = policy_status
            if policy_note:
                check.rationale = f"{check.rationale} {policy_note}"

        # A non-composite claim with fully supported evidence cannot stay
        # Cannot just because the model said so. Specific policies above
        # (statistical guard, missing numbers, abstract-only) still block it.
        if (
            not check.subclaims
            and check.verdict == "Cannot be assessed"
            and not stat_guard_hit
            and not claim_level_block
            and any(c.claim_supported for c in valid_cits)
        ):
            check.verdict = "Verified"
            check.scientific_status = "SUPPORTED"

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
        # Rationale figures must come from validated quotes; unsupported
        # sentences are removed and the removal is stated.
        missing_rationale = _missing_numbers(
            check.rationale,
            [citation.evidence_quote for citation in citation_objects if citation.verified],
        )
        if missing_rationale:
            check.rationale = _strip_uncited_numbers(check.rationale, missing_rationale)

        # One current note, derived from the FINAL verdict (never accumulated).
        note_code = note_message = ""
        if check.verdict == "Cannot be assessed":
            pending = [sub.verdict for sub in check.subclaims if sub.verdict != "Verified"]
            if missing_main:
                note_code, note_message = "Numbers not cited", f"{', '.join(missing_main[:4])} do not appear in validated quotes"
            elif abstract_only:
                note_code, note_message = "Abstract only", "the paper's own abstract is not evidence of its results"
            elif stat_guard_hit is not None:
                note_code, note_message = "Statistical guard", stat_guard_hit[1][:160]
            elif check.subclaims and pending:
                note_code, note_message = "Sub-claims pending", f"{len(check.subclaims) - len(pending)}/{len(check.subclaims)} verified"
            elif not valid_cits:
                note_code, note_message = "No verified citation", "no citation passed literal, location and relevance checks"
        elif check.verdict == "Contradicted":
            note_code, note_message = "Contradicted", "the cited evidence contradicts the claim"
        finalize_verdict_rationale(check, note_code=note_code, note_message=note_message)

        for sub in check.subclaims:
            sub_code = sub_message = ""
            if sub.verdict == "Cannot be assessed":
                if not sub.citations:
                    sub_code, sub_message = "No verified citation", "no citation passed grounding"
                else:
                    sub_code, sub_message = "Pending support", "citation did not pass all independent checks"
            finalize_verdict_rationale(sub, note_code=sub_code, note_message=sub_message)
        updated_checks.append(check)

    dossier.evidence_check = updated_checks
    # Presentation layer: a candidate whose quote matched literally is labeled
    # as such; model paraphrases keep match_type "none" and their rejection reason.
    for check in dossier.evidence_check:
        for candidate in check.candidate_evidences:
            if candidate.match_type == "none" and candidate.text_verified:
                candidate.match_type = "literal"
    # A paper with zero citations has an unknown grounding rate, not a perfect one.
    rate = (verified_citations / total_citations) if total_citations else None
    stats = {
        "total_citations": float(total_citations),
        "verified_citations": float(verified_citations),
        "grounding_rate": rate,
    }
    return dossier, stats

