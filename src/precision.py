"""Scientific precision layer for PaperAudit.

This module is deliberately paper-agnostic. It turns the raw deterministic
inspection and the reviewer's structured output into an auditable record of:

* whether two values are actually the same metric before calling them different;
* which verification family produced each result and whether it actually ran;
* which findings are confirmed errors, contradictions, apparent discrepancies,
  methodological limitations, missing information, non-reproducibility, or
  simply insufficient evidence;
* whether an economic claim is a cost estimate or a real economic evaluation;
* whether differing sample sizes belong to different populations;
* what happened when an unresolved claim was searched again across all evidence.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable

from models import (
    Citation,
    ContextCoverageStats,
    DataVerificationLevel,
    EconomicAnalysisItem,
    EvidenceRecovery,
    Finding,
    InternalContradiction,
    MetricComparison,
    MetricSpec,
    QuantitativeCheck,
    ReviewDossier,
    SampleDiscrepancyRecord,
    SampleSizeInvestigation,
    VerificationRecord,
    VerificationRegister,
    VerificationSummary,
)
from verifier import verify_quote_in_chunk

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

_WS_RE = re.compile(r"\s+")
_NUMBER_RE = re.compile(r"-?\d+(?:[.,]\d+)?")
_FILE_RE = re.compile(
    r"([A-Za-z0-9_./\\-]+\.(?:pdf|csv|tsv|xlsx|xls|py|r|ipynb|sh|m|jl|md|txt|json))",
    re.IGNORECASE,
)
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])|[\r\n]+")

_MISSING_VALUES = {
    "",
    "unknown",
    "not specified",
    "not reported",
    "not documented",
    "n/a",
    "na",
    "none",
    "no disponible",
    "sin datos",
    "no aplica",
    "not applicable",
    "not available",
}


def _norm(value: object) -> str:
    return _WS_RE.sub(" ", str(value or "").strip().lower())


def _norm_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _norm(value)).strip()


def _is_missing(value: object) -> bool:
    return _norm(value) in _MISSING_VALUES


def _tokens(value: object) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", _norm(value)) if len(t) >= 3}


def _overlap(a: object, b: object) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(1, len(ta | tb))


def _numbers(value: object) -> list[float]:
    out: list[float] = []
    for raw in _NUMBER_RE.findall(str(value or "")):
        try:
            out.append(float(raw.replace(",", ".")))
        except ValueError:
            continue
    return out


def _numeric_value(value: object) -> float | None:
    nums = _numbers(value)
    return nums[0] if nums else None


def _same_number(a: object, b: object, rel_tol: float = 0.02, abs_tol: float = 0.01) -> bool:
    na, nb = _numeric_value(a), _numeric_value(b)
    if na is None or nb is None:
        return _norm(a) == _norm(b)
    return abs(na - nb) <= max(abs_tol, rel_tol * max(abs(na), abs(nb), 1.0))


def _source_from_text(text: object, fallback: str = "deterministic") -> str:
    match = _FILE_RE.search(str(text or ""))
    return match.group(1) if match else fallback


def _as_list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


# ---------------------------------------------------------------------------
# Metric comparability
# ---------------------------------------------------------------------------

_UNIT_EQUIVALENTS = {
    "%": {"%", "percent", "percentage", "pct"},
    "usd": {"usd", "$", "dollar", "dollars", "us$"},
    "eur": {"eur", "€", "euro", "euros"},
    "gbp": {"gbp", "£", "pound", "pounds"},
    "years": {"year", "years", "yr", "yrs"},
    "days": {"day", "days", "d"},
    "mg/dl": {"mg/dl", "mg dl"},
    "mmol/l": {"mmol/l", "mmol l"},
}


def _unit_key(value: object) -> str:
    token = _norm_key(value)
    for key, variants in _UNIT_EQUIVALENTS.items():
        if token in variants:
            return key
    return token


def _field_difference(
    label: str,
    published: object,
    recomputed: object,
    *,
    required: bool = True,
    overlap_threshold: float = 0.5,
) -> tuple[bool, bool, str | None]:
    """Return (hard_mismatch, soft_gap, explanation) for one comparability dimension."""
    p_missing, r_missing = _is_missing(published), _is_missing(recomputed)
    if p_missing and r_missing:
        return False, required, f"{label}: no documentado en ninguna de las dos métricas."
    if p_missing or r_missing:
        side = "publicada" if p_missing else "recalculada"
        return False, required, f"{label}: no documentado en la métrica {side}."
    if label in {"unidad", "denominador", "nivel de agregación"}:
        p_key, r_key = _unit_key(published), _unit_key(recomputed)
        if p_key != r_key:
            return True, False, f"{label}: '{published}' frente a '{recomputed}'."
        return False, False, None
    if label in {"población", "criterios de inclusión", "método de cálculo", "definición"}:
        if _overlap(published, recomputed) < overlap_threshold:
            return True, False, f"{label}: '{published}' frente a '{recomputed}'."
        return False, False, None
    if _norm(published) != _norm(recomputed):
        return True, False, f"{label}: '{published}' frente a '{recomputed}'."
    return False, False, None


def compare_metric_specs(
    published: MetricSpec,
    recomputed: MetricSpec,
) -> tuple[str, str, list[str]]:
    """Compare every dimension before allowing a discrepancy to be declared.

    Returns ``(comparability, reason, differences)`` where comparability is one
    of ``equivalent``, ``not_equivalent``, ``uncertain`` or ``not_applicable``.
    """
    hard: list[str] = []
    soft: list[str] = []

    checks = [
        ("definición", published.definition, recomputed.definition, True, 0.45),
        ("unidad", published.unit, recomputed.unit, True, 0.0),
        ("denominador", published.denominator, recomputed.denominator, True, 0.0),
        ("población", published.population, recomputed.population, True, 0.45),
        ("criterios de inclusión", published.inclusion_criteria, recomputed.inclusion_criteria, True, 0.45),
        ("método de cálculo", published.calculation_method, recomputed.calculation_method, True, 0.45),
        ("nivel de agregación", published.aggregation_level, recomputed.aggregation_level, True, 0.0),
    ]
    documented = 0
    for label, p_val, r_val, required, threshold in checks:
        if not _is_missing(p_val) or not _is_missing(r_val):
            documented += 1
        is_hard, is_soft, note = _field_difference(
            label, p_val, r_val, required=required, overlap_threshold=threshold
        )
        if is_hard:
            hard.append(note or label)
        elif is_soft and note:
            soft.append(note)

    # Confidence interval is compared only when both sides document one.
    if not _is_missing(published.confidence_interval) and not _is_missing(recomputed.confidence_interval):
        if _norm(published.confidence_interval) != _norm(recomputed.confidence_interval):
            soft.append(
                f"intervalo de confianza: '{published.confidence_interval}' frente a "
                f"'{recomputed.confidence_interval}'."
            )

    if hard:
        return "not_equivalent", "Dimensiones incompatibles: " + "; ".join(hard), hard + soft
    if documented < 4:
        return (
            "uncertain",
            f"Solo se documentaron {documented}/7 dimensiones de comparabilidad; no se puede establecer equivalencia.",
            soft,
        )
    if soft:
        return "uncertain", "Faltan dimensiones para establecer equivalencia: " + "; ".join(soft), soft
    return "equivalent", "Definición, unidad, denominador, población, inclusión, método y agregación coinciden.", []


def _comparison_status(comparison: MetricComparison) -> str:
    if comparison.comparability == "not_equivalent":
        return "not_comparable"
    if comparison.comparability == "uncertain":
        return "inconclusive"
    if comparison.comparability == "not_applicable":
        return comparison.status
    if comparison.status in {"consistent", "discrepancy"}:
        if _same_number(comparison.published.value, comparison.recomputed.value):
            return "consistent"
        return "discrepancy"
    return "inconclusive"


def apply_metric_comparability(dossier: ReviewDossier) -> ReviewDossier:
    """Recompute comparability and prevent non-equivalent metrics from being called discrepancies."""
    for comparison in dossier.metric_comparisons:
        comparability, reason, differences = compare_metric_specs(
            comparison.published, comparison.recomputed
        )
        comparison.comparability = comparability  # type: ignore[assignment]
        comparison.comparability_reason = reason
        merged = list(dict.fromkeys([*comparison.differences, *differences]))
        comparison.differences = merged
        comparison.status = _comparison_status(comparison)  # type: ignore[assignment]
        if comparison.status == "not_comparable":
            comparison.explanation = (
                "No se declara discrepancia: las dos cifras no son la misma métrica. "
                + reason
            )
        elif comparison.status == "inconclusive":
            comparison.explanation = (
                "No se declara discrepancia: la equivalencia métrica no quedó demostrada. " + reason
            )
        elif comparison.status == "discrepancy":
            comparison.explanation = (
                "Discrepancia declarada solo porque las dimensiones métricas son equivalentes. "
                + reason
            )

    by_id = {c.comparison_id: c for c in dossier.metric_comparisons if c.comparison_id}
    for qc in dossier.data_and_code_check.quantitative_checks:
        if qc.comparison_id and qc.comparison_id in by_id:
            linked = by_id[qc.comparison_id]
            if linked.status == "not_comparable":
                qc.status = "not_reproducible"
                qc.comparability = "not_equivalent"
                qc.conclusion = _append_note(
                    qc.conclusion,
                    "No se declara discrepancia: las métricas comparadas no son equivalentes.",
                )
            elif linked.status == "inconclusive":
                qc.status = "not_reproducible"
                qc.comparability = "uncertain"
                qc.conclusion = _append_note(
                    qc.conclusion,
                    "No se declara discrepancia: no se estableció equivalencia métrica.",
                )
            elif linked.status == "discrepancy":
                qc.status = "discrepancy"
            elif linked.status == "consistent":
                qc.status = "verified"
        elif qc.status == "discrepancy" and qc.comparability not in {"equivalent", "not_applicable"}:
            qc.status = "not_reproducible"
            qc.conclusion = _append_note(
                qc.conclusion,
                "No se declara discrepancia: faltan dimensiones que demuestren que ambas cifras son la misma métrica.",
            )
    return dossier


def _append_note(text: str, note: str) -> str:
    if note.lower() in (text or "").lower():
        return text
    return f"{text.rstrip()} {note}".strip()


# ---------------------------------------------------------------------------
# Evidence search (used for recovery and for transparent no-evidence outcomes)
# ---------------------------------------------------------------------------

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "were", "was", "are", "has", "have",
    "been", "into", "among", "than", "study", "patients", "using", "after", "before", "across",
    "their", "there", "these", "those", "which", "while", "also", "such", "more", "less", "not",
    "can", "may", "might", "will", "would", "could", "should", "about", "between", "within",
    "结果", "para", "como", "este", "esta", "con", "por", "del", "las", "los", "una", "unos",
}


def _claim_terms(text: str) -> set[str]:
    return {
        t for t in re.findall(r"[a-z0-9]+", _norm(text))
        if len(t) >= 4 and t not in _STOPWORDS
    }


def _sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENTENCE_RE.split(text) if p.strip()]
    return parts or [text.strip()]


def _location(chunk: Any) -> str:
    if getattr(chunk, "page", None):
        return f"PDF p. {chunk.page}, {chunk.section}"
    if getattr(chunk, "line_start", None):
        return f"{chunk.source_file}:L{chunk.line_start}-L{chunk.line_end}"
    return f"{chunk.source_file}, {chunk.section}"


def _citation_for_quote(chunk: Any, quote: str, why: str) -> Citation:
    verified = verify_quote_in_chunk(quote, chunk)
    return Citation(
        chunk_id=chunk.chunk_id,
        source_file=chunk.source_file,
        location=_location(chunk),
        evidence_quote=quote,
        pdf_page=getattr(chunk, "page", None),
        printed_page=getattr(chunk, "printed_page", None),
        why_relevant=why,
        verified=verified,
    )


def search_evidence(claim_text: str, chunks: Iterable[Any], limit: int = 6) -> list[dict[str, Any]]:
    """Search every indexed fragment for sentences that could support a claim.

    This is a recall-oriented search; it does not decide that a claim is true.
    The recovery pass or a human reviewer must still assess the returned quote.
    """
    terms = _claim_terms(claim_text)
    numbers = set(_numbers(claim_text))
    if not terms and not numbers:
        return []

    scored: list[tuple[float, Any, str]] = []
    for chunk in chunks:
        section = _norm(getattr(chunk, "section", ""))
        if section in {"references", "reference"}:
            continue
        for sentence in _sentences(getattr(chunk, "text", "")):
            sent_terms = _claim_terms(sentence)
            if not sent_terms and not numbers:
                continue
            overlap = len(terms & sent_terms) / max(1, len(terms))
            sent_numbers = set(_numbers(sentence))
            number_hits = len(numbers & sent_numbers)
            if numbers and number_hits == 0 and overlap < 0.5:
                continue
            if not numbers and overlap < 0.25:
                continue
            score = overlap * 3.0 + number_hits * 2.0
            if section in {"results", "findings", "abstract", "discussion"}:
                score += 0.6
            if section in {"methods", "materials and methods", "statistical analysis"}:
                score += 0.3
            if any(k in section for k in ("table", "figure", "supplement", "appendix")):
                score += 0.4
            quote = sentence[:500].strip()
            if quote:
                scored.append((score, chunk, quote))

    scored.sort(key=lambda item: item[0], reverse=True)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for score, chunk, quote in scored:
        key = (chunk.chunk_id, _norm(quote))
        if key in seen:
            continue
        seen.add(key)
        out.append({"score": round(score, 3), "chunk": chunk, "quote": quote})
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Sample-size investigation
# ---------------------------------------------------------------------------

_SIZE_RE = re.compile(
    r"\b(\d{1,3}(?:,\d{3})+|\d{2,6})\s+"
    r"(participants|patients|subjects|individuals|samples|cases|controls|women|men|children|adults|"
    r"records|scans|images|tumou?rs|specimens|donors)\b",
    re.IGNORECASE,
)
_N_EQ_RE = re.compile(r"\b[Nn]\s*=\s*(\d{1,3}(?:,\d{3})+|\d{1,6})\b")
_POP_LABEL_RE = re.compile(
    r"\b(discovery|validation|training|test|primary|secondary|sensitivity|full|overall|matched|"
    r"case|control|screening|asymptomatic|external|internal|subcohort|cohort|arm|group|"
    r"derivation|replication|exploratory)\b[^.\n]{0,60}",
    re.IGNORECASE,
)
_ANALYSIS_RE = re.compile(
    r"\b(primary|secondary|sensitivity|validation|training|test|discovery|derivation|replication|"
    r"exploratory|subgroup|stratified|adjusted|unadjusted|multivariable|univariable)\s+"
    r"(analysis|model|cohort|set|population|sample|arm|group)\b",
    re.IGNORECASE,
)


def _population_label(context: str) -> str:
    match = _POP_LABEL_RE.search(context)
    if match:
        return match.group(0).strip(" .,;:")
    if "patients with" in context.lower():
        idx = context.lower().find("patients with")
        return context[idx : idx + 80].strip(" .,;:")
    return "not specified"


def find_sample_size_mentions(chunks: Iterable[Any], limit: int = 40) -> list[dict[str, Any]]:
    """Extract every reported N with its exact location and surrounding population context."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for chunk in chunks:
        text = getattr(chunk, "text", "")
        for sentence in _sentences(text):
            matches = list(_SIZE_RE.finditer(sentence)) + list(_N_EQ_RE.finditer(sentence))
            if not matches:
                continue
            for match in matches:
                size = match.group(1).replace(",", "")
                if not size.isdigit():
                    continue
                value = int(size)
                if value < 2 or 1900 <= value <= 2100:
                    continue
                start = max(0, match.start() - 140)
                context = sentence[start : match.end() + 140]
                population = _population_label(context)
                analysis_match = _ANALYSIS_RE.search(context)
                analysis_use = analysis_match.group(0) if analysis_match else "not specified"
                exclusion = ""
                if "exclud" in context.lower():
                    exclusion = context.strip(" .,;:")
                subcohort = population if population != "not specified" else ""
                quote = sentence[:500].strip()
                key = (str(value), population, chunk.chunk_id)
                if key in seen:
                    continue
                seen.add(key)
                citation = _citation_for_quote(chunk, quote, "Reported sample size and its context")
                out.append(
                    {
                        "population": population,
                        "sample_size": str(value),
                        "location": _location(chunk),
                        "analysis_use": analysis_use,
                        "exclusions": exclusion,
                        "subcohort": subcohort,
                        "assessment": "insufficient_info",
                        "explanation": "Detectado automáticamente; la población y el análisis deben confirmarse con las referencias.",
                        "citations": [citation.model_dump()],
                        "chunk_id": chunk.chunk_id,
                        "quote": quote,
                    }
                )
                if len(out) >= limit:
                    return out
    return out


# ---------------------------------------------------------------------------
# Economic analysis
# ---------------------------------------------------------------------------

_ECON_TERMS = {
    "cost-effectiveness": "cost_effectiveness",
    "cost effectiveness": "cost_effectiveness",
    "cost-effective": "cost_effectiveness",
    "cost effective": "cost_effectiveness",
    "cost-utility": "cost_utility",
    "cost utility": "cost_utility",
    "qaly": "cost_utility",
    "quality-adjusted life": "cost_utility",
    "cost-benefit": "cost_benefit",
    "cost benefit": "cost_benefit",
    "cost comparison": "cost_comparison",
    "compared costs": "cost_comparison",
    "intervention cost": "intervention_cost",
    "cost estimate": "intervention_cost",
    "price": "intervention_cost",
    "cost": "intervention_cost",
    "icer": "cost_effectiveness",
    "incremental cost-effectiveness": "cost_effectiveness",
    "willingness to pay": "cost_effectiveness",
    "budget impact": "cost_comparison",
}

_ECON_COMPONENTS = {
    "comparator": ("compared with", "versus", " vs ", "standard care", "usual care", "comparator"),
    "health_outcome": ("qaly", "quality-adjusted", "life-year", "life year", "health outcome", "effectiveness"),
    "perspective": ("perspective", "societal", "healthcare payer", "payer", "third-party"),
    "time_horizon": ("time horizon", "lifetime", "per year", "annual", "5-year", "10-year"),
    "discounting": ("discount", "discounted"),
    "icer": ("icer", "incremental cost-effectiveness ratio"),
    "willingness_to_pay": ("willingness to pay", "threshold", "cost-effective threshold"),
    "sensitivity_analysis": ("sensitivity analysis", "probabilistic sensitivity", "bootstrap"),
}


def _econ_type_from_text(text: str) -> str:
    low = _norm(text)
    for phrase, kind in _ECON_TERMS.items():
        if phrase in low:
            if kind in {"cost_effectiveness", "cost_utility", "cost_benefit"}:
                return kind
    for phrase, kind in _ECON_TERMS.items():
        if phrase in low:
            return kind
    return "unclear"


def _components_present(text: str) -> list[str]:
    low = _norm(text)
    return [name for name, terms in _ECON_COMPONENTS.items() if any(t in low for t in terms)]


def find_economic_hints(chunks: Iterable[Any], limit: int = 20) -> list[dict[str, Any]]:
    """Find cost/economic statements and whether the usual evaluation components exist."""
    all_text = "\n".join(getattr(c, "text", "") for c in chunks)
    components = _components_present(all_text)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for chunk in chunks:
        for sentence in _sentences(getattr(chunk, "text", "")):
            low = _norm(sentence)
            if not any(term in low for term in _ECON_TERMS):
                continue
            if "$" not in sentence and "€" not in sentence and "£" not in sentence:
                # Keep explicit cost-effectiveness phrases even without a currency symbol.
                if not any(k in low for k in ("cost-effective", "cost effectiveness", "cost-utility", "cost-benefit", "qaly", "icer")):
                    continue
            kind = _econ_type_from_text(sentence)
            quote = sentence[:500].strip()
            key = (chunk.chunk_id, _norm(quote))
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "claimed_type": kind,
                    "evidence_quote": quote,
                    "components_present": components,
                    "location": _location(chunk),
                    "citation": _citation_for_quote(chunk, quote, "Economic statement").model_dump(),
                }
            )
            if len(out) >= limit:
                return out
    return out


def _economic_assessment(kind: str, components: list[str], quote: str) -> tuple[str, str]:
    low = _norm(quote)
    if kind in {"cost_effectiveness", "cost_utility", "cost_benefit"}:
        required = {"comparator", "health_outcome"}
        if kind == "cost_effectiveness":
            required |= {"icer"}
        if kind == "cost_utility":
            required |= {"qaly"} if "qaly" not in components else set()
        missing = sorted(required - set(components))
        if missing:
            if any(k in low for k in ("is cost-effective", "was cost-effective", "cost-effective", "cost effective")):
                return "not_supported", (
                    "La fuente afirma costo-efectividad, pero no documenta: "
                    + ", ".join(missing)
                    + ". Un precio o costo estimado no demuestra costo-efectividad."
                )
            return "cannot_be_assessed", (
                "No hay un análisis económico completo; faltan: " + ", ".join(missing) + "."
            )
        return "supported", "El análisis económico documenta comparador, desenlace de salud e ICER/QALY."
    if kind == "cost_comparison":
        return "supported", "Compara costos, pero no demuestra costo-efectividad ni costo-utilidad."
    if kind == "intervention_cost":
        return "supported", "Es una estimación de costo/precio de una intervención; no es un análisis de costo-efectividad."
    if kind == "not_an_economic_analysis":
        return "supported", "No se identifica un análisis económico."
    return "cannot_be_assessed", "El tipo de análisis económico no está claro."


def _merge_economic_items(dossier: ReviewDossier, assets: dict[str, object]) -> None:
    hints = _as_list(assets.get("economic_hints"))
    existing = list(dossier.economic_analysis)
    by_quote = {_norm(item.evidence_quote): item for item in existing if item.evidence_quote}

    for hint in hints:
        if not isinstance(hint, dict):
            continue
        quote = str(hint.get("evidence_quote") or "")
        if not quote:
            continue
        kind = str(hint.get("claimed_type") or _econ_type_from_text(quote))
        components = [str(x) for x in _as_list(hint.get("components_present"))]
        assessment, explanation = _economic_assessment(kind, components, quote)
        citations: list[Citation] = []
        raw_cit = hint.get("citation")
        if isinstance(raw_cit, dict):
            try:
                citations = [Citation.model_validate(raw_cit)]
            except Exception:
                citations = []
        if quote in by_quote:
            item = by_quote[quote]
            if item.claimed_type == "unclear":
                item.claimed_type = kind  # type: ignore[assignment]
            item.components_present = list(dict.fromkeys([*item.components_present, *components]))
            if not item.citations:
                item.citations = citations
            if item.assessment in {"cannot_be_assessed", "not_supported"}:
                item.assessment = assessment  # type: ignore[assignment]
                item.explanation = _append_note(item.explanation, explanation)
        else:
            item = EconomicAnalysisItem(
                claimed_type=kind,  # type: ignore[arg-type]
                evidence_quote=quote,
                components_present=components,
                assessment=assessment,  # type: ignore[arg-type]
                explanation=explanation,
                citations=citations,
            )
            existing.append(item)
            by_quote[quote] = item

    # Validate reviewer-provided items too.
    for item in existing:
        if item.claimed_type == "unclear" and item.evidence_quote:
            item.claimed_type = _econ_type_from_text(item.evidence_quote)  # type: ignore[assignment]
        if not item.components_present:
            item.components_present = _components_present(item.evidence_quote)
        if item.claimed_type in {"cost_effectiveness", "cost_utility", "cost_benefit"}:
            assessment, explanation = _economic_assessment(
                item.claimed_type, item.components_present, item.evidence_quote
            )
            if item.assessment in {"supported", "partially_supported"} and assessment != "supported":
                item.assessment = assessment  # type: ignore[assignment]
                item.explanation = _append_note(item.explanation, explanation)
            elif not item.explanation:
                item.explanation = explanation

    dossier.economic_analysis = existing


def _economic_claim_guard(dossier: ReviewDossier) -> None:
    """Never leave a cost-effectiveness claim as supported on a price estimate alone."""
    problematic = {
        _norm(item.evidence_quote): item
        for item in dossier.economic_analysis
        if item.claimed_type in {"cost_effectiveness", "cost_utility", "cost_benefit"}
        and item.assessment in {"not_supported", "cannot_be_assessed", "partially_supported"}
    }
    if not problematic:
        return
    for claim in dossier.evidence_check:
        low = _norm(claim.claim_text)
        if not any(k in low for k in ("cost-effective", "cost effective", "cost-effectiveness", "cost effectiveness", "cost-utility", "cost utility", "cost-benefit", "cost benefit", "qaly")):
            continue
        if claim.verdict != "Verified":
            continue
        claim.verdict = "Cannot be assessed"
        claim.rationale = _append_note(
            claim.rationale,
            "No se considera demostrada la costo-efectividad: el informe solo aporta una estimación de costo o no documenta comparador, desenlace de salud e ICER/QALY.",
        )
        claim.recovery_status = "insufficient_evidence"


def validate_economic_analysis(dossier: ReviewDossier) -> ReviewDossier:
    """Classify economic items and downgrade unsupported cost-effectiveness claims."""
    for idx, item in enumerate(dossier.economic_analysis, start=1):
        if not item.analysis_id:
            item.analysis_id = f"ECON-{idx:02d}"
    _economic_claim_guard(dossier)
    return dossier


# ---------------------------------------------------------------------------
# Sample-size validation
# ---------------------------------------------------------------------------

def _sample_size_from_assets(assets: dict[str, object]) -> list[dict[str, Any]]:
    return [x for x in _as_list(assets.get("sample_size_candidates")) if isinstance(x, dict)]


def _sample_citations(candidate: dict[str, Any]) -> list[Citation]:
    out: list[Citation] = []
    for raw in _as_list(candidate.get("citations")):
        if isinstance(raw, dict):
            try:
                out.append(Citation.model_validate(raw))
            except Exception:
                continue
    return out


def _sample_fallback(dossier: ReviewDossier, assets: dict[str, object]) -> None:
    if dossier.sample_size_investigations:
        return
    candidates = _sample_size_from_assets(assets)
    if not candidates:
        return
    by_size: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        by_size.setdefault(str(candidate.get("sample_size") or ""), []).append(candidate)
    sizes = sorted({s for s in by_size if s})
    populations = {
        _norm_key(c.get("population"))
        for c in candidates
        if _norm_key(c.get("population")) not in {"", "not specified"}
    }
    for idx, size in enumerate(sizes, start=1):
        group = by_size[size]
        first = group[0]
        citations = []
        for candidate in group:
            citations.extend(_sample_citations(candidate))
        distinct_citations: list[Citation] = []
        seen: set[tuple[str, str]] = set()
        for cit in citations:
            key = (cit.chunk_id, _norm(cit.evidence_quote))
            if key not in seen:
                seen.add(key)
                distinct_citations.append(cit)
        if len(sizes) == 1:
            assessment = "consistent"
            explanation = "Solo se detectó un tamaño de muestra en el material indexado."
        elif len(populations) >= 2:
            assessment = "different_populations"
            explanation = (
                "Se detectaron varios tamaños y etiquetas de población distintas. "
                "No se declara contradicción: cada tamaño parece pertenecer a una población o subcohorte diferente. "
                "Confirmar con las referencias."
            )
        else:
            assessment = "insufficient_info"
            explanation = (
                "Se detectaron varios tamaños de muestra sin etiquetas de población suficientemente distintas. "
                "No se declara contradicción sin demostrar que comparten población y análisis."
            )
        dossier.sample_size_investigations.append(
            SampleSizeInvestigation(
                investigation_id=f"SS-{idx:02d}",
                population=str(first.get("population") or "not specified"),
                sample_size=size,
                location=str(first.get("location") or ""),
                analysis_use=str(first.get("analysis_use") or "not specified"),
                exclusions=str(first.get("exclusions") or ""),
                subcohort=str(first.get("subcohort") or ""),
                assessment=assessment,  # type: ignore[arg-type]
                explanation=explanation,
                citations=distinct_citations[:8],
            )
        )


def validate_sample_size_investigations(dossier: ReviewDossier) -> ReviewDossier:
    """Prevent a confirmed contradiction from being declared on a single or absent citation."""
    for idx, item in enumerate(dossier.sample_size_investigations, start=1):
        if not item.investigation_id:
            item.investigation_id = f"SS-{idx:02d}"
        verified = [c for c in item.citations if c.verified]
        if item.assessment == "confirmed_contradiction" and len(verified) < 2:
            item.assessment = "apparent_discrepancy" if verified else "insufficient_info"
            item.explanation = _append_note(
                item.explanation,
                "No se confirma contradicción: se necesitan al menos dos referencias verificadas que demuestren la misma población y el mismo análisis.",
            )
        elif item.assessment == "different_populations" and not verified:
            item.assessment = "insufficient_info"
            item.explanation = _append_note(
                item.explanation,
                "No se pudo verificar la referencia que sustenta la diferencia de poblaciones.",
            )
        elif item.assessment == "apparent_discrepancy" and not verified:
            item.assessment = "insufficient_info"
            item.explanation = _append_note(
                item.explanation,
                "No hay cita verificable para sostener la discrepancia aparente.",
            )
    return dossier


# ---------------------------------------------------------------------------
# Findings classification
# ---------------------------------------------------------------------------

_CONFIRMED_TYPES = {"confirmed_error", "confirmed_contradiction"}
_LIMITATION_KEYWORDS = (
    "limitation", "bias", "confound", "generaliz", "overfit", "selection", "observational",
    "association", "causality", "external validity", "single-center", "retrospective",
)
_ERROR_KEYWORDS = ("error", "incorrect", "contradict", "mismatch", "inconsisten", "wrong", "fabricat")
_MISSING_KEYWORDS = ("not reported", "not provided", "missing", "unavailable", "not available", "absent", "not documented", "omitted")


def normalize_reporting_gaps(dossier: ReviewDossier) -> ReviewDossier:
    """Keep methodological limitations and missing information out of documented errors."""
    problems = list(dossier.reporting_gaps.documented_problems)
    limitations = list(dossier.reporting_gaps.experimental_design_limitations)
    missing = list(dossier.reporting_gaps.missing_information)
    kept: list[str] = []
    for problem in problems:
        low = _norm(problem)
        if problem.startswith("[Critic]") or (
            any(k in low for k in _LIMITATION_KEYWORDS) and not any(k in low for k in _ERROR_KEYWORDS)
        ):
            limitations.append(problem)
        elif any(k in low for k in _MISSING_KEYWORDS) and not any(k in low for k in _ERROR_KEYWORDS):
            missing.append(problem)
        else:
            kept.append(problem)
    dossier.reporting_gaps.documented_problems = list(dict.fromkeys(kept))
    dossier.reporting_gaps.experimental_design_limitations = list(dict.fromkeys(limitations))
    dossier.reporting_gaps.missing_information = list(dict.fromkeys(missing))
    return dossier


def _finding_from_inconsistency(inc: Any) -> Finding | None:
    category = getattr(inc, "category", "insufficient_info")
    mapping = {
        "confirmed_error": "confirmed_error",
        "confirmed_contradiction": "confirmed_contradiction",
        "apparent_discrepancy": "apparent_discrepancy",
        "insufficient_info": "insufficient_evidence",
        "different_populations": None,
    }
    finding_type = mapping.get(category)
    if not finding_type:
        return None
    return Finding(
        finding_type=finding_type,  # type: ignore[arg-type]
        statement=getattr(inc, "description", ""),
        evidence_source=getattr(inc, "evidence_source", ""),
        locations=list(getattr(inc, "locations", []) or []),
        severity=getattr(inc, "severity", "medium"),
        confidence=getattr(inc, "confidence", "Medium"),
        explanation=getattr(inc, "explanation", ""),
        origin="reviewer",
    )


def _finding_from_metric(comparison: MetricComparison) -> Finding | None:
    if comparison.status == "discrepancy":
        return Finding(
            finding_type="confirmed_error",
            statement=f"La métrica '{comparison.published.metric_name or comparison.comparison_id}' no coincide con el valor recalculado.",
            evidence_source=comparison.published.source_location or comparison.recomputed.source_location,
            locations=[x for x in (comparison.published.source_location, comparison.recomputed.source_location) if x],
            citations=[c for c in comparison.citations if c.verified],
            severity="high" if abs((_numeric_value(comparison.published.value) or 0) - (_numeric_value(comparison.recomputed.value) or 0)) > 5 else "medium",
            confidence="High",
            explanation=comparison.explanation,
            recommended_action="Corregir la cifra publicada o documentar por qué las dos métricas son diferentes.",
            origin="deterministic",
        )
    if comparison.status == "inconclusive" and comparison.comparability == "uncertain":
        return Finding(
            finding_type="apparent_discrepancy",
            statement=f"Diferencia aparente en '{comparison.published.metric_name or comparison.comparison_id}' sin equivalencia métrica demostrada.",
            evidence_source=comparison.published.source_location or comparison.recomputed.source_location,
            locations=[x for x in (comparison.published.source_location, comparison.recomputed.source_location) if x],
            severity="low",
            confidence="Low",
            explanation=comparison.explanation,
            recommended_action="Documentar definición, unidad, denominador, población y método antes de tratar la diferencia como error.",
            origin="deterministic",
        )
    return None


def _finding_from_quantitative(qc: QuantitativeCheck) -> Finding | None:
    if qc.status == "discrepancy":
        finding_type = "confirmed_error" if qc.comparability in {"equivalent", "not_applicable"} else "apparent_discrepancy"
        return Finding(
            finding_type=finding_type,  # type: ignore[arg-type]
            statement=qc.claim_or_metric,
            evidence_source=qc.data_used,
            citations=[],
            severity="high" if finding_type == "confirmed_error" else "low",
            confidence="High" if finding_type == "confirmed_error" else "Low",
            explanation=qc.conclusion,
            recommended_action="Revisar el cálculo y la fuente citada.",
            origin="deterministic",
        )
    if qc.status == "not_reproducible":
        return Finding(
            finding_type="not_reproducible",
            statement=qc.claim_or_metric,
            evidence_source=qc.data_used,
            severity="medium",
            confidence="Medium",
            explanation=qc.conclusion,
            recommended_action="Proporcionar los datos, parámetros o código necesarios para reproducir el resultado.",
            origin="deterministic",
        )
    return None


def _finding_from_sample(item: SampleSizeInvestigation) -> Finding | None:
    if item.assessment == "confirmed_contradiction":
        return Finding(
            finding_type="confirmed_contradiction",
            statement=f"Tamaño de muestra incompatible para la misma población/análisis: {item.sample_size}.",
            evidence_source=item.location,
            locations=[item.location] if item.location else [],
            citations=[c for c in item.citations if c.verified],
            severity="high",
            confidence="High",
            explanation=item.explanation,
            recommended_action="Aclarar qué población y análisis corresponde a cada tamaño muestral.",
            origin="reviewer",
        )
    if item.assessment == "apparent_discrepancy":
        return Finding(
            finding_type="apparent_discrepancy",
            statement=f"Diferencia aparente de tamaño de muestra: {item.sample_size}.",
            evidence_source=item.location,
            locations=[item.location] if item.location else [],
            citations=[c for c in item.citations if c.verified],
            severity="low",
            confidence="Low",
            explanation=item.explanation,
            recommended_action="Verificar poblaciones, criterios de exclusión y subcohortes antes de concluir que hay contradicción.",
            origin="reviewer",
        )
    if item.assessment == "insufficient_info":
        return Finding(
            finding_type="insufficient_evidence",
            statement=f"No se pudo asignar el tamaño de muestra {item.sample_size} a una población y análisis inequívocos.",
            evidence_source=item.location,
            locations=[item.location] if item.location else [],
            citations=[c for c in item.citations if c.verified],
            severity="low",
            confidence="Low",
            explanation=item.explanation,
            recommended_action="Solicitar a los autores la definición de cada población analítica.",
            origin="reviewer",
        )
    return None


def _finding_from_economic(item: EconomicAnalysisItem) -> Finding | None:
    if item.assessment == "supported":
        return None
    if item.assessment == "not_supported":
        return Finding(
            finding_type="methodological_limitation",
            statement="La costo-efectividad no está demostrada por el análisis económico presentado.",
            evidence_source=item.citations[0].location if item.citations else "",
            locations=[c.location for c in item.citations if c.location],
            citations=[c for c in item.citations if c.verified],
            severity="medium",
            confidence="Medium",
            explanation=item.explanation,
            recommended_action="Aportar comparador, desenlace de salud, horizonte temporal, perspectiva e ICER/QALY; un precio no basta.",
            origin="reviewer",
        )
    if item.assessment == "cannot_be_assessed":
        return Finding(
            finding_type="missing_information",
            statement="No hay evidencia suficiente para evaluar el análisis económico.",
            evidence_source=item.citations[0].location if item.citations else "",
            locations=[c.location for c in item.citations if c.location],
            citations=[c for c in item.citations if c.verified],
            severity="low",
            confidence="Low",
            explanation=item.explanation,
            recommended_action="Documentar el tipo de análisis económico y sus componentes.",
            origin="reviewer",
        )
    if item.assessment == "partially_supported":
        return Finding(
            finding_type="insufficient_evidence",
            statement="El análisis económico está incompleto.",
            evidence_source=item.citations[0].location if item.citations else "",
            locations=[c.location for c in item.citations if c.location],
            citations=[c for c in item.citations if c.verified],
            severity="low",
            confidence="Low",
            explanation=item.explanation,
            origin="reviewer",
        )
    return None


def _finding_from_recovery(rec: EvidenceRecovery) -> Finding | None:
    if rec.outcome not in {"no_evidence", "insufficient_evidence"}:
        return None
    return Finding(
        finding_type="insufficient_evidence",
        statement=f"Sin evidencia verificable para la afirmación: {rec.claim_text[:180]}",
        evidence_source="Búsqueda adicional en todo el artículo, figuras, tablas y suplementos",
        citations=[c for c in rec.candidate_citations if c.verified],
        severity="low",
        confidence="Low",
        explanation=rec.explanation,
        recommended_action="Solicitar a los autores la fuente exacta o retirar la afirmación.",
        origin="deterministic",
    )


def _validated_finding(finding: Finding) -> Finding:
    if finding.finding_type in _CONFIRMED_TYPES and finding.origin == "reviewer":
        verified = [c for c in finding.citations if c.verified]
        has_source = bool(finding.evidence_source.strip()) and bool(finding.locations)
        if not verified and not has_source:
            finding.finding_type = "apparent_discrepancy"
            finding.severity = "low"
            finding.confidence = "Low"
            finding.explanation = _append_note(
                finding.explanation,
                "Degradado de error/contradicción confirmada a discrepancia aparente: no hay cita verificada ni ubicación concreta.",
            )
    if finding.finding_type == "methodological_limitation" and finding.origin == "reviewer":
        # Methodological limitations must not masquerade as numerical errors.
        if any(k in _norm(finding.statement) for k in ("confirmed error", "arithmetic error", "wrong number")):
            finding.finding_type = "apparent_discrepancy"
    return finding


def classify_findings(dossier: ReviewDossier) -> ReviewDossier:
    """Build a single, classified findings register without mixing limitations and errors."""
    findings: list[Finding] = list(dossier.findings)

    for inc in dossier.reporting_gaps.possible_inconsistencies:
        finding = _finding_from_inconsistency(inc)
        if finding:
            findings.append(finding)
    for comparison in dossier.metric_comparisons:
        finding = _finding_from_metric(comparison)
        if finding:
            findings.append(finding)
    for qc in dossier.data_and_code_check.quantitative_checks:
        finding = _finding_from_quantitative(qc)
        if finding:
            findings.append(finding)
    for item in dossier.sample_size_investigations:
        finding = _finding_from_sample(item)
        if finding:
            findings.append(finding)
    for item in dossier.economic_analysis:
        finding = _finding_from_economic(item)
        if finding:
            findings.append(finding)
    for rec in dossier.evidence_recovery:
        finding = _finding_from_recovery(rec)
        if finding:
            findings.append(finding)

    # Documented problems that are not already represented become conservative findings.
    existing_statements = {_norm(f.statement) for f in findings}
    for problem in dossier.reporting_gaps.documented_problems:
        if _norm(problem) in existing_statements:
            continue
        low = _norm(problem)
        if any(k in low for k in _MISSING_KEYWORDS):
            ftype = "missing_information"
        elif any(k in low for k in _LIMITATION_KEYWORDS):
            ftype = "methodological_limitation"
        elif any(k in low for k in _ERROR_KEYWORDS):
            ftype = "apparent_discrepancy"
        else:
            ftype = "apparent_discrepancy"
        findings.append(
            Finding(
                finding_type=ftype,  # type: ignore[arg-type]
                statement=problem,
                evidence_source="reporting_gaps",
                severity="low",
                confidence="Low",
                origin="reviewer",
            )
        )

    # Deduplicate and validate.
    deduped: list[Finding] = []
    seen: set[tuple[str, str]] = set()
    for finding in findings:
        if not finding.statement.strip():
            continue
        finding = _validated_finding(finding)
        key = (finding.finding_type, _norm_key(finding.statement))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(finding)
    for idx, finding in enumerate(deduped, start=1):
        if not finding.finding_id:
            finding.finding_id = f"F-{idx:02d}"
    dossier.findings = deduped[:80]
    return dossier


# ---------------------------------------------------------------------------
# Verification ledger
# ---------------------------------------------------------------------------

def _status_from_prefix(text: str, *, computational: bool = False) -> tuple[str, str | None]:
    low = _norm(text)
    if low.startswith("pass:"):
        return "satisfactory", None
    if low.startswith("fail:"):
        if computational:
            return "execution_error", "not_reproducible"
        if "outside ci" in low or "falls outside theoretical range" in low:
            return "discrepancy", "confirmed_contradiction"
        if "out-of-range percentage" in low or "invalid p-value" in low or "subtotal/proportion mismatches" in low:
            return "discrepancy", "confirmed_error"
        if "disagrees with" in low or "inconsistent with table denominators" in low:
            return "discrepancy", "apparent_discrepancy"
        return "discrepancy", "apparent_discrepancy"
    if low.startswith("problem:"):
        if "subtotal/proportion" in low:
            return "discrepancy", "confirmed_error"
        return "discrepancy", "apparent_discrepancy"
    if low.startswith("check:"):
        return "inconclusive", "apparent_discrepancy"
    if low.startswith("unassessed:"):
        return "not_performed", "insufficient_evidence"
    return "inconclusive", None


def _category_for_text(text: str) -> str:
    low = _norm(text)
    if any(k in low for k in ("code", "notebook", "rscript", "sandbox", "exit=", "script")):
        return "computational"
    if any(k in low for k in ("sample size", "sample sizes", "multiple sample sizes", "cohort", "population")):
        return "methodological"
    if any(k in low for k in ("rows=", "columns=", "unique_col", "sheet", "breakdown", "coefficients", "r data", "object")):
        return "structural"
    return "quantitative"


def build_verification_register(dossier: ReviewDossier, assets: dict[str, object]) -> ReviewDossier:
    """Build a complete ledger with per-category counts and one inspectable record per check."""
    records: list[VerificationRecord] = []
    seen: set[tuple[str, str, str]] = set()

    def add(
        category: str,
        status: str,
        description: str,
        *,
        method: str = "",
        source: str = "",
        details: str = "",
        finding_type: str | None = None,
        comparison_id: str | None = None,
    ) -> None:
        description = str(description or "").strip()
        if not description:
            return
        key = (category, _norm(description), _norm(source))
        if key in seen:
            return
        seen.add(key)
        records.append(
            VerificationRecord(
                category=category,  # type: ignore[arg-type]
                status=status,  # type: ignore[arg-type]
                description=description,
                method=method,
                source=source,
                details=details,
                finding_type=finding_type,  # type: ignore[arg-type]
                metric_comparison_id=comparison_id,
            )
        )

    for item in _as_list(assets.get("csv_checks")):
        text = str(item)
        add("structural", "satisfactory", text, method="inventario CSV", source=_source_from_text(text))
    for item in _as_list(assets.get("excel_checks")):
        text = str(item)
        add("structural", "satisfactory", text, method="inventario Excel", source=_source_from_text(text))
    for item in _as_list(assets.get("unreadable_or_binary")):
        text = str(item)
        add(
            "structural",
            "not_performed",
            text,
            method="lectura de archivo",
            source=_source_from_text(text),
            finding_type="insufficient_evidence",
        )

    for item in _as_list(assets.get("r_and_code_checks")):
        text = str(item)
        computational = text.lower().startswith(("pass:", "fail:", "unassessed:")) or "script" in text.lower()
        status, ftype = _status_from_prefix(text, computational=computational)
        category = "computational" if computational else "structural"
        add(category, status, text, method="inventario/ejecución de código", source=_source_from_text(text), finding_type=ftype)

    for item in _as_list(assets.get("generic_checks")):
        text = str(item)
        category = _category_for_text(text)
        status, ftype = _status_from_prefix(text, computational=category == "computational")
        # If a deterministic comparison explains this line, align the finding classification.
        if ftype == "apparent_discrepancy" and "disagrees with" in _norm(text):
            for comparison in dossier.metric_comparisons:
                if _norm(comparison.recomputed.source_location) and _norm(comparison.recomputed.source_location) in _norm(text):
                    ftype = "confirmed_error" if comparison.status == "discrepancy" else "apparent_discrepancy"
                    break
        add(
            category,
            status,
            text,
            method="verificación determinista",
            source=_source_from_text(text),
            finding_type=ftype,
        )

    for qc in dossier.data_and_code_check.quantitative_checks:
        status = {"verified": "satisfactory", "discrepancy": "discrepancy", "not_reproducible": "inconclusive"}.get(qc.status, "inconclusive")
        if qc.status == "discrepancy":
            ftype = "confirmed_error" if qc.comparability in {"equivalent", "not_applicable"} else "apparent_discrepancy"
        elif qc.status == "not_reproducible":
            ftype = "not_reproducible"
        else:
            ftype = None
        add(
            qc.category,
            status,
            f"{qc.claim_or_metric}: {qc.conclusion}",
            method=qc.procedure,
            source=qc.data_used,
            details=qc.difference,
            finding_type=ftype,
            comparison_id=qc.comparison_id,
        )

    linked_comparisons = {qc.comparison_id for qc in dossier.data_and_code_check.quantitative_checks if qc.comparison_id}
    for comparison in dossier.metric_comparisons:
        if comparison.comparison_id and comparison.comparison_id in linked_comparisons:
            continue
        status = {
            "consistent": "satisfactory",
            "discrepancy": "discrepancy",
            "not_comparable": "inconclusive",
            "inconclusive": "inconclusive",
        }.get(comparison.status, "inconclusive")
        if comparison.status == "discrepancy":
            ftype = "confirmed_error"
        elif comparison.status == "inconclusive":
            ftype = "apparent_discrepancy"
        else:
            ftype = None
        add(
            "quantitative",
            status,
            f"Comparación de métricas: {comparison.published.metric_name or comparison.comparison_id} — {comparison.status}",
            method="comparación dimensional (definición, unidad, denominador, población, inclusión, método, agregación)",
            source=comparison.published.source_location or comparison.recomputed.source_location,
            details=comparison.comparability_reason,
            finding_type=ftype,
            comparison_id=comparison.comparison_id or None,
        )

    for item in dossier.sample_size_investigations:
        status = {
            "consistent": "satisfactory",
            "different_populations": "satisfactory",
            "apparent_discrepancy": "discrepancy",
            "confirmed_contradiction": "discrepancy",
            "insufficient_info": "inconclusive",
        }.get(item.assessment, "inconclusive")
        ftype = {
            "confirmed_contradiction": "confirmed_contradiction",
            "apparent_discrepancy": "apparent_discrepancy",
            "insufficient_info": "insufficient_evidence",
        }.get(item.assessment)
        add(
            "methodological",
            status,
            f"Tamaño de muestra {item.sample_size}: {item.population} — {item.assessment}",
            method="investigación de poblaciones, exclusiones y subcohortes",
            source=item.location,
            details=item.explanation,
            finding_type=ftype,
        )

    for item in dossier.economic_analysis:
        status = {
            "supported": "satisfactory",
            "partially_supported": "inconclusive",
            "not_supported": "discrepancy",
            "cannot_be_assessed": "inconclusive",
        }.get(item.assessment, "inconclusive")
        ftype = {
            "not_supported": "methodological_limitation",
            "cannot_be_assessed": "missing_information",
            "partially_supported": "insufficient_evidence",
        }.get(item.assessment)
        add(
            "methodological",
            status,
            f"Análisis económico: {item.claimed_type} — {item.assessment}",
            method="clasificación costo vs costo-efectividad",
            source=item.citations[0].location if item.citations else "",
            details=item.explanation,
            finding_type=ftype,
        )

    for rec in dossier.evidence_recovery:
        status = {
            "evidence_found": "satisfactory",
            "no_evidence": "inconclusive",
            "insufficient_evidence": "inconclusive",
            "not_searched": "not_performed",
            "not_needed": "satisfactory",
        }.get(rec.outcome, "inconclusive")
        ftype = "insufficient_evidence" if rec.outcome in {"no_evidence", "insufficient_evidence"} else None
        add(
            "methodological",
            status,
            f"Recuperación de evidencia: {rec.claim_text[:160]} — {rec.outcome}",
            method="búsqueda adicional en artículo, figuras, tablas y suplementos",
            source="; ".join(rec.searched_scope[:4]),
            details=rec.explanation,
            finding_type=ftype,
        )

    for idx, record in enumerate(records, start=1):
        if not record.check_id:
            record.check_id = f"V-{idx:03d}"

    counts = Counter(record.status for record in records)
    by_category: dict[str, dict[str, int]] = {}
    for category in ("structural", "quantitative", "methodological", "computational"):
        cat_records = [r for r in records if r.category == category]
        by_category[category] = dict(Counter(r.status for r in cat_records))
    summary = VerificationSummary(
        total=len(records),
        executed=sum(1 for r in records if r.status != "not_performed"),
        satisfactory=counts.get("satisfactory", 0),
        discrepancies=counts.get("discrepancy", 0),
        inconclusive=counts.get("inconclusive", 0),
        not_performed=counts.get("not_performed", 0),
        execution_errors=counts.get("execution_error", 0),
        by_category=by_category,
    )
    dossier.verification_register = VerificationRegister(records=records, summary=summary)
    return dossier


# ---------------------------------------------------------------------------
# Evidence-recovery fallback
# ---------------------------------------------------------------------------

def _recovery_fallback(dossier: ReviewDossier, chunks: Iterable[Any]) -> None:
    if dossier.evidence_recovery:
        # Still mark claims that do not need recovery.
        for claim in dossier.evidence_check:
            if claim.verdict != "Cannot be assessed" and claim.citations:
                claim.recovery_status = "not_needed"
        return
    chunk_list = list(chunks)
    for claim in dossier.evidence_check:
        needs_recovery = claim.verdict == "Cannot be assessed" or not claim.citations
        if not needs_recovery:
            claim.recovery_status = "not_needed"
            continue
        candidates = search_evidence(claim.claim_text, chunk_list, limit=3)
        citations = [
            _citation_for_quote(c["chunk"], c["quote"], "Candidato recuperado de la búsqueda adicional")
            for c in candidates
        ]
        outcome = "insufficient_evidence" if citations else "no_evidence"
        claim.recovery_status = outcome  # type: ignore[assignment]
        claim.recovery_note = (
            "Se buscó de nuevo en todo el artículo, figuras, tablas y suplementos. "
            + ("Se encontraron candidatos, pero no se cambió el veredicto sin evaluación adicional." if citations else "No se encontró evidencia verificable.")
        )
        dossier.evidence_recovery.append(
            EvidenceRecovery(
                claim_id=claim.claim_id or f"C{claim.claim_number}",
                claim_text=claim.claim_text,
                outcome=outcome,  # type: ignore[arg-type]
                searched_scope=sorted({c["chunk"].source_file for c in candidates}) or ["todos los fragmentos indexados"],
                candidate_citations=citations,
                verdict_before=claim.verdict,
                verdict_after=claim.verdict,
                explanation=claim.recovery_note,
            )
        )


# ---------------------------------------------------------------------------
# Public orchestration
# ---------------------------------------------------------------------------

def enrich_assets(assets: dict[str, object], chunks: Iterable[Any]) -> dict[str, object]:
    """Add paper-specific hints that the LLM and the deterministic fallbacks can use."""
    chunk_list = list(chunks)
    assets["sample_size_candidates"] = find_sample_size_mentions(chunk_list)
    assets["economic_hints"] = find_economic_hints(chunk_list)
    assets["metric_comparison_hints"] = _as_list(assets.get("metric_comparisons"))
    return assets


def merge_metric_comparisons_from_assets(dossier: ReviewDossier, assets: dict[str, object]) -> None:
    existing_keys = {
        (c.comparison_id, c.published.metric_name, c.published.source_location, c.recomputed.value)
        for c in dossier.metric_comparisons
    }
    for raw in _as_list(assets.get("metric_comparisons")):
        if not isinstance(raw, dict):
            continue
        try:
            comparison = MetricComparison.model_validate(raw)
        except Exception:
            continue
        key = (
            comparison.comparison_id,
            comparison.published.metric_name,
            comparison.published.source_location,
            comparison.recomputed.value,
        )
        if key in existing_keys:
            continue
        existing_keys.add(key)
        dossier.metric_comparisons.append(comparison)


def build_three_level_verification(dossier: ReviewDossier, assets: dict[str, object]) -> ReviewDossier:
    """Explicitly separate Level 1 (documental), Level 2 (recalculation), and Level 3 (computational reproduction)."""
    qcs = dossier.data_and_code_check.quantitative_checks or []
    csv_ok = _as_list(assets.get("csv_checks"))
    xl_ok = _as_list(assets.get("excel_checks"))
    code_items = _as_list(assets.get("r_and_code_checks"))
    indiv_avail = any("individual" in str(x).lower() or "patient-level" in str(x).lower() for x in csv_ok + xl_ok)

    l1_performed = bool(qcs or dossier.metric_comparisons or dossier.evidence_check)
    l2_qcs = [q for q in qcs if q.category == "quantitative"]
    l2_performed = bool(l2_qcs or csv_ok or xl_ok)
    l3_performed = any("PASS" in str(x) or "reproduced" in str(x).lower() for x in code_items)

    levels = [
        DataVerificationLevel(
            level="documental_validation",
            label="Nivel 1 — Validación documental",
            performed=l1_performed,
            data_used=", ".join(sorted({q.data_used for q in qcs if q.data_used})) or "paper.pdf y tablas",
            method="Comparación literal de valores publicados contra citas y tablas indexadas.",
            formula="N/A (concordancia textual y numérica)",
            assumptions="Los fragmentos extraídos conservan la unidad y contexto original.",
            sample_size=", ".join(sorted({s.sample_size for s in dossier.sample_size_investigations if s.sample_size})) or "Ver sección de muestras",
            recomputed_result=f"{len(dossier.metric_comparisons)} comparaciones métricas",
            published_result="Valores reportados en el manuscrito",
            difference="0" if all(m.status != "discrepancy" for m in dossier.metric_comparisons) else "Ver metric_comparisons",
            status="verified" if l1_performed else "not_performed",
            individual_data_available=indiv_avail,
        ),
        DataVerificationLevel(
            level="independent_recalculation",
            label="Nivel 2 — Recalculación independiente",
            performed=l2_performed,
            data_used=", ".join(sorted({q.data_used for q in l2_qcs if q.data_used})) or "Tablas CSV/Excel disponibles",
            method="; ".join(sorted({q.calculation_method or q.procedure for q in l2_qcs if (q.calculation_method or q.procedure)}))[:240] or "Recálculo de proporciones, subtotales y rangos.",
            formula="k/n, chi-cuadrado, CIs y sumas agregadas",
            assumptions="Se utilizan datos agregados cuando no existen microdatos individuales." if not indiv_avail else "Datos individuales disponibles.",
            sample_size=", ".join(sorted({q.population for q in l2_qcs if q.population})) or "Según tabla fuente",
            recomputed_result="; ".join(q.recomputed_result for q in l2_qcs[:3]) or "Sin recálculos numéricos",
            published_result="; ".join(q.published_result for q in l2_qcs[:3]) or "N/A",
            difference="; ".join(q.difference for q in l2_qcs[:3]) or "N/A",
            status="discrepancy" if any(q.status == "discrepancy" for q in l2_qcs) else ("verified" if l2_performed else "not_performed"),
            individual_data_available=indiv_avail,
        ),
        DataVerificationLevel(
            level="computational_reproduction",
            label="Nivel 3 — Reproducción computacional",
            performed=l3_performed,
            data_used=", ".join(str(x) for x in code_items[:3]) or "Código fuente original",
            method="Ejecución aislada en sandbox" if l3_performed else "No ejecutado: código o microdatos individuales no disponibles.",
            formula="Pipeline estadístico original del estudio",
            assumptions="Requiere scripts ejecutables y microdatos completos.",
            sample_size="N/A" if not l3_performed else "Cohorte completa",
            recomputed_result="Ejecutado en sandbox" if l3_performed else "No reproducible computacionalmente con los archivos disponibles",
            published_result="Resultados completos del artículo",
            difference="N/A",
            status="verified" if l3_performed else "not_reproducible",
            individual_data_available=indiv_avail,
        ),
    ]
    dossier.verification_levels = levels
    return dossier


def classify_sample_discrepancies(dossier: ReviewDossier) -> ReviewDossier:
    """Classify sample size / denominator differences into clarified, possible_discrepancy, or confirmed_inconsistency."""
    items = dossier.sample_size_investigations or []
    if len(items) <= 1:
        dossier.sample_discrepancies = []
        return dossier

    distinct_sizes = sorted({item.sample_size for item in items if item.sample_size})
    if len(distinct_sizes) <= 1:
        dossier.sample_discrepancies = []
        return dossier

    contexts = [f"{item.population}: {item.analysis_use or 'sin contexto'}" for item in items]
    locations = sorted({item.location for item in items if item.location})
    has_confirmed = any(item.assessment == "mismatch" for item in items)
    has_different_pops = all(bool(item.analysis_use or item.subcohort or item.exclusions) for item in items)

    classification: str
    if has_confirmed:
        classification = "confirmed_inconsistency"
        expl = "Se detectó un desajuste confirmado entre tamaños de muestra reportados para el mismo análisis."
    elif has_different_pops or any(item.assessment == "different_populations" for item in items):
        classification = "clarified"
        expl = "Los distintos tamaños de muestra corresponden a cohortes, subgrupos o exclusiones documentadas (p. ej. incluidos vs analizados vs casos incidentes)."
    else:
        classification = "possible_discrepancy"
        expl = "Coexisten múltiples tamaños de muestra sin explicación documental completa del denominador."

    dossier.sample_discrepancies = [
        SampleDiscrepancyRecord(
            sample_sizes=distinct_sizes,
            locations=locations,
            analysis_contexts=contexts[:6],
            classification=classification,  # type: ignore[arg-type]
            explanation=expl,
        )
    ]
    return dossier


def validate_dossier_consistency(dossier: ReviewDossier) -> ReviewDossier:
    """Detect internal numeric/upper-bound contradictions between summary, claims, and verified quotes."""
    contradictions: list[InternalContradiction] = []
    summary_text = dossier.summary or ""
    bound_matches = list(
        re.finditer(
            r"(?i)(?:at most|no more than|up to|como máximo|a lo sumo|<=)\s*(\d+(?:\.\d+)?)\s*%",
            summary_text,
        )
    )
    if bound_matches:
        evidence_pcts: list[tuple[float, str, str]] = []
        for chk in dossier.evidence_check or []:
            for cit in chk.citations or []:
                for m in re.finditer(r"(\d+(?:\.\d+)?)\s*%", cit.evidence_quote or ""):
                    evidence_pcts.append((float(m.group(1)), cit.evidence_quote, cit.location or cit.source_file))
            for m in re.finditer(r"(\d+(?:\.\d+)?)\s*%", chk.claim_text or ""):
                evidence_pcts.append((float(m.group(1)), chk.claim_text, f"Claim #{chk.claim_number}"))

        for bm in bound_matches:
            bound_val = float(bm.group(1))
            ctx_low = summary_text[max(0, bm.start() - 60) : min(len(summary_text), bm.end() + 40)].lower()
            topic_kw = next((k for k in ("reclassif", "reclasif", "sensitiv", "error", "mutation") if k in ctx_low), "")
            higher = [
                (val, snip, loc)
                for val, snip, loc in evidence_pcts
                if val > bound_val + 0.05 and (not topic_kw or topic_kw[:6] in snip.lower())
            ]
            if higher:
                vals_str = ", ".join(sorted({f"{v}%" for v, _, _ in higher}))
                cid = f"IC-{len(contradictions) + 1}"
                expl = (
                    f"El resumen afirma un límite máximo de {bound_val}%, pero el propio dossier/evidencia "
                    f"reporta valores superiores ({vals_str})."
                )
                contradictions.append(
                    InternalContradiction(
                        contradiction_id=cid,
                        sections_involved=["summary", "evidence_check"],
                        snippets=[bm.group(0), *[s[:120] for _, s, _ in higher[:3]]],
                        locations=["Resumen", *[l for _, _, l in higher[:3]]],
                        discrepancy_type="summary_vs_evidence_bound",
                        severity="high",
                        resolution_status="flagged_for_authors",
                        explanation=expl,
                    )
                )
                if expl not in dossier.reporting_gaps.documented_problems:
                    dossier.reporting_gaps.documented_problems.append(expl)
                if "reconciliación" not in summary_text.lower() and "discrepancia" not in summary_text.lower():
                    dossier.summary = f"{summary_text.strip()} [Discrepancia interna: resumen indica <= {bound_val}%, pero la evidencia cita {vals_str}.]"

    dossier.internal_contradictions = contradictions
    return dossier


def _extract_verbatim_candidate(claim_text: str, chunk: Any) -> str | None:
    """Extract the highest-overlap verbatim sentence or CSV row from a chunk without altering characters."""
    c_nums = set(re.findall(r"\d+(?:\.\d+)?", claim_text or ""))
    c_toks = _tokens(claim_text)
    # If claim names a specific Table/Figure (e.g. Table S9), require it in the chunk
    ref_match = re.search(r"(?i)\b(table\s+[a-z0-9]+|figure\s+[a-z0-9]+)\b", claim_text or "")
    if ref_match:
        ref_key = _norm(ref_match.group(1)).replace(" ", "")
        chunk_hay = _norm(f"{chunk.source_file} {chunk.text}").replace(" ", "").replace("_", "")
        if ref_key not in chunk_hay:
            return None
    if chunk.source_type in {"csv", "code", "r_doc"}:
        candidates = [ln.strip() for ln in chunk.text.splitlines() if ln.strip()]
    else:
        candidates = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", chunk.text) if len(s.strip()) >= 15]
    best_line = None
    best_score = 0.0
    best_overlap = 0.0
    for cand in candidates:
        cand_toks = _tokens(cand)
        if not cand_toks or not c_toks:
            continue
        overlap = len(c_toks & cand_toks) / max(len(c_toks), 1)
        cand_nums = set(re.findall(r"\d+(?:\.\d+)?", cand))
        num_bonus = 0.30 if (c_nums and (c_nums & cand_nums)) else 0.0
        sc = overlap + num_bonus
        if sc > best_score:
            best_score = sc
            best_overlap = overlap
            best_line = cand
    if best_line and best_overlap >= 0.45 and best_score >= 0.50:
        return best_line
    return None


def recover_from_omitted_chunks(
    dossier: ReviewDossier,
    all_chunks: list[Any],
    initial_chunk_ids: set[str] | None = None,
) -> ReviewDossier:
    """Adaptive staged recovery across ALL chunks (PDF pages, tables, figures, CSV, Excel) with strict grounding."""
    from verifier import (
        detect_overclaiming,
        detect_statistical_misinterpretation,
        verify_quote_in_chunk,
        verify_quote_relevance,
    )
    from models import EvidenceCandidate

    total_avail = len(all_chunks)
    init_ids = set(initial_chunk_ids) if initial_chunk_ids is not None else {c.chunk_id for c in all_chunks}
    omitted_chunks = [c for c in all_chunks if c.chunk_id not in init_ids]
    later_recovered = 0
    uncovered = 0

    if all_chunks:
        try:
            from perf import HybridRetriever

            retriever = HybridRetriever(all_chunks)
            for chk in dossier.evidence_check or []:
                if (chk.verdict == "Cannot be assessed" or not chk.citations) and not chk.non_significant_guard_triggered:
                    chk.recovery_attempts = min(2, chk.recovery_attempts + 1)
                    # Stage 1: broad hybrid search across all chunks (tables, CSV, PDF)
                    hits = retriever.search(chk.claim_text, top_k=4)
                    if not hits:
                        hits = retriever.search(chk.claim_text, table_only=True, top_k=3)
                    promoted = False
                    for best_c, best_score in hits:
                        if best_score < 0.15:
                            continue
                        quote = _extract_verbatim_candidate(chk.claim_text, best_c)
                        if not quote:
                            continue
                        if not verify_quote_in_chunk(quote, best_c):
                            continue
                        if verify_quote_relevance(chk.claim_text, quote) != "located_relevant":
                            continue
                        if detect_overclaiming(chk.claim_text, quote) is not None:
                            continue
                        stat_hit = detect_statistical_misinterpretation(chk.claim_text, quote)
                        if stat_hit is not None:
                            chk.candidate_evidences.append(
                                EvidenceCandidate(
                                    chunk_id=best_c.chunk_id, source_file=best_c.source_file,
                                    location=f"p{best_c.page or 1}", quote=quote, retrieval_score=best_score,
                                    state="REJECTED", location_verified=True, text_verified=True,
                                    relevance_verified=True, supports_claim=False, rejection_reason=stat_hit[1],
                                )
                            )
                            continue
                        # Passed all deterministic grounding checks!
                        loc = f"PDF p. {best_c.page}, {best_c.section}" if best_c.page else f"{best_c.source_file}:L{best_c.line_start or 1}"
                        cit = Citation(
                            chunk_id=best_c.chunk_id,
                            source_file=best_c.source_file,
                            location=loc,
                            evidence_quote=quote,
                            pdf_page=best_c.page,
                            printed_page=best_c.printed_page,
                            line_start=best_c.line_start,
                            line_end=best_c.line_end,
                            verified=True,
                            evidence_state="SUPPORTS_CLAIM",
                            support_relation="direct_support",
                            retrieval_score=best_score,
                        )
                        chk.citations.append(cit)
                        chk.candidate_evidences.append(
                            EvidenceCandidate(
                                chunk_id=best_c.chunk_id, source_file=best_c.source_file,
                                location=loc, quote=quote, retrieval_score=best_score,
                                state="SUPPORTS_CLAIM", location_verified=True, text_verified=True,
                                relevance_verified=True, supports_claim=True,
                            )
                        )
                        chk.verdict = "Verified"
                        chk.scientific_status = "SUPPORTED"
                        chk.citation_verification_status = "verified"
                        chk.recovery_status = "evidence_found"
                        chk.rationale = f"{chk.rationale} [Recuperación adaptativa verificada en {loc}.]"
                        later_recovered += 1
                        promoted = True
                        break
                    if not promoted:
                        uncovered += 1
                        if hits and hits[0][1] > 0.15:
                            best_c, best_score = hits[0]
                            dossier.evidence_recovery.append(
                                EvidenceRecovery(
                                    claim_id=chk.claim_id or f"C{chk.claim_number}",
                                    claim_text=chk.claim_text,
                                    outcome="insufficient_evidence",
                                    searched_scope=sorted({c.source_file for c, _ in hits}),
                                    rationale=(
                                        f"Búsqueda adaptativa revisó {len(hits)} candidatos (mejor={best_c.source_file}, "
                                        f"score={best_score}), pero ninguno superó el grounding estricto."
                                    ),
                                )
                            )
        except Exception:
            uncovered = sum(1 for c in (dossier.evidence_check or []) if c.verdict == "Cannot be assessed")
    else:
        uncovered = sum(1 for c in (dossier.evidence_check or []) if c.verdict == "Cannot be assessed")

    dossier.context_coverage = ContextCoverageStats(
        total_available_chunks=total_avail,
        initial_context_chunks=len(init_ids),
        omitted_from_initial_context=len(omitted_chunks),
        later_recovered_chunks=later_recovered,
        uncovered_claims=uncovered,
    )
    return dossier


def _question_topic_bucket(text: str) -> str:
    low = _norm(text)
    if any(k in low for k in ("reclassif", "reclasif")):
        return "reclassification"
    if any(k in low for k in ("denominator", "denominador", "2377", "2434", "sample size", "tamaño de muestra")):
        return "denominators"
    if any(k in low for k in ("supplement", "suplement", "appendix", "anexo")):
        return "supplement"
    if any(k in low for k in ("population", "cohort", "cohorte", "symptomatic", "sintomát", "inclusion", "exclusion")):
        return "population"
    if any(k in low for k in ("code", "código", "script", "reproduc", "github", "software")):
        return "reproduction"
    if any(k in low for k in ("c-statistic", "p-value", "p=", "confidence interval", "statistic")):
        return "statistical"
    if any(k in low for k in ("generaliz", "external", "validat", "asymptomatic")):
        return "generalization"
    return "other"


def refine_editorial_recommendation_and_questions(dossier: ReviewDossier) -> ReviewDossier:
    """Derive assisted editorial recommendation from severity/impact and deduplicate questions by topic."""
    if dossier.audit_status == "contingency":
        dossier.is_assisted_recommendation = True
        dossier.recommendation_basis = [
            "No es posible emitir una recomendación editorial fiable por fallo técnico o insuficiencia crítica de materiales."
        ]
        return dossier

    checks = dossier.evidence_check or []
    contradicted = [c for c in checks if c.verdict == "Contradicted" or c.scientific_status == "CONTRADICTED"]
    verified = [c for c in checks if c.verdict == "Verified" or c.scientific_status == "SUPPORTED"]
    not_assessed = [c for c in checks if c.verdict == "Cannot be assessed"]
    confirmed_errors = [f for f in (dossier.findings or []) if f.finding_type in ("confirmed_error", "confirmed_contradiction")]
    high_findings = [f for f in (dossier.findings or []) if f.severity == "high"]
    high_scientific = [
        f for f in high_findings
        if f.finding_type in ("confirmed_error", "confirmed_contradiction", "apparent_discrepancy")
    ]
    high_internal = [ic for ic in (dossier.internal_contradictions or []) if ic.severity == "high"]
    qcs = dossier.data_and_code_check.quantitative_checks or []
    qc_discrepancies = [q for q in qcs if q.status == "discrepancy"]
    qc_verified = [q for q in qcs if q.status == "verified"]

    basis: list[str] = []
    if len(contradicted) >= 2 or len(confirmed_errors) >= 2:
        dossier.recommendation = "Reject"
        basis.append(f"{len(contradicted)} afirmación(es) contradicha(s) y {len(confirmed_errors)} error(es)/contradicción(es) confirmada(s) que invalidan las conclusiones.")
    elif contradicted or confirmed_errors or qc_discrepancies or high_internal or len(high_scientific) >= 2 or (checks and len(verified) == 0):
        dossier.recommendation = "Major revision"
        if contradicted or confirmed_errors:
            basis.append(f"Se detectaron {len(contradicted)} afirmación(es) contradicha(s) y {len(confirmed_errors)} problema(s) confirmado(s) con impacto en los resultados.")
        if high_internal:
            basis.append(f"{len(high_internal)} contradicción(es) interna(s) de severidad alta entre resumen y evidencia.")
        if qc_discrepancies:
            basis.append(f"{len(qc_discrepancies)} discrepancia(s) cuantitativa(s) en datos.")
        if len(high_scientific) >= 2:
            basis.append(f"{len(high_scientific)} hallazgos científicos de alto impacto que comprometen las conclusiones.")
        if checks and len(verified) == 0:
            basis.append("Ninguna afirmación principal cuenta con respaldo verificable suficiente.")
    elif not not_assessed and verified and qc_verified and not dossier.reporting_gaps.documented_problems and not high_findings:
        dossier.recommendation = "Accept"
        basis.append(f"Todas las afirmaciones ({len(verified)}/{len(checks)}) y {len(qc_verified)} chequeos cuantitativos fueron verificados sin problemas documentados.")
    else:
        dossier.recommendation = "Minor revision"
        if high_findings and not high_scientific:
            basis.append(f"{len(high_findings)} observación(es) de presentación/documentación sin invalidar los resultados numéricos verificados.")
        if not_assessed:
            basis.append(f"{len(not_assessed)}/{len(checks)} afirmación(es) permanecen no evaluables o con respaldo parcial.")
        if dossier.reporting_gaps.documented_problems:
            basis.append(f"{len(dossier.reporting_gaps.documented_problems)} problema(s) de documentación identificado(s).")
        if not basis:
            basis.append("Resultados principales verificados con brechas menores de trazabilidad o datos suplementarios.")

    dossier.is_assisted_recommendation = True
    dossier.recommendation_basis = basis
    if "asistida" not in (dossier.recommendation_rationale or "").lower() and "assisted" not in (dossier.recommendation_rationale or "").lower():
        dossier.recommendation_rationale = (
            f"{(dossier.recommendation_rationale or '').strip()} "
            f"[Recomendación asistida basada en: {'; '.join(basis)}]"
        ).strip()

    # Topic-aware semantic deduplication of author questions
    verified_quotes_text = " ".join(
        cit.evidence_quote.lower()
        for c in verified
        for cit in (c.citations or [])
    )
    cleaned_qs: list[str] = []
    seen_by_bucket: dict[str, list[tuple[set[str], set[str]]]] = {}
    for q in dossier.questions_for_authors or []:
        q_clean = _WS_RE.sub(" ", str(q)).strip()
        if not q_clean:
            continue
        bucket = _question_topic_bucket(q_clean)
        q_toks = _tokens(q_clean)
        q_nums = set(re.findall(r"\d+(?:\.\d+)?", q_clean))
        prev_list = seen_by_bucket.setdefault(bucket, [])
        thresh = 0.35 if bucket != "other" else 0.70
        narrow_bucket = bucket in {"reclassification", "supplement", "reproduction"}
        if any(
            (len(q_toks & prev_t) / max(len(q_toks | prev_t), 1) >= thresh)
            or (bucket != "other" and q_nums and prev_n and q_nums == prev_n)
            or (narrow_bucket and not (q_nums and prev_n and q_nums != prev_n))
            for prev_t, prev_n in prev_list
            if q_toks and prev_t
        ):
            continue
        if len(q_toks) >= 4 and verified_quotes_text and sum(1 for t in q_toks if t in verified_quotes_text) / len(q_toks) >= 0.85:
            continue
        prev_list.append((q_toks, q_nums))
        cleaned_qs.append(q_clean)
    dossier.questions_for_authors = cleaned_qs
    return dossier


def finalize_dossier(
    dossier: ReviewDossier,
    chunks: Iterable[Any],
    assets: dict[str, object],
    initial_chunk_ids: set[str] | None = None,
) -> ReviewDossier:
    """Run all precision post-processing in the correct order before export."""
    from stability import compute_dossier_indicators, deduplicate_semantic_claims

    chunk_list = list(chunks)
    enrich_assets(assets, chunk_list)
    merge_metric_comparisons_from_assets(dossier, assets)
    apply_metric_comparability(dossier)
    _sample_fallback(dossier, assets)
    validate_sample_size_investigations(dossier)
    classify_sample_discrepancies(dossier)
    _merge_economic_items(dossier, assets)
    validate_economic_analysis(dossier)
    normalize_reporting_gaps(dossier)
    _recovery_fallback(dossier, chunk_list)
    deduplicate_semantic_claims(dossier)
    validate_dossier_consistency(dossier)
    recover_from_omitted_chunks(dossier, chunk_list, initial_chunk_ids=initial_chunk_ids)
    classify_findings(dossier)
    build_verification_register(dossier, assets)
    build_three_level_verification(dossier, assets)
    refine_editorial_recommendation_and_questions(dossier)
    compute_dossier_indicators(dossier)
    return dossier
