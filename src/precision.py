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

import csv
import hashlib
import io
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from models import (
    Citation,
    ClaimCheck,
    ConfidenceBreakdown,
    ContextCoverageStats,
    CorrectionRecord,
    DataVerificationLevel,
    EconomicAnalysisItem,
    EvidenceRecovery,
    ExecutionRecord,
    Finding,
    InternalContradiction,
    MetricComparison,
    MetricSpec,
    PrePublicationCheckItem,
    PrePublicationReport,
    QuantitativeCheck,
    RecommendationDriver,
    RecommendationExplanation,
    ReviewDossier,
    SampleDiscrepancyRecord,
    SampleSizeInvestigation,
    VerificationControl,
    VerificationRecord,
    VerificationRegister,
    VerificationSummary,
)
from verifier import verify_dossier_grounding, verify_precision_citations, verify_quote_in_chunk
from decision import (
    COMPLEMENTARY_ROLES,
    SUBPOPULATION_MARKERS,
    contexts_comparable,
    metric_topic,
    number_role,
    number_unit,
    roles_comparable,
)
from version import ENGINE_VERSION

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
    if _norm(published) == _norm(recomputed):
        return False, False, None
    if label in {"unidad", "denominador", "nivel de agregación"}:
        p_key, r_key = _unit_key(published), _unit_key(recomputed)
        if p_key != r_key:
            return True, False, f"{label}: '{published}' frente a '{recomputed}'."
        return False, False, None
    if label in {"población", "criterios de inclusión", "método de cálculo", "definición", "subgrupo", "modelo estadístico", "periodo de seguimiento", "versión del documento/tabla"}:
        if _overlap(published, recomputed) < overlap_threshold:
            return True, False, f"{label}: '{published}' frente a '{recomputed}'."
        return False, False, None
    if _norm(published) != _norm(recomputed):
        return True, False, f"{label}: '{published}' frente a '{recomputed}'."
    return False, False, None


def _is_rounding_difference(published_val: str, recomputed_val: str) -> bool:
    """Return True when two numeric strings differ only within display rounding.

    The tolerance is derived from the least precise value, so 0.581 vs 0.58 is
    rounding but 0.581 vs 0.534 is a real arithmetic difference.
    """
    p_num = _numeric_value(published_val)
    r_num = _numeric_value(recomputed_val)
    if p_num is None or r_num is None:
        return False

    def _decimals(value: str) -> int:
        return len(value.split(".")[1]) if "." in (value or "") else 0

    least_precise = min(_decimals(published_val), _decimals(recomputed_val))
    tolerance = 0.5 * (10 ** -least_precise) + 1e-9
    return abs(p_num - r_num) <= tolerance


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
        ("tamaño de muestra", published.sample_size, recomputed.sample_size, False, 0.0),
        ("modelo estadístico", published.statistical_model, recomputed.statistical_model, False, 0.45),
        ("subgrupo", published.subgroup, recomputed.subgroup, False, 0.45),
        ("periodo de seguimiento", published.follow_up_period, recomputed.follow_up_period, False, 0.45),
        ("versión del documento/tabla", published.document_version, recomputed.document_version, False, 0.45),
    ]
    documented = 0
    for idx, (label, p_val, r_val, required, threshold) in enumerate(checks):
        if idx < 7 and (not _is_missing(p_val) or not _is_missing(r_val)):
            documented += 1
        # Optional dimensions only raise a mismatch when BOTH sides document them.
        if not required and (_is_missing(p_val) or _is_missing(r_val)):
            continue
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
            f"Solo se documentaron {documented}/7 dimensiones básicas de comparabilidad; no se puede establecer equivalencia.",
            soft,
        )
    if soft:
        return "uncertain", "Faltan dimensiones para establecer equivalencia: " + "; ".join(soft), soft
    return "equivalent", "Definición, unidad, denominador, población, inclusión, método y agregación coinciden.", []


def _classify_difference_category(comparison: MetricComparison, differences: list[str]) -> str:
    joined = " ".join(differences).lower()
    if comparison.comparability == "not_equivalent":
        if any(k in joined for k in ("población", "tamaño de muestra", "subgrupo", "criterios de inclusión")):
            return "population_difference"
        if any(k in joined for k in ("modelo estadístico", "método de cálculo", "periodo de seguimiento", "definición", "denominador", "unidad")):
            return "methodology_difference"
        if "versión del documento/tabla" in joined:
            return "text_table_figure_difference"
        return "methodology_difference"
    if comparison.comparability == "uncertain":
        return "insufficient_information"
    if comparison.comparability == "equivalent":
        if _same_number(comparison.published.value, comparison.recomputed.value):
            return "consistent"
        if _is_rounding_difference(comparison.published.value, comparison.recomputed.value):
            return "rounding_difference"
        p_loc = (comparison.published.source_location or "").lower()
        r_loc = (comparison.recomputed.source_location or "").lower()
        if p_loc and r_loc and p_loc != r_loc and any(k in r_loc for k in ("table", "fig", "csv", "xlsx", "supplement")):
            return "real_contradiction"
        return "real_contradiction"
    return "insufficient_information"


def _comparison_status(comparison: MetricComparison) -> str:
    if comparison.comparability == "not_equivalent":
        return "not_comparable"
    if comparison.comparability == "uncertain":
        return "inconclusive"
    if comparison.comparability == "not_applicable":
        return comparison.status
    if comparison.status in {"consistent", "discrepancy"}:
        if _same_number(comparison.published.value, comparison.recomputed.value) or _is_rounding_difference(
            comparison.published.value, comparison.recomputed.value
        ):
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
        comparison.difference_category = _classify_difference_category(comparison, merged)  # type: ignore[assignment]
        comparison.status = _comparison_status(comparison)  # type: ignore[assignment]
        if comparison.difference_category == "rounding_difference":
            comparison.explanation = (
                f"Diferencia atribuible a redondeo ({comparison.published.value} vs {comparison.recomputed.value})."
            )
        elif comparison.status == "not_comparable":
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
            qc.conclusion = _append_note(
                qc.conclusion,
                "No se declara discrepancia: faltan dimensiones que demuestren que ambas cifras son la misma métrica.",
            )
        if qc.comparability == "not_equivalent":
            qc.discrepancy_classification = "EXPLAINED_DIFFERENCE"
        elif qc.status == "discrepancy" and qc.comparability == "equivalent":
            complete_dimensions = all(
                str(value or "").strip()
                for value in (qc.metric_definition, qc.unit, qc.denominator, qc.population, qc.calculation_method)
            )
            qc.discrepancy_classification = "CONFIRMED_ERROR" if complete_dimensions else "APPARENT_DISCREPANCY"
        elif qc.status == "discrepancy":
            qc.discrepancy_classification = "APPARENT_DISCREPANCY"
        else:
            qc.discrepancy_classification = "UNRESOLVED"

        extracted = extract_quantitative_evidence(
            " ".join(filter(None, [qc.claim_or_metric, qc.published_result, qc.recomputed_result, qc.data_used])),
            source_file=qc.data_used,
        )
        if not qc.unit and extracted["units"]:
            qc.unit = extracted["units"][0]
        if not qc.denominator and extracted["denominators"]:
            qc.denominator = extracted["denominators"][0]
        if not qc.confidence_interval and extracted["confidence_intervals"]:
            qc.confidence_interval = extracted["confidence_intervals"][0]
        if not qc.p_value and extracted["p_values"]:
            qc.p_value = extracted["p_values"][0]
        if not qc.sample_size and extracted["sample_sizes"]:
            qc.sample_size = extracted["sample_sizes"][0]
        if not qc.statistical_model and extracted["statistical_models"]:
            qc.statistical_model = "; ".join(extracted["statistical_models"])
        if not qc.associated_table_or_figure and extracted["associated_tables_figures"]:
            qc.associated_table_or_figure = "; ".join(extracted["associated_tables_figures"])
    return dossier


_MODEL_NAME_RE = re.compile(
    r"\b(?:model\s*[A-Z0-9]+|cox(?:\s+proportional\s+hazards)?|logistic\s+regression|linear\s+regression|"
    r"poisson\s+regression|random\s+forest|xgboost|svm|neural\s+network|clinical\s+model|full\s+model|"
    r"baseline\s+model|genetic\s+score|multivariable\s+model|multivariate\s+model|anova|kaplan[-\s]meier)\b",
    re.IGNORECASE,
)


def extract_quantitative_evidence(
    text: str,
    source_file: str = "",
    figure_table: str = "",
) -> dict[str, Any]:
    """Deterministically extract values, units, denominators, CIs, p-values, sample sizes, models, and tables/figures."""
    raw = text or ""
    values = re.findall(r"(?<!\w)-?\d+(?:,\d{3})*(?:\.\d+)?%?", raw)
    units: list[str] = []
    if "%" in raw or re.search(r"\bpercent(?:age)?\b", raw, re.I):
        units.append("%")
    for u in re.findall(r"\b\d+(?:\.\d+)?\s*(mg/dL|mmol/L|years|months|days|kg/m2|bp|kb|mb|cells|reads|patients|participants)\b", raw, re.I):
        if u not in units:
            units.append(u)
    denominators = re.findall(r"\b\d+\s*/\s*\d+\b|\bof\s+\d+(?:,\d{3})*\s+(?:patients|participants|subjects|cases|samples)\b", raw, re.I)
    cis = [
        m.group(0).strip()
        for m in re.finditer(
            r"(?:95%\s*CI[,:\s]*[\(\[]?\s*-?\d+(?:\.\d+)?\s*(?:to|[-–,])\s*-?\d+(?:\.\d+)?\s*[\)\]]?|\(\s*-?\d+(?:\.\d+)?\s*(?:to|[-–,])\s*-?\d+(?:\.\d+)?\s*\))",
            raw,
            re.I,
        )
    ]
    p_values = [
        m.group(0).strip()
        for m in re.finditer(r"\bp\s*(?:value)?\s*[=<>≤≥]\s*(?:0?\.\d+(?:e-?\d+)?|10\^?-?\d+)\b", raw, re.I)
    ]
    sample_sizes = [
        m.group(0).strip()
        for m in re.finditer(r"\bn\s*=\s*\d+(?:,\d{3})*\b|\b\d+(?:,\d{3})*\s+(?:patients|participants|subjects|cases|controls|samples|cells|tumors)\b", raw, re.I)
    ]
    models: list[str] = []
    for m in _MODEL_NAME_RE.finditer(raw):
        label = _WS_RE.sub(" ", m.group(0)).strip()
        if label.lower() not in {x.lower() for x in models}:
            models.append(label)
    tables_figures: list[str] = []
    if figure_table and figure_table.lower() not in {"not identified", "unknown"}:
        tables_figures.append(figure_table)
    for m in re.finditer(r"\b(?:supplementary\s+)?(?:table|fig\.?|figure)\s*[A-Z]?\d+[a-z]?\b", raw, re.I):
        tf = _WS_RE.sub(" ", m.group(0)).strip()
        if tf.lower() not in {x.lower() for x in tables_figures}:
            tables_figures.append(tf)
    if source_file:
        m_src = re.search(r"(?:table|tab|fig|s)[_\s-]*(\d+[a-z]?)", source_file, re.I)
        if m_src:
            tf_src = m_src.group(0).replace("_", " ").strip()
            if tf_src.lower() not in {x.lower() for x in tables_figures}:
                tables_figures.append(tf_src)

    return {
        "values": values,
        "units": units,
        "denominators": denominators,
        "confidence_intervals": cis,
        "p_values": p_values,
        "sample_sizes": sample_sizes,
        "statistical_models": models,
        "associated_tables_figures": tables_figures,
        "model_results": split_model_results(raw) if len(models) >= 2 else [],
    }


def split_model_results(text: str) -> list[dict[str, Any]]:
    """Split a multi-model statement into per-model quantitative result records."""
    clauses = [c.strip() for c in re.split(r"[;.]|\b(?:whereas|while|compared with|vs\.?)\b", text or "", flags=re.I) if c.strip()]
    results: list[dict[str, Any]] = []
    for clause in clauses:
        m = _MODEL_NAME_RE.search(clause)
        if not m:
            continue
        vals = re.findall(r"(?<!\w)-?\d+(?:,\d{3})*(?:\.\d+)?%?", clause)
        p_vals = re.findall(r"\bp\s*[=<>≤≥]\s*(?:0?\.\d+(?:e-?\d+)?|10\^?-?\d+)\b", clause, re.I)
        if vals or p_vals:
            results.append({
                "model": _WS_RE.sub(" ", m.group(0)).strip(),
                "clause": clause,
                "values": vals,
                "p_values": p_vals,
            })
    return results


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
        match_type="literal" if verified else "terms",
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
    r"records|scans|images|tumou?rs|specimens|donors|families|grandparents)\b",
    re.IGNORECASE,
)
_N_EQ_RE = re.compile(r"\b[Nn]\s*=\s*(\d{1,3}(?:,\d{3})+|\d{1,6})\b")
_POP_LABEL_RE = re.compile(
    r"(?<!-)\b(discovery|validation|training|test|primary|secondary|sensitivity|full|overall|matched|"
    r"case|control|screening|asymptomatic|external|internal|subcohort|cohort|arm|group|"
    r"derivation|replication|exploratory)\b",
    re.IGNORECASE,
)
_ANALYSIS_RE = re.compile(
    r"\b(primary|secondary|sensitivity|validation|training|test|discovery|derivation|replication|"
    r"exploratory|subgroup|stratified|adjusted|unadjusted|multivariable|univariable)\s+"
    r"(analysis|model|cohort|set|population|sample|arm|group)\b",
    re.IGNORECASE,
)


def _population_label(context: str, noun: str = "") -> str:
    noun = "" if noun == "not specified" else noun
    match = _POP_LABEL_RE.search(context)
    label = match.group(0).strip(" .,;:").lower() if match else ""
    if noun and noun not in label:
        label = f"{label} {noun}".strip()
    if label:
        return label
    if "patients with" in context.lower():
        idx = context.lower().find("patients with")
        return context[idx : idx + 80].strip(" .,;:")
    return "not specified"


def _sample_noun(match: re.Match[str]) -> str:
    """The group noun the count itself names (``91 controls`` -> ``controls``).

    Used only when no cohort/analysis label is present: the paper's own noun is
    better than ``not specified`` and never invents a population.
    """
    try:
        return str(match.group(2)).strip().lower()
    except (IndexError, TypeError):
        return "not specified"


def find_sample_size_mentions(chunks: Iterable[Any], limit: int = 40) -> list[dict[str, Any]]:
    """Extract every reported N with its exact location and surrounding population context."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for chunk in chunks:
        # PDF text is hard-wrapped; flatten whitespace so a group noun and its
        # count stay in one sentence. The quote still verifies because quote
        # normalization collapses whitespace too.
        text = _WS_RE.sub(" ", getattr(chunk, "text", "") or "")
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
                population = _population_label(context, _sample_noun(match))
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
    """Keep limitations, missing information and system metadata out of documented errors."""
    problems = list(dossier.reporting_gaps.documented_problems)
    limitations = list(dossier.reporting_gaps.experimental_design_limitations)
    missing = list(dossier.reporting_gaps.missing_information)
    kept: list[str] = []

    resolved_samples = bool(dossier.sample_discrepancies) and all(
        record.classification == "clarified" for record in dossier.sample_discrepancies
    )

    def is_resolved_sample_line(text: str) -> bool:
        low = _norm(text)
        return (
            resolved_samples
            and "[critic]" in low
            and any(k in low for k in ("sample size", "sample sizes", "denominator", "n shift"))
        )

    for problem in problems:
        if is_resolved_sample_line(problem):
            continue
        low = _norm(problem)
        if problem.startswith("[Critic]") or (
            any(k in low for k in _LIMITATION_KEYWORDS) and not any(k in low for k in _ERROR_KEYWORDS)
        ):
            limitations.append(problem)
        elif any(k in low for k in _MISSING_KEYWORDS) and not any(k in low for k in _ERROR_KEYWORDS):
            missing.append(problem)
        else:
            kept.append(problem)

    limitations = [item for item in limitations if not is_resolved_sample_line(item)]
    # System metadata is not information missing from the paper.
    missing = [item for item in missing if not _norm(item).startswith("initial prompt context selected")]
    # The supplement notice is regenerated specifically by audit_supplement_references.
    missing = [item for item in missing if "supplementary appendix pdf is unavailable" not in _norm(item)]
    # "No analysis code" appears once as an audit limitation and once in could_not_run.
    if any("no analysis code" in _norm(item) for item in missing):
        missing = [item for item in missing if "no analysis code" not in _norm(item)]
        limitation = "No analysis code was supplied; full computational reproduction cannot be assessed."
        if not any("no analysis code" in _norm(item) for item in dossier.audit_limitations):
            dossier.audit_limitations.append(limitation)
    verified_numbers: set[str] = set()
    for check in dossier.evidence_check or []:
        verified_numbers |= set(re.findall(r"\d+(?:\.\d+)?%?", check.claim_text or ""))
        for citation in [
            *(check.citations or []),
            *[c for sub in (check.subclaims or []) for c in (sub.citations or [])],
        ]:
            if citation.verified:
                verified_numbers |= set(re.findall(r"\d+(?:\.\d+)?%?", citation.evidence_quote or ""))

    def critic_is_grounded(text: str) -> bool:
        """A [Critic] line cannot invent figures absent from the verified evidence."""
        if "[critic]" not in text.lower():
            return True
        numbers = set(re.findall(r"\d+(?:\.\d+)?%?", text))
        return not numbers or numbers <= verified_numbers

    limitations = [item for item in limitations if critic_is_grounded(item)]
    dossier.weaknesses = [item for item in dossier.weaknesses if "no analysis code" not in _norm(item)]
    dossier.strengths = [item for item in dossier.strengths if "no analysis code" not in _norm(item)]
    dossier.data_and_code_check.could_not_run = list(dict.fromkeys(dossier.data_and_code_check.could_not_run))
    dossier.reporting_gaps.documented_problems = list(dict.fromkeys(kept))
    dossier.reporting_gaps.experimental_design_limitations = list(dict.fromkeys(limitations))
    dossier.reporting_gaps.missing_information = list(dict.fromkeys(missing))
    return dossier


_SUPPLEMENT_REFERENCE_PATTERNS = (
    re.compile(r"(?i)supplementary (?:appendix|materials?|information|data|files?)"),
    re.compile(r"(?i)\btable\s+s\d+\b"),
    re.compile(r"(?i)\bfig(?:ure)?\.?\s+s\d+\b"),
    re.compile(r"(?i)extended data"),
    re.compile(r"(?i)supporting information"),
)


def audit_supplement_references(dossier: ReviewDossier, chunks: Iterable[Any]) -> ReviewDossier:
    """Emit a specific missing-supplement note only for referenced, absent material.

    The message names what the paper references and where. If the paper never
    mentions supplementary material, nothing is emitted.
    """
    chunk_list = list(chunks)
    sources = [str(getattr(chunk, "source_file", "") or "") for chunk in chunk_list]
    has_supplement_file = any(re.search(r"(?i)supplement|appendix|supporting", source) for source in sources)
    has_data_tables = any(str(getattr(chunk, "source_type", "")) in {"csv", "excel"} for chunk in chunk_list)

    recorded: set[str] = set()
    additions: list[str] = []
    for chunk in chunk_list:
        text = getattr(chunk, "text", "") or ""
        for pattern in _SUPPLEMENT_REFERENCE_PATTERNS:
            for match in pattern.finditer(text):
                label = match.group(0).strip()
                key = label.lower()
                if key in recorded:
                    continue
                is_table_or_figure = bool(re.search(r"(?i)table|fig", label))
                if has_supplement_file or (is_table_or_figure and has_data_tables):
                    continue
                recorded.add(key)
                page = getattr(chunk, "page", None)
                location = f"p. {page}" if page else f"{chunk.source_file}:L{getattr(chunk, 'line_start', 1) or 1}"
                additions.append(f'The paper references "{label}" ({location}), which is not in the provided folder.')
                if len(recorded) >= 3:
                    break
    dossier.reporting_gaps.missing_information.extend(additions)
    dossier.reporting_gaps.missing_information = list(dict.fromkeys(dossier.reporting_gaps.missing_information))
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
    from decision import classify_metric_comparison

    outcome, reason = classify_metric_comparison(comparison)
    if outcome == "confirmed_discrepancy":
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
    if outcome in {"insufficient_information", "not_comparable"}:
        return Finding(
            finding_type="apparent_discrepancy",
            statement=f"Diferencia no concluyente en '{comparison.published.metric_name or comparison.comparison_id}'.",
            evidence_source=comparison.published.source_location or comparison.recomputed.source_location,
            locations=[x for x in (comparison.published.source_location, comparison.recomputed.source_location) if x],
            severity="low",
            confidence="Low",
            explanation=reason,
            recommended_action="Documentar definición, unidad, denominador, población y método antes de tratar la diferencia como error.",
            origin="deterministic",
        )
    return None


def _finding_from_quantitative(qc: QuantitativeCheck) -> Finding | None:
    from decision import classify_quantitative_check

    outcome, reason = classify_quantitative_check(qc, linked_execution_id=qc.execution_id)
    if outcome == "confirmed_discrepancy":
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
            explanation=f"{reason} {qc.conclusion}".strip(),
            recommended_action="Proporcionar los datos, parámetros o código necesarios para reproducir el resultado.",
            origin="deterministic",
        )
    if outcome in {"insufficient_information", "not_comparable"}:
        # A declared test statistic that a linked deterministic recalculation
        # does not reproduce is more than an unclear metric: report it at
        # medium severity, but never as a confirmed contradiction, because the
        # variance estimator is not necessarily the one the authors used.
        deterministic_statistic = bool(
            qc.execution_id
            and qc.status == "discrepancy"
            and "standard error" in (qc.calculation_method or "").lower()
        )
        return Finding(
            finding_type="apparent_discrepancy",
            statement=qc.claim_or_metric,
            evidence_source=qc.data_used,
            severity="medium" if deterministic_statistic else "low",
            confidence="Medium" if deterministic_statistic else "Low",
            explanation=(
                f"{reason} {qc.conclusion}".strip() if deterministic_statistic else reason
            ),
            recommended_action=(
                "Aclarar el estimador de varianza y el método antes de declarar una discrepancia."
                if deterministic_statistic
                else "Aclarar la métrica, el denominador y el método antes de declarar una discrepancia."
            ),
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
    verified_citations = [c for c in rec.candidate_citations if c.verified]
    # The paper's own abstract/title cannot be the evidence that evidence is absent.
    usable_citations = [
        c
        for c in verified_citations
        if not any(key in (c.location or "").lower() for key in ("abstract", "title"))
    ]
    if verified_citations and not usable_citations:
        return None
    return Finding(
        finding_type="insufficient_evidence",
        statement=f"Sin evidencia verificable para la afirmación: {rec.claim_text[:180]}",
        evidence_source="Búsqueda adicional en todo el artículo, figuras, tablas y suplementos",
        citations=usable_citations,
        severity="low",
        confidence="Low",
        explanation=rec.explanation,
        recommended_action="Solicitar a los autores la fuente exacta o retirar la afirmación.",
        origin="deterministic",
    )


_FINDING_PRIORITY = {
    "confirmed_error": 6,
    "confirmed_contradiction": 6,
    "apparent_discrepancy": 5,
    "not_reproducible": 4,
    "methodological_limitation": 3,
    "missing_information": 2,
    "insufficient_evidence": 1,
}

_NUMERIC_DISCREPANCY_SIGNALS = (
    "rounding",
    "discrepanc",
    "mismatch",
    "does not match",
    "does not equal",
    "inconsistent",
    "contradict",
    "arithmetic error",
    "sum to",
    "sums to",
)

_FINDING_STOPWORDS = {
    "that", "this", "with", "from", "were", "have", "been", "into", "among",
    "than", "study", "paper", "data", "table", "figure", "value", "values",
    "reported", "report", "the", "and", "for", "not", "are", "was", "its",
}


def _finding_numbers(text: str) -> set[str]:
    return set(re.findall(r"(?<!\w)\d+(?:[.,]\d+)?%?", text))


def _finding_tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-záéíóúüñ]{4,}", text.lower())
        if token not in _FINDING_STOPWORDS
    }


def _same_finding_issue(left: Finding, right: Finding) -> bool:
    """Conservative duplicate detection for the same issue under different wording."""
    same_source = bool(left.evidence_source) and left.evidence_source == right.evidence_source
    same_locations = bool(left.locations) and set(left.locations) == set(right.locations)
    if not (same_source or same_locations):
        return False
    shared_numbers = _finding_numbers(left.statement) & _finding_numbers(right.statement)
    if len(shared_numbers) >= 2:
        return True
    left_tokens = _finding_tokens(left.statement)
    right_tokens = _finding_tokens(right.statement)
    if not left_tokens or not right_tokens:
        return False
    similarity = len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
    return similarity >= 0.6


_FINDING_FAMILY = {
    "confirmed_error": "scientific",
    "confirmed_contradiction": "scientific",
    "apparent_discrepancy": "scientific",
    "methodological_limitation": "methodological",
    "missing_information": "documentation",
    "not_reproducible": "reproducibility",
    "insufficient_evidence": "documentation",
}

_SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}


def _stable_finding_id(finding: Finding) -> str:
    """Content-derived finding ID, stable across runs and independent of list order."""
    digest = hashlib.sha256(
        f"{finding.finding_type}|{_norm_key(finding.statement)}".encode("utf-8")
    ).hexdigest()[:8]
    return f"F-{digest}"


def _finding_relation(left: Finding, right: Finding) -> str:
    """Classify two findings as duplicate, related, or independent.

    Findings are never merged only because they share figures or references:
    conflicting numeric signatures force the "related" relation.
    """
    left_norm = _norm_key(left.statement)
    right_norm = _norm_key(right.statement)
    if not left_norm or not right_norm:
        return "independent"
    if left_norm == right_norm:
        return "duplicate"
    if left_norm in right_norm or right_norm in left_norm:
        shorter, longer = sorted((left_norm, right_norm), key=len)
        if len(shorter) / max(len(longer), 1) >= 0.5:
            return "duplicate"

    left_numbers = _finding_numbers(left.statement)
    right_numbers = _finding_numbers(right.statement)
    numbers_conflict = bool(left_numbers and right_numbers and left_numbers != right_numbers)
    left_tokens = _finding_tokens(left.statement)
    right_tokens = _finding_tokens(right.statement)
    if not left_tokens or not right_tokens:
        return "related" if numbers_conflict else "independent"

    similarity = len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
    same_family = _FINDING_FAMILY.get(left.finding_type) == _FINDING_FAMILY.get(right.finding_type)
    if numbers_conflict:
        return "related" if similarity >= 0.35 else "independent"
    if similarity >= 0.6 and same_family:
        return "duplicate"
    if similarity >= 0.35:
        return "related"
    return "independent"


def _merge_finding(target: Finding, incoming: Finding) -> None:
    """Merge a duplicate into the surviving finding without losing evidence."""
    if _FINDING_PRIORITY.get(incoming.finding_type, 0) > _FINDING_PRIORITY.get(target.finding_type, 0):
        target.finding_type = incoming.finding_type
        target.recommended_action = incoming.recommended_action or target.recommended_action
    if _SEVERITY_RANK.get(incoming.severity, 0) > _SEVERITY_RANK.get(target.severity, 0):
        target.severity = incoming.severity
    if len(incoming.statement) > len(target.statement) and _norm_key(target.statement) in _norm_key(incoming.statement):
        target.statement = incoming.statement
    for attr in ("explanation", "evidence_source", "recommended_action"):
        if not getattr(target, attr) and getattr(incoming, attr):
            setattr(target, attr, getattr(incoming, attr))
    target.locations = list(dict.fromkeys([*target.locations, *incoming.locations]))
    existing_citations = {(c.chunk_id, c.evidence_quote) for c in target.citations}
    target.citations.extend(
        c for c in incoming.citations if c.verified and (c.chunk_id, c.evidence_quote) not in existing_citations
    )
    target.affected_claim_ids = list(dict.fromkeys([*target.affected_claim_ids, *incoming.affected_claim_ids]))
    merged_id = incoming.finding_id or _stable_finding_id(incoming)
    if merged_id not in target.merged_finding_ids:
        target.merged_finding_ids.append(merged_id)


def _number_covered(token: str, pool: set[str]) -> bool:
    """Match a numeric token against a pool allowing display rounding and %/fraction."""
    try:
        value = float(token.rstrip("%"))
    except ValueError:
        return True
    is_percent = token.endswith("%")
    decimals = len(token.rstrip("%").split(".")[1]) if "." in token else 0
    tolerance = 0.5 * (10 ** -decimals) + 1e-9
    for other in pool:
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


def _numbers_covered(numbers: set[str], pool: set[str]) -> bool:
    return all(_number_covered(number, pool) for number in numbers)


def _unfounded_percentage_claim(text: str) -> bool:
    """True when two percentages in a statement come from incompatible contexts."""
    matches = list(re.finditer(r"\d+(?:\.\d+)?\s*%", text or ""))
    if len(matches) < 2:
        return False
    contexts = [text[max(0, m.start() - 70) : m.end() + 70] for m in matches[:2]]
    return not contexts_comparable(contexts[0], contexts[1])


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
    if finding.finding_type == "methodological_limitation":
        # A limitation must not absorb a concrete numeric mismatch. Keep the
        # conservative apparent-discrepancy label unless evidence upgrades it.
        low = _norm(finding.statement)
        if any(signal in low for signal in _NUMERIC_DISCREPANCY_SIGNALS):
            finding.finding_type = "apparent_discrepancy"
            finding.explanation = _append_note(
                finding.explanation,
                "Reclasificado de limitación metodológica a discrepancia aparente: el enunciado describe una diferencia numérica concreta.",
            )
    return finding


def _reapply_evidence_floor(dossier: ReviewDossier, chunks_by_id: dict[str, Any]) -> ReviewDossier:
    """Re-apply the abstract/introduction and tabular-statistic caps after recovery.

    Recovery can restore a literal citation and mark a claim Verified after the
    verifier's gate already ran. The same floor must hold on the final dossier,
    otherwise a claim supported only by the paper's own abstract (or by a table
    without the statistic) reappears as Verified.
    """
    from verifier import _asserts_result

    def summary_section(section: str) -> bool:
        low = (section or "").lower()
        return "abstract" in low or "introduction" in low

    def cited_text(citations: list[Any]) -> str:
        return " ".join(
            (chunks_by_id[cit.chunk_id].text if cit.chunk_id in chunks_by_id else "")
            for cit in citations
        ).lower()

    for check in dossier.evidence_check or []:
        entries = [(check, check.citations or [], check.claim_text)]
        entries += [(sub, sub.citations or [], sub.text) for sub in (check.subclaims or [])]
        changed_sub = False
        for entry, citations, text in entries:
            valid = [cit for cit in citations if cit.verified]
            if not valid or entry.verdict != "Verified":
                continue
            sections = [
                (chunks_by_id[cit.chunk_id].section or "")
                for cit in valid
                if cit.chunk_id in chunks_by_id
            ]
            if _asserts_result(text) and sections and all(summary_section(s) for s in sections):
                entry.verdict = "Cannot be assessed"
                if hasattr(entry, "scientific_status"):
                    entry.scientific_status = "INSUFFICIENT_EVIDENCE"
                entry.rationale = f"{entry.rationale} [El resumen/introducción no es evidencia de los resultados.]"
                changed_sub = changed_sub or entry is not check
                continue
            asserts_significance = any(
                key in (text or "").lower()
                for key in ("significant", "p-value", "p value", "p<", "p <", "p=")
            )
            if not asserts_significance:
                continue
            sources = [
                chunks_by_id[cit.chunk_id].source_type
                for cit in valid
                if cit.chunk_id in chunks_by_id
            ]
            evidence_text = cited_text(valid)
            has_statistic = any(
                token in evidence_text
                for token in ("z=", "z =", "chi", "p=", "p <", "p<", "fisher", "odds ratio", "hazard ratio")
            )
            if sources and all(source in {"csv", "excel"} for source in sources) and not has_statistic:
                entry.verdict = "Cannot be assessed"
                if hasattr(entry, "scientific_status"):
                    entry.scientific_status = "INSUFFICIENT_EVIDENCE"
                entry.rationale = f"{entry.rationale} [La tabla citada no contiene el estadístico de significación.]"
                changed_sub = changed_sub or entry is not check
        if changed_sub and check.subclaims:
            _rollup_composite_verdict(check)
    return dossier


_TABLE_LABEL_RE = re.compile(r"\b(?:table|tabla)\s+([0-9]+[A-Za-z]?)\b", re.IGNORECASE)
_CAPTION_COUNT_RE = re.compile(
    r"\b(\d+)\s+(patients|subjects|participants|cases|individuals)\b", re.IGNORECASE
)
_CAPTION_FAMILY_RE = re.compile(r"\b(\d+)\s+families\b", re.IGNORECASE)
_CHROMOSOME_HEADER_RE = re.compile(r"(?:^|_)(?:chromosomes?|n|count)$", re.IGNORECASE)


def _table_label_for_check(check: QuantitativeCheck) -> str:
    """Human-readable table label declared by a deterministic check."""
    label = (check.associated_table_or_figure or "").strip()
    if not label:
        match = _TABLE_LABEL_RE.search(check.claim_or_metric or "")
        if match:
            label = f"Table {match.group(1)}"
    if not label:
        return ""
    match = _TABLE_LABEL_RE.search(label)
    return f"Table {match.group(1)}" if match else label


def _table_chunk_for_check(check: QuantitativeCheck, chunks: list[Any]) -> Any | None:
    """Find the supplied data chunk the check used, never a free-text guess."""
    data_used = (check.data_used or "").strip()
    if not data_used:
        return None
    wanted = Path(data_used.replace("\\", "/")).name
    for chunk in chunks:
        if getattr(chunk, "source_type", "") not in {"csv", "excel"}:
            continue
        if Path(str(getattr(chunk, "source_file", "")).replace("\\", "/")).name == wanted:
            return chunk
    return None


def _table_caption(
    label: str, chunks: list[Any]
) -> tuple[Any | None, str, str]:
    """Locate a literal caption that states the table's patient/family counts."""
    for chunk in chunks:
        if not getattr(chunk, "page", None):
            continue
        lines = (chunk.text or "").splitlines()
        label_index = next(
            (index for index, line in enumerate(lines) if re.search(rf"\b{re.escape(label)}\b", line, re.IGNORECASE)),
            None,
        )
        if label_index is None:
            continue
        for end in range(label_index, min(label_index + 5, len(lines))):
            quote = "\n".join(lines[label_index : end + 1])
            patients = _CAPTION_COUNT_RE.search(quote)
            families = _CAPTION_FAMILY_RE.search(quote)
            if patients and families and verify_quote_in_chunk(quote, chunk):
                return chunk, quote, f"{patients.group(1)} {patients.group(2)} from {families.group(1)} families"
        # A PDF caption may not repeat the table label on the same line as the
        # counts; accept a literal nearby line, never a distant table.
        for index in range(max(0, label_index - 2), min(len(lines), label_index + 8)):
            line = lines[index]
            patients = _CAPTION_COUNT_RE.search(line)
            families = _CAPTION_FAMILY_RE.search(line)
            if patients and families and verify_quote_in_chunk(line, chunk):
                return chunk, line, f"{patients.group(1)} {patients.group(2)} from {families.group(1)} families"
    return None, "", ""


def _table_groups(header: list[str]) -> list[tuple[str, int, int | None]]:
    """Pair frequency columns with their chromosome/count columns."""
    groups: list[tuple[str, int, int | None]] = []
    lower = [name.strip().lower() for name in header]
    for index, name in enumerate(lower):
        match = re.match(r"(.+?)(?:_frequency| frequency)$", name)
        if not match:
            continue
        base = match.group(1).strip(" _")
        if not base:
            continue
        count_index = next(
            (
                other
                for other, candidate in enumerate(lower)
                if other != index
                and candidate.startswith(base)
                and _CHROMOSOME_HEADER_RE.search(candidate)
            ),
            None,
        )
        if count_index is None:
            count_index = next(
                (
                    other
                    for other, candidate in enumerate(lower)
                    if other != index and candidate == f"{base}_chromosomes"
                ),
                None,
            )
        groups.append((base.replace("_", " "), index, count_index))
    return groups


def _table_claim_text(
    label: str, table_text: str, caption_phrase: str
) -> tuple[str, bool]:
    """Build a faithful, readable summary of a supplied tabular chunk."""
    rows = [row for row in csv.reader(io.StringIO(table_text or "")) if any(cell.strip() for cell in row)]
    if len(rows) < 2:
        return "", False
    header, data = rows[0], rows[1:]
    groups = _table_groups(header)
    parts: list[str] = []
    for group_label, frequency_index, count_index in groups:
        values: list[tuple[str, str, str]] = []
        for row in data:
            if len(row) <= frequency_index:
                continue
            row_label = (row[0] or "").strip()
            frequency = (row[frequency_index] or "").strip()
            if not frequency:
                continue
            count = (row[count_index] or "").strip() if count_index is not None and len(row) > count_index else ""
            values.append((row_label, frequency, count))
        if not values:
            continue
        counts = {count for _, _, count in values if count}
        if len(counts) == 1:
            body = ", ".join(f"{row_label} {frequency}" for row_label, frequency, _ in values)
            body += f" (n = {next(iter(counts))} chromosomes)"
        else:
            body = ", ".join(
                f"{row_label} {frequency}" + (f" (n = {count} chromosomes)" if count else "")
                for row_label, frequency, count in values
            )
        parts.append(f"{group_label}: {body}")
    if parts:
        text = f"{label}{f' ({caption_phrase})' if caption_phrase else ''} reports " + "; ".join(parts) + "."
        return text, True
    # Generic fallback for a table without frequency/chromosome pairs: list the
    # literal cells so the claim never invents a relationship between columns.
    body = "; ".join(", ".join(cell.strip() for cell in row if cell.strip()) for row in data)
    fields = ", ".join(name.strip().replace("_", " ") for name in header if name.strip())
    text = f"{label}{f' ({caption_phrase})' if caption_phrase else ''} reports {fields}: {body}."
    return text, True


def _claim_cites_table(
    claim: ClaimCheck,
    label: str,
    table_chunk: Any,
    caption_chunk: Any | None,
    table_text: str,
) -> bool:
    """Whether an existing claim actually cites this table's data or caption.

    A PDF chunk may contain the table caption and unrelated prose (for example,
    a paragraph about tissue localization). Sharing that chunk ID alone does
    not mean the claim already covers the table; the accepted quote and claim
    text must point to its label, values, or sample-size caption.
    """
    claim_text = _norm_key(claim.claim_text or "")
    rows = [row for row in csv.reader(io.StringIO(table_text or "")) if row]
    caption_id = getattr(caption_chunk, "chunk_id", "") if caption_chunk is not None else ""
    for citation in claim.citations or []:
        if not citation.verified:
            continue
        quote = citation.evidence_quote or ""
        quote_norm = _norm_key(quote)
        if citation.chunk_id == getattr(table_chunk, "chunk_id", ""):
            if _norm_key(label) in claim_text and _norm_key(label) in quote_norm:
                return True
            # A result claim may name a row and quote its exact numeric cells
            # without saying "Table 1". Require a row label and a value to
            # occur in both the claim and accepted quote.
            for row in rows[1:]:
                if not row:
                    continue
                row_label = _norm_key(row[0])
                if not row_label or row_label not in claim_text or row_label not in quote_norm:
                    continue
                if any(
                    _norm_key(value) in claim_text and _norm_key(value) in quote_norm
                    for value in row[1:]
                    if value.strip()
                ):
                    return True
        elif caption_id and citation.chunk_id == caption_id:
            if _norm_key(label) not in quote_norm:
                continue
            patient_count = _CAPTION_COUNT_RE.search(quote)
            family_count = _CAPTION_FAMILY_RE.search(quote)
            if patient_count and family_count:
                if (
                    patient_count.group(1) in claim_text
                    and family_count.group(1) in claim_text
                ):
                    return True
            if _norm_key(label) in claim_text:
                return True
    return False


def add_main_table_claims(dossier: ReviewDossier, chunks: Iterable[Any]) -> ReviewDossier:
    """Add one verified descriptive claim for each main data table.

    The reviewer is asked to cover main tables, but a table can be left only in
    the deterministic checks. This pass turns a supplied CSV/Excel table that a
    verified structural check already used into a claim whose text is a faithful
    transcription of that table, with literal citations. It never infers a
    result the table does not contain and skips tables a claim already cites.
    """
    chunk_list = list(chunks)
    next_number = max((claim.claim_number for claim in dossier.evidence_check or []), default=0) + 1
    for check in dossier.data_and_code_check.quantitative_checks or []:
        if check.status != "verified":
            continue
        label = _table_label_for_check(check)
        if not label:
            continue
        table_chunk = _table_chunk_for_check(check, chunk_list)
        if table_chunk is None:
            continue
        table_text = table_chunk.text or ""
        caption_chunk, caption_quote, caption_phrase = _table_caption(label, chunk_list)
        if any(
            _claim_cites_table(claim, label, table_chunk, caption_chunk, table_text)
            for claim in dossier.evidence_check or []
        ):
            continue
        claim_text, ok = _table_claim_text(label, table_text, caption_phrase)
        if not ok or not verify_quote_in_chunk(table_text, table_chunk):
            continue
        citations = [
            _citation_for_quote(
                table_chunk,
                table_text,
                "Tabla de resultados suministrada; los valores se citan literalmente.",
            )
        ]
        if caption_chunk is not None and caption_quote:
            citations.append(
                _citation_for_quote(caption_chunk, caption_quote, "Pie de tabla con el tamaño de la serie.")
            )
        citations = [citation for citation in citations if citation.verified]
        if not citations:
            continue
        claim = ClaimCheck(
            claim_id=f"C{next_number}",
            claim_number=next_number,
            claim_text=claim_text,
            verdict="Verified",
            scientific_status="SUPPORTED",
            citation_verification_status="verified",
            rationale=(
                "Transcripción determinista de la tabla suministrada; el claim no añade "
                "ninguna inferencia y cada valor está respaldado por una cita literal."
            ),
            citations=citations,
        )
        dossier.evidence_check.append(claim)
        if claim_text not in (dossier.main_claims or []):
            dossier.main_claims.append(claim_text)
        next_number += 1
    return dossier


_SAMPLE_NOUN = r"(?:families|patients|subjects|participants|cases|individuals|children|adults|women|men)"
_SAMPLE_SPLIT_RE = re.compile(
    rf"\b(?:in\s+)?(\d+)\s+of\s+(?:the\s+)?(?:\d+\s+)?(?P<noun>{_SAMPLE_NOUN})\b"
    rf"(?P<left>[^.;]{{0,180}}?)\band\s+(?:in\s+)?(\d+)\s+of\s+(?:the\s+)?(?:\d+\s+)?{_SAMPLE_NOUN}\b"
    rf"(?P<right>[^.;]{{0,180}})",
    re.IGNORECASE | re.DOTALL,
)
_SAMPLE_LABEL_RE = re.compile(r"\b([a-z]+(?:-[a-z]+)?)\s+(?:type|onset|disease|group)\b", re.IGNORECASE)


def _sentence_around(text: str, start: int, end: int) -> str:
    """Literal sentence that contains a reported split, with OCR line breaks intact."""
    left = max(
        text.rfind(".", 0, start),
        text.rfind("!", 0, start),
        text.rfind("?", 0, start),
        text.rfind("\n\n", 0, start),
    )
    right_candidates = [position for position in (text.find(".", end), text.find("!", end), text.find("?", end)) if position != -1]
    right = min(right_candidates) if right_candidates else len(text) - 1
    return text[left + 1 : right + 1].strip()


def _sample_split_label(part: str) -> str:
    """Extract a subgroup label such as late-onset or early-onset from a clause."""
    for match in _SAMPLE_LABEL_RE.finditer(part or ""):
        label = match.group(1).lower()
        tail = (part or "")[match.end(1) :].lstrip()
        if tail.lower().startswith("onset") and not label.endswith("-onset"):
            label = f"{label}-onset"
        if label in {"the", "was", "of", "with", "and", "disease", "type", "onset", "mean", "age"}:
            continue
        if len(label) < 3:
            continue
        return label
    return ""


def add_sample_composition_claims(dossier: ReviewDossier, chunks: Iterable[Any]) -> ReviewDossier:
    """Add a verified claim for an explicit "N of the sample ... and M ..." split.

    Method sections often report the composition of the sample (for example,
    onset subgroups) in one sentence. If the reviewer does not turn that into a
    claim, the split is invisible in the dossier. This pass transcribes the
    reported counts and labels with a literal citation; it never infers a
    subgroup that the sentence does not state.
    """
    chunk_list = list(chunks)
    existing_text = " ".join(claim.claim_text.lower() for claim in dossier.evidence_check or [])
    next_number = max((claim.claim_number for claim in dossier.evidence_check or []), default=0) + 1
    added = 0
    for chunk in chunk_list:
        if getattr(chunk, "source_type", "") not in {"pdf", "text"}:
            continue
        text = chunk.text or ""
        for match in _SAMPLE_SPLIT_RE.finditer(text):
            first_count, noun, left, second_count, right = (
                match.group(1),
                match.group(2),
                match.group(3),
                match.group(4),
                match.group(5),
            )
            if first_count == second_count:
                continue
            if first_count in existing_text and second_count in existing_text and noun.lower() in existing_text:
                continue
            sentence = _sentence_around(text, match.start(), match.end())
            if not sentence or not verify_quote_in_chunk(sentence, chunk):
                continue
            left_label = _sample_split_label(left)
            right_label = _sample_split_label(right)
            if left_label and right_label:
                claim_text = (
                    f"The study sample includes {first_count} {noun} with {left_label} disease "
                    f"and {second_count} {noun} with {right_label} disease."
                )
            else:
                claim_text = f"The paper reports the sample composition: {sentence}"
            citation = _citation_for_quote(
                chunk,
                sentence,
                "Composición muestral reportada literalmente.",
            )
            if not citation.verified:
                continue
            claim = ClaimCheck(
                claim_id=f"C{next_number}",
                claim_number=next_number,
                claim_text=claim_text,
                verdict="Verified",
                scientific_status="SUPPORTED",
                citation_verification_status="verified",
                rationale=(
                    "Transcripción determinista de una división muestral explícita; "
                    "los conteos y las etiquetas se citan literalmente y no se infiere ningún grupo."
                ),
                citations=[citation],
            )
            dossier.evidence_check.append(claim)
            if claim_text not in (dossier.main_claims or []):
                dossier.main_claims.append(claim_text)
            existing_text = f"{existing_text} {claim_text.lower()}"
            next_number += 1
            added += 1
            if added >= 3:
                return dossier
    return dossier


_CONTROL_MATCH_RE = re.compile(
    r"\b(?:age|sex|gender|race|ethnicity|bmi|weight)[\s-]*matched\b",
    re.IGNORECASE,
)
_CONTROL_DEFINITION_RE = re.compile(
    r"\bcontrols\b[^.]{0,200}\b(?:were|are|consisted of|comprised|included)\b[^.]{0,320}",
    re.IGNORECASE,
)
_CONTROL_SOURCE_RE = re.compile(
    r"\b(?:grandparent|parent|sibling|subject|participant|individual|people|person|"
    r"volunteer|donor|registry|cohort|population|unrelated|healthy)\b",
    re.IGNORECASE,
)
_SIMPLEX_SUM_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9_ ]*?)\s+sum\s*=\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_SIMPLEX_VALUE_LABEL_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*\(([^)]+)\)",
)
_SIMPLEX_LABEL_VALUE_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9_ '’/-]*?)\s*[:=]\s*(\d+(?:\.\d+)?)",
)


def _simplex_sums(text: str) -> list[tuple[str, float]]:
    """Parse the alternative shapes the deterministic sum check can emit."""
    found: list[tuple[str, float]] = []
    for match in _SIMPLEX_SUM_RE.finditer(text or ""):
        found.append((match.group(1).strip(" ;"), float(match.group(2))))
    if found:
        return found
    for match in _SIMPLEX_VALUE_LABEL_RE.finditer(text or ""):
        found.append((match.group(2).strip(), float(match.group(1))))
    if found:
        return found
    for match in _SIMPLEX_LABEL_VALUE_RE.finditer(text or ""):
        label = match.group(1).strip()
        found.append(("" if label.lower() in {"sum", "total"} else label, float(match.group(2))))
    if found:
        return found
    for match in re.finditer(r"\bsum\s*=\s*(\d+(?:\.\d+)?)", text or "", re.IGNORECASE):
        found.append(("", float(match.group(1))))
    return found


def _csv_columns_matching_sum(text: str, target: float) -> list[str]:
    """Identify numeric CSV columns whose values produce a reported sum."""
    try:
        reader = csv.DictReader(io.StringIO(text or ""))
        rows = list(reader)
    except (csv.Error, TypeError):
        return []
    if not reader.fieldnames or not rows:
        return []
    matches: list[str] = []
    for field in reader.fieldnames:
        values: list[float] = []
        for row in rows:
            raw = (row.get(field) or "").strip()
            try:
                values.append(float(raw))
            except ValueError:
                values = []
                break
        if values and abs(sum(values) - target) <= 1e-9:
            matches.append(field)
    return matches


def _finding_statement_exists(dossier: ReviewDossier, *needles: str) -> bool:
    """Whether an existing finding already covers the same keywords."""
    for finding in dossier.findings or []:
        low = _norm(finding.statement)
        if all(needle in low for needle in needles):
            return True
    return False


def _control_quote(chunk: Any, match: re.Match[str]) -> str:
    """Short literal window around a matching phrase, without cutting words."""
    text = chunk.text or ""
    start = max(0, match.start() - 25)
    end = min(len(text), match.end() + 35)
    while start > 0 and text[start - 1] not in " \n\t":
        start -= 1
    while end < len(text) and text[end] not in " \n\t":
        end += 1
    quote = text[start:end].strip()
    return quote or match.group(0)


def add_deterministic_findings(dossier: ReviewDossier, chunks: Iterable[Any]) -> ReviewDossier:
    """Add low-severity findings that a text-only reviewer often misses.

    Two generic checks are intentionally conservative:

    * an abstract that describes controls with a matching variable while the
      Methods define the control sample without repeating that criterion;
    * a reported table whose printed proportions sum to 1 within rounding but
      not exactly, so the rounding is visible to the reader.

    Neither check calls the paper wrong. They record a documentation or
    rounding observation with literal citations, leaving the interpretation to
    the author response.
    """
    chunk_list = list(chunks)

    if not _finding_statement_exists(dossier, "control", "match"):
        abstract_chunk: Any | None = None
        abstract_match: re.Match[str] | None = None
        for chunk in chunk_list:
            section = (getattr(chunk, "section", "") or "").lower()
            location = (_location(chunk) or "").lower()
            if "abstract" not in section and "abstract" not in location:
                continue
            match = _CONTROL_MATCH_RE.search(chunk.text or "")
            if match:
                window = (chunk.text or "")[max(0, match.start() - 140) : match.end() + 140].lower()
                if "control" in window:
                    abstract_chunk, abstract_match = chunk, match
                    break
        if abstract_chunk is not None and abstract_match is not None:
            property_phrase = _WS_RE.sub(" ", abstract_match.group(0)).strip()
            for chunk in chunk_list:
                section = (getattr(chunk, "section", "") or "").lower()
                location = (_location(chunk) or "").lower()
                if "abstract" in section or "abstract" in location:
                    continue
                for definition in _CONTROL_DEFINITION_RE.finditer(chunk.text or ""):
                    sentence = _sentence_around(chunk.text or "", definition.start(), definition.end())
                    if not sentence or not _CONTROL_SOURCE_RE.search(sentence):
                        continue
                    context = (chunk.text or "")[
                        max(0, definition.start() - 240) : definition.end() + 240
                    ]
                    if _CONTROL_MATCH_RE.search(context):
                        continue
                    methods_label = re.sub(
                        r"(?i)^controls(?:\s+used\s+in\s+the\s+study)?\s+"
                        r"(?:were|are|consisted\s+of|comprised|included)\s+",
                        "",
                        sentence,
                    ).strip().rstrip(".")
                    methods_label = _WS_RE.sub(" ", methods_label)
                    if not methods_label:
                        continue
                    abstract_quote = _control_quote(abstract_chunk, abstract_match)
                    abstract_citation = _citation_for_quote(
                        abstract_chunk,
                        abstract_quote,
                        "El resumen describe el grupo control con un criterio de emparejamiento.",
                    )
                    methods_citation = _citation_for_quote(
                        chunk,
                        sentence,
                        "Los Métodos definen el grupo control sin repetir ese criterio.",
                    )
                    if not (abstract_citation.verified and methods_citation.verified):
                        continue
                    statement = (
                        f"The abstract describes controls as {property_phrase}, but the Methods "
                        f"define them as {methods_label} without stating the matching criterion."
                    )
                    dossier.findings.append(
                        Finding(
                            finding_id=_stable_finding_id(
                                Finding(
                                    finding_type="methodological_limitation",
                                    statement=statement,
                                )
                            ),
                            finding_type="methodological_limitation",
                            statement=statement,
                            evidence_source=(
                                f"{abstract_chunk.source_file} {_location(abstract_chunk)} vs "
                                f"{chunk.source_file} {_location(chunk)}"
                            ),
                            locations=[
                                f"{abstract_chunk.source_file} {_location(abstract_chunk)}",
                                f"{chunk.source_file} {_location(chunk)}",
                            ],
                            citations=[abstract_citation, methods_citation],
                            severity="low",
                            confidence="Medium",
                            explanation=(
                                "The two descriptions are not necessarily contradictory, but the "
                                "control definition does not record the matching variable used in the "
                                "abstract. Readers cannot tell whether matching was applied."
                            ),
                            recommended_action=(
                                "Reconcile the control description and state the matching variables "
                                "in the control definition."
                            ),
                            origin="deterministic",
                        )
                    )
                    question = (
                        f"How were the controls described as {property_phrase.lower()} when the Methods "
                        f"identify them as {methods_label}? Please state the control ages and matching criteria."
                    )
                    dossier.questions_for_authors.append(question)
                    break
                else:
                    continue
                break

    if not _finding_statement_exists(dossier, "sum", "round"):
        added = 0
        seen: set[tuple[str, str, float]] = set()
        for check in dossier.data_and_code_check.quantitative_checks:
            if "sum" not in (check.claim_or_metric or "").lower():
                continue
            for label, value in _simplex_sums(check.recomputed_result or ""):
                if not (0.97 <= value <= 1.03) or abs(value - 1.0) < 1e-9:
                    continue
                if abs(value - 1.0) > 0.011:
                    continue
                chunk = next(
                    (
                        candidate
                        for candidate in chunk_list
                        if getattr(candidate, "source_file", "") == check.data_used
                    ),
                    None,
                )
                if chunk is None or getattr(chunk, "source_type", "") != "csv":
                    continue
                labels = [label] if label else _csv_columns_matching_sum(chunk.text or "", value)
                if not label and len(labels) != 1:
                    continue
                for column_label in labels:
                    label_text = re.sub(
                        r"\s+frequenc(?:y|ies)$", "", column_label.replace("_", " ").strip(), flags=re.IGNORECASE
                    )
                    if not label_text or label_text.lower() in {"sum", "total"}:
                        continue
                    signature = (check.associated_table_or_figure or "", label_text, value)
                    if signature in seen:
                        continue
                    seen.add(signature)
                    quote = (chunk.text or "").strip()
                    if not quote or not verify_quote_in_chunk(quote, chunk):
                        continue
                    citation = _citation_for_quote(
                        chunk,
                        quote,
                        "CSV header and values used to identify the rounded column sum.",
                    )
                    if not citation.verified:
                        continue
                    table = check.associated_table_or_figure or "The reported table"
                    statement = (
                        f"{table} {label_text} values sum to {value:g}, consistent with "
                        "rounding of the printed values."
                    )
                    dossier.findings.append(
                        Finding(
                            finding_id=_stable_finding_id(
                                Finding(
                                    finding_type="apparent_discrepancy",
                                    statement=statement,
                                )
                            ),
                            finding_type="apparent_discrepancy",
                            statement=statement,
                            evidence_source=check.data_used,
                            locations=[check.data_used],
                            citations=[citation],
                            severity="low",
                            confidence="High",
                            explanation=(
                                "The printed proportions add to a value just below one; this is a "
                                "rounding difference, not a substantive numerical error."
                            ),
                            recommended_action=(
                                "No correction is required; note the rounding if the table is reproduced."
                            ),
                            origin="deterministic",
                        )
                    )
                    added += 1
                    if added >= 2:
                        break
                if added >= 2:
                    break
            if added >= 2:
                break

    return dossier


def apply_reported_statistics(
    dossier: ReviewDossier,
    chunks: Iterable[Any],
    assets: dict[str, object],
) -> None:
    """Ground the LLM-extracted statistic inputs and hand them to the dispatcher.

    The model only transcribes figures; the recomputation, the possible
    inconsistency and the estimator question are produced deterministically.
    A quote that is not literal in an indexed chunk is discarded.
    """
    from dispatch import collect, dispatch_reported_statistics
    from verifier import verify_quote_in_chunk

    chunk_list = list(chunks)
    grounded: list[tuple[Any, str]] = []
    for item in dossier.reported_statistics or []:
        quote = (item.evidence_quote or "").strip()
        if not quote:
            continue
        chunk = next((candidate for candidate in chunk_list if verify_quote_in_chunk(quote, candidate)), None)
        if chunk is None:
            continue
        grounded.append((item, f"{chunk.source_file} {_location(chunk)}"))
    for item, source in grounded:
        collect(assets, dispatch_reported_statistics([item], source=source))


def classify_findings(dossier: ReviewDossier) -> ReviewDossier:
    """Build a single, classified findings register without mixing limitations and errors."""
    from decision import classify_metric_comparison, classify_quantitative_check

    confirmed_records: list[set[str]] = []
    for comparison in dossier.metric_comparisons:
        outcome, _ = classify_metric_comparison(comparison)
        if outcome == "confirmed_discrepancy":
            confirmed_records.append(
                set(re.findall(r"\d+(?:\.\d+)?%?", f"{comparison.published.value} {comparison.recomputed.value}"))
            )
    for qc in dossier.data_and_code_check.quantitative_checks:
        outcome, _ = classify_quantitative_check(qc, linked_execution_id=qc.execution_id)
        if outcome == "confirmed_discrepancy":
            confirmed_records.append(
                set(re.findall(r"\d+(?:\.\d+)?%?", f"{qc.published_result} {qc.recomputed_result}"))
            )
    has_simplex_check = any(
        "columns sum to one" in qc.claim_or_metric.lower()
        for qc in dossier.data_and_code_check.quantitative_checks
    )
    undeclared_se_z_checks = [
        qc
        for qc in dossier.data_and_code_check.quantitative_checks
        if (
            qc.status == "discrepancy"
            and qc.comparability == "not_equivalent"
            and "standard error" in (qc.calculation_method or "").lower()
        )
    ]

    def keep_finding(finding: Finding) -> bool:
        """Keep only discrepancies that are same-magnitude and traceable to a confirmed result."""
        # A reviewer may label a Z mismatch as a confirmed error even when the
        # deterministic check explicitly says the variance estimator is
        # undeclared. Keep the linked quantitative check as the authoritative
        # medium apparent discrepancy and remove the reviewer duplicate.
        finding_text = " ".join(
            (finding.statement, finding.explanation, finding.evidence_source)
        )
        finding_numbers = set(re.findall(r"\d+(?:\.\d+)?%?", finding_text))
        if (
            undeclared_se_z_checks
            and finding.finding_type in {"confirmed_error", "confirmed_contradiction", "apparent_discrepancy"}
            and re.search(r"\b(?:z|z-test|z statistic|statistic)\b", finding_text, re.IGNORECASE)
            and (
                len(undeclared_se_z_checks) == 1 and not finding_numbers
                or any(
                    finding_numbers.intersection(
                        re.findall(
                            r"\d+(?:\.\d+)?%?",
                            f"{qc.published_result} {qc.recomputed_result}",
                        )
                    )
                    for qc in undeclared_se_z_checks
                )
            )
        ):
            return False
        if "columns sum to one" in finding.statement.lower() and not has_simplex_check:
            return False
        # An "absence of evidence" finding cannot rest on the very abstract/title
        # citation it says is insufficient.
        if (
            finding.finding_type == "insufficient_evidence"
            and finding.citations
            and all(
                "abstract" in (citation.location or "").lower() or "title" in (citation.location or "").lower()
                for citation in finding.citations
            )
            and "sin evidencia verificable" in finding.statement.lower()
        ):
            return False
        if finding.finding_type not in {"confirmed_error", "confirmed_contradiction", "apparent_discrepancy"}:
            return True
        if _unfounded_percentage_claim(finding.statement):
            return False
        if finding.finding_type == "apparent_discrepancy" and not any(
            key in finding.statement.lower() for key in ("rounding", "redondeo")
        ):
            numbers = set(re.findall(r"\d+(?:\.\d+)?%?", finding.statement))
            if len(numbers) >= 2 and not any(
                _numbers_covered(numbers, record) for record in confirmed_records
            ):
                return False
        return True

    findings: list[Finding] = [finding for finding in dossier.findings if keep_finding(finding)]
    claims_by_id = {c.claim_id or f"C{c.claim_number}": c for c in dossier.evidence_check}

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
        claim = claims_by_id.get(rec.claim_id)
        if claim is not None and (
            claim.verdict == "Verified"
            or any(cit.claim_supported for cit in (claim.citations or []))
        ):
            continue  # a claim with accepted evidence is not "without verifiable evidence"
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
        candidate_finding = Finding(
            finding_type=ftype,  # type: ignore[arg-type]
            statement=problem,
            evidence_source="reporting_gaps",
            severity="low",
            confidence="Low",
            origin="reviewer",
        )
        if not keep_finding(candidate_finding):
            continue
        findings.append(candidate_finding)

    # Deduplicate semantically so one issue cannot appear twice under two
    # labels, while keeping independently worded findings separate.
    deduped: list[Finding] = []
    related_pairs: list[tuple[int, int]] = []
    for finding in findings:
        if not finding.statement.strip():
            continue
        finding = _validated_finding(finding)
        duplicate_index: int | None = None
        related_indexes: list[int] = []
        for idx, existing in enumerate(deduped):
            relation = _finding_relation(existing, finding)
            if relation == "duplicate":
                duplicate_index = idx
                break
            if relation == "related":
                related_indexes.append(idx)
        if duplicate_index is not None:
            _merge_finding(deduped[duplicate_index], finding)
            continue
        new_index = len(deduped)
        deduped.append(finding)
        for idx in related_indexes:
            related_pairs.append((idx, new_index))

    # Stable unique IDs derived from final content (not list position).
    used_ids: dict[str, int] = {}
    for finding in deduped:
        base = _stable_finding_id(finding)
        used_ids[base] = used_ids.get(base, 0) + 1
        finding.finding_id = base if used_ids[base] == 1 else f"{base}-{used_ids[base]}"
    for left_idx, right_idx in related_pairs:
        left, right = deduped[left_idx], deduped[right_idx]
        if right.finding_id not in left.related_finding_ids:
            left.related_finding_ids.append(right.finding_id)
        if left.finding_id not in right.related_finding_ids:
            right.related_finding_ids.append(left.finding_id)
        if left.resolution_status == "open":
            left.resolution_status = "related"
        if right.resolution_status == "open":
            right.resolution_status = "related"
    deduped.sort(
        key=lambda f: (-_SEVERITY_RANK.get(f.severity, 0), -_FINDING_PRIORITY.get(f.finding_type, 0), f.finding_id)
    )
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


_OUTCOME_TO_VERIFICATION_STATUS = {
    "consistent": "satisfactory",
    "confirmed_discrepancy": "discrepancy",
    "not_comparable": "inconclusive",
    "insufficient_information": "inconclusive",
    "not_performed": "not_performed",
    "execution_error": "execution_error",
}


def _status_to_outcome(status: str) -> str:
    """Inverse mapping for deterministic lines that only carry a status."""
    return {
        "satisfactory": "consistent",
        "discrepancy": "confirmed_discrepancy",
        "inconclusive": "insufficient_information",
        "not_performed": "not_performed",
        "execution_error": "execution_error",
    }.get(status, "insufficient_information")


def sanitize_published_results(dossier: ReviewDossier) -> ReviewDossier:
    """Never present a recomputed value as the published one.

    The reviewer sometimes writes "Same as recomputed" in ``published_result``.
    That hides whether a published figure exists, so it is replaced by an
    explicit "not documented" and the comparison becomes uncertain.
    """
    placeholders = {
        "same as recomputed",
        "same as calculated",
        "igual al recalculado",
        "same as above",
        "idem",
    }
    for qc in dossier.data_and_code_check.quantitative_checks:
        if (qc.published_result or "").strip().lower() in placeholders:
            qc.published_result = "No documentado en la fuente"
            if qc.comparability == "equivalent":
                qc.comparability = "uncertain"
            qc.comparability_reason = (
                f"{qc.comparability_reason} El valor publicado no estaba documentado de forma independiente.".strip()
            )
    return dossier


def _drop_inapplicable_checks(dossier: ReviewDossier) -> ReviewDossier:
    """Remove a "columns sum to one" check when the table was not a distribution."""
    kept = []
    for qc in dossier.data_and_code_check.quantitative_checks:
        low = f"{qc.claim_or_metric} {qc.conclusion}".lower()
        if "columns sum to one" in low and ("do not sum" in low or "no suman" in low):
            continue
        kept.append(qc)
    dossier.data_and_code_check.quantitative_checks = kept
    return dossier


def build_verification_register(dossier: ReviewDossier, assets: dict[str, object]) -> ReviewDossier:
    """Build a complete ledger with per-category counts and one inspectable record per check."""
    from decision import classify_metric_comparison, classify_quantitative_check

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
        outcome: str = "",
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
                outcome=outcome,
            )
        )

    for item in _as_list(assets.get("csv_checks")):
        text = str(item)
        add("structural", "informational", text, method="inventario CSV", source=_source_from_text(text))
    for item in _as_list(assets.get("excel_checks")):
        text = str(item)
        add("structural", "informational", text, method="inventario Excel", source=_source_from_text(text))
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
        low = text.lower()
        no_code = "no analysis code" in low
        if no_code:
            category, status, ftype = "computational", "not_performed", "insufficient_evidence"
        elif "r data" in low or "code script" in low:
            # Artifact inventory, not an execution result.
            category, status, ftype = "structural", "informational", None
        else:
            computational = low.startswith(("pass:", "fail:", "unassessed:")) or any(
                token in low for token in ("script", "notebook", "code")
            )
            status, ftype = _status_from_prefix(text, computational=computational)
            category = "computational" if computational else "structural"
        add(category, status, text, method="inventario/ejecución de código", source=_source_from_text(text), finding_type=ftype)

    for item in _as_list(assets.get("generic_checks")):
        text = str(item)
        category = _category_for_text(text)
        status, ftype = _status_from_prefix(text, computational=category == "computational")
        if category == "structural" and status == "satisfactory":
            # Pure inventory lines are kept in the register but are not
            # counted as satisfactory verification results.
            status = "informational"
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
            outcome=_status_to_outcome(status),
        )

    for qc in dossier.data_and_code_check.quantitative_checks:
        outcome, _reason = classify_quantitative_check(qc, linked_execution_id=qc.execution_id)
        status = _OUTCOME_TO_VERIFICATION_STATUS.get(outcome, "inconclusive")
        if outcome == "confirmed_discrepancy":
            ftype = "confirmed_error" if qc.comparability in {"equivalent", "not_applicable"} else "apparent_discrepancy"
        elif qc.status == "not_reproducible":
            ftype = "not_reproducible"
        elif outcome in {"insufficient_information", "not_comparable"}:
            ftype = "apparent_discrepancy"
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
            outcome=outcome,
        )

    linked_comparisons = {qc.comparison_id for qc in dossier.data_and_code_check.quantitative_checks if qc.comparison_id}
    for comparison in dossier.metric_comparisons:
        if comparison.comparison_id and comparison.comparison_id in linked_comparisons:
            continue
        outcome, _reason = classify_metric_comparison(comparison)
        status = _OUTCOME_TO_VERIFICATION_STATUS.get(outcome, "inconclusive")
        if outcome == "confirmed_discrepancy":
            ftype = "confirmed_error"
        elif outcome in {"insufficient_information", "not_comparable"}:
            ftype = "apparent_discrepancy"
        else:
            ftype = None
        add(
            "quantitative",
            status,
            f"Comparación de métricas: {comparison.published.metric_name or comparison.comparison_id} — {outcome}",
            method="comparación dimensional (definición, unidad, denominador, población, inclusión, método, agregación)",
            source=comparison.published.source_location or comparison.recomputed.source_location,
            details=comparison.comparability_reason,
            finding_type=ftype,
            comparison_id=comparison.comparison_id or None,
            outcome=outcome,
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

    # One row per distinct issue: repeated identical inventory lines cannot
    # inflate the verification table, and a discrepancy always wins over a
    # milder status for the same description.
    severity_order = {
        "execution_error": 5,
        "discrepancy": 4,
        "inconclusive": 3,
        "not_performed": 2,
        "satisfactory": 1,
        "informational": 0,
    }
    unique_records: dict[tuple[str, str], VerificationRecord] = {}
    for record in records:
        key = (record.category, _norm(record.description))
        current = unique_records.get(key)
        if current is None or severity_order.get(record.status, 0) > severity_order.get(current.status, 0):
            unique_records[key] = record
    records = list(unique_records.values())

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
        executed=sum(1 for r in records if r.status in {"satisfactory", "discrepancy", "inconclusive", "execution_error"}),
        satisfactory=counts.get("satisfactory", 0),
        discrepancies=counts.get("discrepancy", 0),
        inconclusive=counts.get("inconclusive", 0),
        not_performed=counts.get("not_performed", 0),
        execution_errors=counts.get("execution_error", 0),
        informational=counts.get("informational", 0),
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
                attempts=[{"stage": "hybrid_search", "outcome": outcome, "note": claim.recovery_note or ""}],
                candidates_found=len(candidates),
                candidates_discarded=sum(1 for c in citations if not c.verified),
                evidences_grounded=sum(1 for c in citations if c.verified),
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


def merge_dispatched_checks(dossier: ReviewDossier, assets: dict[str, object]) -> None:
    """Add QuantitativeChecks produced by ``dispatch`` without duplicates.

    The check keeps its ``execution_id`` so only a real, linked execution can
    earn a recalculation level; no value is copied from the model.
    """
    existing_exec = {q.execution_id for q in dossier.data_and_code_check.quantitative_checks if q.execution_id}
    existing_results = {_norm(q.recomputed_result) for q in dossier.data_and_code_check.quantitative_checks}
    for raw in _as_list(assets.get("quantitative_checks")):
        try:
            check = raw if isinstance(raw, QuantitativeCheck) else QuantitativeCheck.model_validate(raw)
        except Exception:
            continue
        if check.execution_id and check.execution_id in existing_exec:
            continue
        if _norm(check.recomputed_result) in existing_results:
            continue
        dossier.data_and_code_check.quantitative_checks.append(check)
        if check.execution_id:
            existing_exec.add(check.execution_id)
        existing_results.add(_norm(check.recomputed_result))


def merge_author_questions_from_assets(dossier: ReviewDossier, assets: dict[str, object]) -> None:
    """Add deterministic questions (one per not-comparable dispatch) to the dossier."""
    existing = {_norm(q) for q in dossier.questions_for_authors}
    for raw in _as_list(assets.get("author_questions")):
        question = " ".join(str(raw).split())
        if not question or _norm(question) in existing:
            continue
        dossier.questions_for_authors.append(question)
        existing.add(_norm(question))


def _is_ci_only_check(qc: QuantitativeCheck) -> bool:
    """Return True when a check only verifies whether an estimate falls inside a confidence interval."""
    proc = f"{qc.calculation_method} {qc.procedure} {qc.conclusion}".lower()
    has_ci_check = any(k in proc for k in ("within ci", "within confidence interval", "inside ci", "intervalo de confianza"))
    has_recalc = any(k in proc for k in ("k/n", "fraction", "ratio", "chi", "recalculat", "recomput", "sum", "subtotal"))
    return has_ci_check and not has_recalc


_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")

# Operations that genuinely recompute a value from supplied data. Pure bounds /
# range / simplex checks are consistency controls (Level 2), not recalculations.
RECALCULATION_OPERATIONS = {
    "chi2_contingency_2xn",
    "top1_argmax_accuracy",
    "fraction_vs_percentage",
    "group_subtotal_proportions",
    "difference_from_reported_se",
}
CONSISTENCY_OPERATIONS = {
    "ci_bounds_consistency",
    "pdf_ci_bounds",
    "pdf_percentage_range",
    "simplex_sum",
    "excel_simplex_columns",
}


def quantitative_checks_from_executions(records: list[ExecutionRecord]) -> list[QuantitativeCheck]:
    """Materialize QuantitativeChecks from real execution records.

    The reviewer no longer has to copy engine numbers by hand: each executed
    operation becomes a check that references its ``execution_id``. Operations
    are classified as recalculation or consistency so Level 3 cannot be earned
    by a bounds check.
    """
    checks: list[QuantitativeCheck] = []
    for record in records:
        if record.execution_status in {"skipped", "error"}:
            continue
        output = record.output
        operation = record.operation
        base = dict(
            data_used=record.source_file,
            execution_id=record.execution_id,
            metric_definition=operation,
            aggregation_level="table",
            population="aggregate rows used by the deterministic check",
            inclusion_criteria="rows read by the deterministic engine",
            comparability="equivalent",
            comparability_reason="El valor recomputado y el publicado proceden de la misma tabla documentada.",
        )
        # Heuristic controls can flag a difference without proving a paper error.
        if operation in {"simplex_sum", "excel_simplex_columns", "pdf_percentage_range"}:
            base["comparability"] = "uncertain"
            base["comparability_reason"] = "Control heurístico: un desajuste no demuestra por sí solo un error del artículo."
        if operation == "chi2_contingency_2xn":
            recomputed = f"cases={output.get('cases')}, at_risk={output.get('at_risk')}"
            if "chi2" in output:
                recomputed += f"; chi2={output['chi2']}, p={output['p']}"
            if output.get("positive_lrs"):
                recomputed += f"; positive_LRs={output['positive_lrs']}"
            checks.append(QuantitativeCheck(
                claim_or_metric="2xN contingency totals, chi-square and positive likelihood ratios",
                procedure="Chi-square independence test on the 2xN table built from case/at-risk counts.",
                recomputed_result=recomputed,
                published_result="Counts reported in the source table",
                difference="N/A (recomputed from counts)",
                conclusion="Independent arithmetic/statistical recomputation from the supplied counts.",
                status="verified",
                category="quantitative",
                **base,
            ))
        elif operation == "top1_argmax_accuracy":
            checks.append(QuantitativeCheck(
                claim_or_metric="Top-1 argmax classification accuracy",
                procedure="Argmax of the probability columns compared with the true label per row.",
                recomputed_result=f"{output.get('correct')}/{output.get('total')} ({output.get('accuracy_pct')}%)",
                published_result="Per-row probabilities and labels in the sheet",
                difference="N/A",
                conclusion=f"Recomputed accuracy {output.get('accuracy_pct')}%; this measures the supplied model, not a paper error.",
                status="verified",
                category="quantitative",
                **base,
            ))
        elif operation == "fraction_vs_percentage":
            if output.get("mismatches"):
                base["comparability"] = "uncertain"
                base["comparability_reason"] = "Alguna fila no tiene un denominador documentado equivalente."
            checks.append(QuantitativeCheck(
                claim_or_metric="Count/denominator vs reported percentage",
                procedure="count / denominator * 100 compared with the reported percentage column.",
                recomputed_result=f"checked={output.get('checked')}, mismatches={output.get('mismatches')}",
                published_result="Percentage column in the source table",
                difference=f"{output.get('mismatches')} mismatches",
                conclusion="Percentage reproduced from the documented count and denominator." if not output.get("mismatches") else "Arithmetic mismatch between count/denominator and the reported percentage.",
                status="verified" if not output.get("mismatches") else "discrepancy",
                category="quantitative",
                **base,
            ))
        elif operation == "group_subtotal_proportions":
            checks.append(QuantitativeCheck(
                claim_or_metric="Group subtotals and stage proportions",
                procedure="Subtotal of stage counts compared with the documented group total; each stage proportion recomputed.",
                recomputed_result=f"groups={output.get('groups')}, total_n={output.get('total_n')}, mismatches={output.get('mismatches')}",
                published_result="Group totals and stage proportions in the sheet",
                difference=f"{output.get('mismatches')} mismatches",
                conclusion="Group subtotals and proportions reproduced." if not output.get("mismatches") else "Subtotal/proportion mismatches with the documented denominator.",
                status="verified" if not output.get("mismatches") else "discrepancy",
                category="quantitative",
                **base,
            ))
        elif operation in {"ci_bounds_consistency", "pdf_ci_bounds"}:
            checks.append(QuantitativeCheck(
                claim_or_metric="Estimate within reported confidence interval",
                procedure="Each estimate compared with its documented lower/upper bounds.",
                recomputed_result=f"checked={output.get('checked')}, outside_ci={output.get('failed')}",
                published_result="Estimates and confidence intervals in the source",
                difference=f"{output.get('failed')} outside CI",
                conclusion="All estimates lie within their reported intervals." if not output.get("failed") else "At least one estimate lies outside its reported interval.",
                status="verified" if not output.get("failed") else "discrepancy",
                category="structural",
                **base,
            ))
        elif operation == "simplex_sum":
            checks.append(QuantitativeCheck(
                claim_or_metric="Proportion column sums to one",
                procedure="Sum of a proportion/frequency column compared with 1.0.",
                recomputed_result=f"sum={output.get('sum')}",
                published_result="1.0 expected for a simplex",
                difference=f"{float(output.get('sum') or 0) - 1.0:+.4f}",
                conclusion="Column is consistent with a simplex (rounding tolerance 0.02)." if abs(float(output.get("sum") or 0) - 1.0) <= 0.02 else "Column sum deviates from 1.0.",
                status="verified" if abs(float(output.get("sum") or 0) - 1.0) <= 0.02 else "discrepancy",
                category="structural",
                **base,
            ))
        elif operation == "excel_simplex_columns":
            checks.append(QuantitativeCheck(
                claim_or_metric="Probability/confusion matrix columns sum to one",
                procedure="Each numeric column in [0, 1] compared with a sum of 1.00 (±0.02).",
                recomputed_result=f"{output.get('columns_summing_to_one')}/{output.get('columns_checked')} columns",
                published_result="Probability columns in the sheet",
                difference="N/A",
                conclusion="Column sums are consistent with probabilities." if output.get("columns_summing_to_one") == output.get("columns_checked") else "Some columns do not sum to one; verify their meaning.",
                status="verified" if output.get("columns_summing_to_one") == output.get("columns_checked") else "discrepancy",
                category="structural",
                **base,
            ))
        elif operation == "pdf_percentage_range":
            checks.append(QuantitativeCheck(
                claim_or_metric="Reported percentage range",
                procedure="Percentages greater than 100% flagged unless the context indicates a relative increase.",
                recomputed_result=f"flagged={output.get('flagged')}",
                published_result="Percentages in the PDF",
                difference="N/A",
                conclusion="Some percentages exceed 100%; verify whether they are relative increases.",
                status="discrepancy",
                category="structural",
                **base,
            ))
    return checks


def _merge_execution_checks(dossier: ReviewDossier) -> None:
    """Add engine-derived checks that reference execution records, without duplicates."""
    existing_exec = {q.execution_id for q in dossier.data_and_code_check.quantitative_checks if q.execution_id}
    existing_results = {_norm(q.recomputed_result) for q in dossier.data_and_code_check.quantitative_checks}
    for check in quantitative_checks_from_executions(dossier.data_and_code_check.execution_records):
        if check.execution_id in existing_exec:
            continue
        if _norm(check.recomputed_result) in existing_results:
            continue
        dossier.data_and_code_check.quantitative_checks.append(check)
        existing_exec.add(check.execution_id)
        existing_results.add(_norm(check.recomputed_result))


def _source_hint(data_used: str) -> str:
    """Extract a file name from a free-text data reference."""
    for token in re.split(r"[\s,;]+", data_used or ""):
        if ("." in token and "/" in token) or token.lower().endswith((".csv", ".xlsx", ".xls", ".tsv", ".pdf", ".json", ".txt")):
            return Path(token).name
    return ""


def _execution_records(
    dossier: ReviewDossier,
    assets: dict[str, object],
    *,
    include_dossier: bool = True,
) -> list[ExecutionRecord]:
    """Collect validated execution records from the deterministic assets and the dossier.

    ``include_dossier=False`` is used at ingestion: only records produced by the
    deterministic engine are trusted, so a model cannot fabricate provenance.
    """
    records: list[ExecutionRecord] = []
    seen: set[str] = set()
    items = [*_as_list(assets.get("executions"))]
    if include_dossier:
        items.extend(dossier.data_and_code_check.execution_records)
    for item in items:
        try:
            record = item if isinstance(item, ExecutionRecord) else ExecutionRecord.model_validate(item)
        except Exception:
            continue
        if record.execution_id in seen:
            continue
        seen.add(record.execution_id)
        records.append(record)
    return records


def _qc_execution_record(qc: QuantitativeCheck, records: list[ExecutionRecord]) -> ExecutionRecord | None:
    """Return the execution record a quantitative check references, if it is valid.

    The record must exist, have actually run, name the claimed source file, and
    its output must contain every number the dossier presents. This is an
    explicit link; textual similarity with a previous result is no longer used.
    """
    if not qc.execution_id:
        return None
    record = next((r for r in records if r.execution_id == qc.execution_id), None)
    if record is None or record.execution_status in {"skipped", "error"}:
        return None
    hint = _source_hint(qc.data_used)
    if hint and hint.lower() not in record.source_file.lower():
        return None
    qc_numbers = {n for n in _NUMBER_RE.findall(qc.recomputed_result) if len(n.replace(".", "")) > 1}
    record_numbers = set(_NUMBER_RE.findall(json.dumps(record.output, sort_keys=True, default=str)))
    if qc_numbers and not qc_numbers <= record_numbers:
        return None
    return record


def _build_control_ledger(
    dossier: ReviewDossier,
    assets: dict[str, object],
    qcs: list[QuantitativeCheck],
) -> list[VerificationControl]:
    """Classify each Level-2 control as applicable/not applicable/cannot evaluate.

    A control that no paper data can evaluate is never counted as failed. A
    control is only ``passed``/``failed`` when a deterministic check actually
    evaluated it.
    """
    controls: list[VerificationControl] = []
    csv_ok = _as_list(assets.get("csv_checks"))
    xl_ok = _as_list(assets.get("excel_checks"))
    generic = " ".join(str(item) for item in _as_list(assets.get("generic_checks")))
    generic_low = generic.lower()
    data_available = bool(csv_ok or xl_ok)
    comparisons = dossier.metric_comparisons or []

    def add(
        control_id: str,
        name: str,
        applicability: str,
        status: str,
        evidence: str = "",
        reason: str = "",
    ) -> None:
        controls.append(
            VerificationControl(
                control_id=control_id,
                name=name,
                applicability=applicability,  # type: ignore[arg-type]
                status=status,  # type: ignore[arg-type]
                evidence=evidence,
                reason=reason,
            )
        )

    # 1. Sample-size / denominator consistency
    sizes = {s.sample_size for s in dossier.sample_size_investigations if s.sample_size}
    if len(sizes) >= 2:
        assessments = {s.assessment for s in dossier.sample_size_investigations}
        if "confirmed_contradiction" in assessments:
            add("L2-N", "Consistencia de tamaños de muestra", "applicable", "failed", "; ".join(sorted(sizes)[:6]), "Tamaños distintos para la misma población/análisis.")
        elif "insufficient_info" in assessments:
            add("L2-N", "Consistencia de tamaños de muestra", "applicable", "inconclusive", "; ".join(sorted(sizes)[:6]), "Falta contexto para decidir si son poblaciones distintas.")
        else:
            add("L2-N", "Consistencia de tamaños de muestra", "applicable", "passed", "; ".join(sorted(sizes)[:6]), "Los tamaños distintos corresponden a subcohortes o poblaciones documentadas.")
    else:
        add("L2-N", "Consistencia de tamaños de muestra", "not_applicable", "not_evaluated", reason="No se detectaron múltiples tamaños de muestra comparables.")

    # 2. Percentages and denominators
    pct_comparisons = [m for m in comparisons if m.published.unit == "%" or m.recomputed.unit == "%"]
    if data_available or "%" in generic:
        if any(m.status == "discrepancy" for m in pct_comparisons) or re.search(r"FAIL:[^\n]*%", generic):
            add("L2-PCT", "Porcentajes y denominadores", "applicable", "failed", f"{len(pct_comparisons)} comparaciones de porcentaje", "Discrepancia aritmética con denominador documentado.")
        elif pct_comparisons or re.search(r"(?:PASS|PROBLEM):[^\n]*%", generic):
            add("L2-PCT", "Porcentajes y denominadores", "applicable", "passed", f"{len(pct_comparisons)} comparaciones de porcentaje", "Se evaluaron porcentajes contra sus denominadores.")
        else:
            add("L2-PCT", "Porcentajes y denominadores", "applicable", "not_evaluated", reason="Hay datos, pero no se ejecutó ningún control numérico sobre porcentajes.")
    else:
        add("L2-PCT", "Porcentajes y denominadores", "not_applicable", "not_evaluated", reason="El artículo no aporta datos tabulares con porcentajes evaluables.")

    # 3. Confidence intervals
    ci_qcs = [q for q in qcs if _is_ci_only_check(q)]
    ci_mentions = "confidence interval" in generic_low or "intervalo de confianza" in generic_low or bool(ci_qcs)
    if ci_qcs:
        if any(q.status == "discrepancy" for q in ci_qcs):
            add("L2-CI", "Intervalos de confianza", "applicable", "failed", f"{len(ci_qcs)} chequeos de cotas", "El estimador queda fuera de su intervalo de confianza.")
        elif any(q.status == "verified" for q in ci_qcs):
            add("L2-CI", "Intervalos de confianza", "applicable", "passed", f"{len(ci_qcs)} chequeos de cotas", "Los estimadores están dentro de sus intervalos de confianza.")
        else:
            add("L2-CI", "Intervalos de confianza", "applicable", "inconclusive", f"{len(ci_qcs)} chequeos de cotas", "El intervalo no pudo evaluarse con los datos extraídos.")
    elif ci_mentions or data_available:
        if re.search(r"FAIL:[^\n]*(?:outside|fuera)[^\n]*(?:ci|intervalo)", generic_low) or re.search(r"FAIL:[^\n]*outside CI", generic):
            add("L2-CI", "Intervalos de confianza", "applicable", "failed", "Estimador fuera de su IC reportado.", "Inconsistencia entre estimador y cotas.")
        elif re.search(r"all \d+ estimates fall within", generic_low):
            add("L2-CI", "Intervalos de confianza", "applicable", "passed", "Estimadores dentro de sus IC.", "Se comprobaron las cotas publicadas.")
        else:
            add("L2-CI", "Intervalos de confianza", "applicable", "not_evaluated", reason="No hay intervalos de confianza numéricos evaluables en el texto extraído.")
    else:
        add("L2-CI", "Intervalos de confianza", "not_applicable", "not_evaluated", reason="Sin datos ni intervalos de confianza.")

    # 4. Totals and subtotals
    if data_available:
        if re.search(r"FAIL:[^\n]*(?:subtotal|total)", generic_low):
            add("L2-TOT", "Totales y subtotales", "applicable", "failed", "Subtotal o total inconsistente.", "El motor determinista encontró un desajuste.")
        elif re.search(r"verified \d+ group subtotals|totals ", generic_low):
            add("L2-TOT", "Totales y subtotales", "applicable", "passed", "Subtotales reproducidos.", "Sumas de grupo verificadas.")
        else:
            add("L2-TOT", "Totales y subtotales", "applicable", "not_evaluated", reason="Datos presentes sin columnas de totales/subtotales evaluables.")
    else:
        add("L2-TOT", "Totales y subtotales", "not_applicable", "not_evaluated", reason="Sin datos tabulares.")

    # 5. Units and conversions
    unit_comparisons = [m for m in comparisons if m.published.unit and m.recomputed.unit]
    if unit_comparisons:
        if any(m.comparability == "not_equivalent" and "unidad" in (m.comparability_reason or "").lower() for m in unit_comparisons):
            add("L2-UNIT", "Unidades y conversiones", "applicable", "failed", f"{len(unit_comparisons)} comparaciones con unidad", "Unidades incompatibles entre valores comparados.")
        else:
            add("L2-UNIT", "Unidades y conversiones", "applicable", "passed", f"{len(unit_comparisons)} comparaciones con unidad", "Unidades compatibles.")
    else:
        add("L2-UNIT", "Unidades y conversiones", "not_applicable", "not_evaluated", reason="No se generaron comparaciones con unidad documentada.")

    # 6. Table vs text
    if comparisons:
        if any(m.status == "discrepancy" for m in comparisons):
            add("L2-TXT", "Comparación tabla-texto", "applicable", "failed", f"{len(comparisons)} comparaciones", "Discrepancia entre valores comparables.")
        else:
            add("L2-TXT", "Comparación tabla-texto", "applicable", "passed", f"{len(comparisons)} comparaciones", "Sin discrepancias entre valores comparables.")
    else:
        add("L2-TXT", "Comparación tabla-texto", "not_applicable", "not_evaluated", reason="No hay dos fuentes comparables del mismo métrico.")

    # 7. Metric coherence (definition, denominator, population, method)
    if comparisons:
        incoherent = [m for m in comparisons if m.comparability == "not_equivalent"]
        add(
            "L2-MET",
            "Coherencia de métricas",
            "applicable",
            "failed" if incoherent else "passed",
            f"{len(comparisons)} comparaciones; {len(incoherent)} no equivalentes",
            "Se compararon definición, unidad, denominador, población y método." if not incoherent else "Métricas no equivalentes detectadas; no se declaran discrepancias entre ellas.",
        )
    else:
        add("L2-MET", "Coherencia de métricas", "not_applicable", "not_evaluated", reason="No hay métricas comparables extraídas.")

    # 8. Figure / supplement values
    if data_available:
        if re.search(r"fail:[^\n]*(?:xlsx|csv)", generic_low):
            add("L2-SUP", "Valores de figuras y suplementos", "applicable", "failed", "Chequeo de suplemento con FAIL.", "Discrepancia en tabla suplementaria.")
        elif re.search(r"pass:[^\n]*(?:xlsx|csv)", generic_low):
            add("L2-SUP", "Valores de figuras y suplementos", "applicable", "passed", "Chequeos de suplemento con PASS.", "Tablas suplementarias legibles y consistentes.")
        else:
            add("L2-SUP", "Valores de figuras y suplementos", "applicable", "not_evaluated", reason="Suplementos presentes sin control numérico específico.")
    else:
        add("L2-SUP", "Valores de figuras y suplementos", "not_applicable", "not_evaluated", reason="No se suministraron tablas de datos o suplementos.")

    return controls


def build_three_level_verification(dossier: ReviewDossier, assets: dict[str, object]) -> ReviewDossier:
    """Explicitly separate Level 1 (documental), Level 2 (quantitative consistency), Level 3 (recalculation), and Level 4 (computational reproduction)."""
    qcs = dossier.data_and_code_check.quantitative_checks or []
    csv_ok = _as_list(assets.get("csv_checks"))
    xl_ok = _as_list(assets.get("excel_checks"))
    code_items = _as_list(assets.get("r_and_code_checks"))
    executable_suffixes = {".py", ".ipynb", ".r", ".sh", ".m", ".jl"}
    code_sources = [
        str(item).split(":", 1)[0].strip()
        for item in code_items
        if Path(str(item).split(":", 1)[0].strip()).suffix.lower() in executable_suffixes
    ]
    indiv_avail = any("individual" in str(x).lower() or "patient-level" in str(x).lower() for x in csv_ok + xl_ok)

    l1_performed = bool(qcs or dossier.metric_comparisons or dossier.evidence_check)
    controls = _build_control_ledger(dossier, assets, qcs)
    evaluated_controls = [
        c for c in controls
        if c.applicability == "applicable" and c.status in {"passed", "failed", "inconclusive"}
    ]
    consistency_performed = bool(evaluated_controls)
    consistency_failed = any(c.status == "failed" for c in evaluated_controls)
    execution_records = _execution_records(dossier, assets)
    l3_linked = [
        (q, rec)
        for q in qcs
        if q.category == "quantitative" and q.status in {"verified", "discrepancy"}
        for rec in [_qc_execution_record(q, execution_records)]
        if rec is not None and rec.operation in RECALCULATION_OPERATIONS
    ]
    l3_qcs = [q for q, _ in l3_linked]
    l3_performed = bool(l3_linked)
    # Supplied code is not executed unless an isolated runner is available.
    l4_performed = False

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
            provenance="Índice de proveniencia (chunk_id, archivo, página, sección) más comparación literal de citas y valores publicados.",
            limitations="Verifica que la evidencia existe y está localizada; no demuestra entailment científico de la interpretación.",
            individual_data_available=indiv_avail,
        ),
        DataVerificationLevel(
            level="quantitative_consistency",
            label="Nivel 2 — Consistencia cuantitativa",
            performed=consistency_performed,
            data_used=", ".join(sorted({m.recomputed.source_location or m.published.source_location for m in dossier.metric_comparisons if (m.recomputed.source_location or m.published.source_location)})) or "Datos y tablas publicadas",
            method="Coherencia interna entre cifras publicadas, intervalos de confianza, totales y comparaciones métricas.",
            formula="Comprobación de cotas, intervalos y coherencia cruzada (no equivale a recálculo ni reproducción)",
            assumptions="Evalúa consistencia con datos publicados; estar dentro de un IC no demuestra reproducción estadística.",
            sample_size=", ".join(sorted({s.sample_size for s in dossier.sample_size_investigations if s.sample_size})) or "Según datos publicados",
            recomputed_result=f"{len(evaluated_controls)} controles evaluados de {len(controls)} clasificados",
            published_result="Cifras y cotas publicadas",
            difference="0" if not consistency_failed else "Ver discrepancias",
            status=(
                "discrepancy"
                if consistency_performed and consistency_failed
                else "verified" if consistency_performed else "not_performed"
            ),
            provenance="Comparaciones deterministas de definición, unidad, denominador, población y cotas de intervalos de confianza.",
            limitations="Estar dentro de un intervalo de confianza no demuestra reproducción estadística ni equivalencia de modelos.",
            controls=controls,
            individual_data_available=indiv_avail,
        ),
        DataVerificationLevel(
            level="independent_recalculation",
            label="Nivel 3 — Recalculación independiente",
            performed=l3_performed,
            data_used=", ".join(sorted({q.data_used for q in l3_qcs if q.data_used})) or "Sin datos de entrada documentados",
            method="; ".join(sorted({q.calculation_method or q.procedure for q in l3_qcs if (q.calculation_method or q.procedure)}))[:240] or "Sin procedimiento de recálculo documentado",
            formula="k/n, chi-cuadrado, CIs y sumas agregadas",
            assumptions="Se utilizan datos agregados cuando no existen microdatos individuales." if not indiv_avail else "Datos individuales disponibles.",
            sample_size=", ".join(sorted({q.population for q in l3_qcs if q.population})) or "Según tabla fuente",
            recomputed_result="; ".join(q.recomputed_result for q in l3_qcs[:3]) or "Sin recálculos numéricos verificables",
            published_result="; ".join(q.published_result for q in l3_qcs[:3]) or "N/A",
            difference="; ".join(q.difference for q in l3_qcs[:3]) or "N/A",
            status=(
                "discrepancy"
                if l3_performed and any(q.status == "discrepancy" for q in l3_qcs)
                else "verified" if l3_performed else "not_performed"
            ),
            provenance=(
                f"Registros de ejecución: {', '.join(sorted({rec.execution_id for _, rec in l3_linked}))} "
                f"(data_checker.py, versión {ENGINE_VERSION})."
                if l3_performed
                else "No hay recálculo ejecutado: ningún QuantitativeCheck referencia un registro de ejecución válido (solo descripciones metodológicas o valores publicados repetidos)."
            ),
            limitations="Datos agregados; no ejecuta el modelo estadístico original ni el código del artículo. Eso corresponde al Nivel 4.",
            individual_data_available=indiv_avail,
        ),
        DataVerificationLevel(
            level="computational_reproduction",
            label="Nivel 4 — Reproducción computacional",
            performed=l4_performed,
            data_used=", ".join(str(x) for x in code_items[:3]) or "Código fuente original",
            method=(
                "Reproducción computacional ejecutada"
                if l4_performed
                else "No ejecutado: el runner no ofrece aislamiento seguro para código no confiable."
                if code_sources
                else "No ejecutado: no se suministró código ejecutable."
            ),
            formula="Pipeline estadístico original del estudio",
            assumptions="Requiere scripts ejecutables y microdatos completos.",
            sample_size="N/A" if not l4_performed else "Cohorte completa",
            recomputed_result=(
                "Ejecutado"
                if l4_performed
                else "No evaluado: ejecución deshabilitada sin aislamiento seguro."
                if code_sources
                else "No reproducible computacionalmente: no se suministró código ejecutable."
            ),
            published_result="Resultados completos del artículo",
            difference="N/A",
            status="verified" if l4_performed else ("not_performed" if code_sources else "not_reproducible"),
            provenance=(
                "Registro de ejecución del código original con sus dependencias."
                if l4_performed
                else "No existe un runner aislado; el código suministrado se inventaría pero no se ejecuta."
            ),
            limitations="Requiere aislar código no confiable, fijar dependencias y disponer de los microdatos originales.",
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

    # DEN-01: reconcile the n values (sum of parts, subset, pipeline stages)
    # with the shared recomputation engine before classifying.
    from recompute import reconcile_denominators

    # Only reconcile n values that name the same population. Mixing groups
    # would invent subset relations (e.g. 30 patients inside 182 chromosomes).
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        if not str(item.sample_size).isdigit():
            continue
        label = item.population or "not specified"
        grouped.setdefault(label, []).append(
            {"n": int(item.sample_size), "context": item.population, "location": item.location}
        )
    relations: list[str] = []
    for label, entries in grouped.items():
        if len({entry["n"] for entry in entries}) <= 1:
            continue
        found = reconcile_denominators(entries)
        relations.extend(f"{label}: {relation}" for relation in found.get("relations", []))
    reconciliation = {"relations": relations}
    has_confirmed = any(item.assessment == "mismatch" for item in items)
    # analysis_use alone is not proof of a different population: only a
    # documented subcohort/exclusion (or an explicit different_populations
    # assessment) can turn insufficient_info into "clarified".
    has_different_pops = all(bool(item.subcohort or item.exclusions) for item in items) and any(
        bool(item.subcohort or item.exclusions) for item in items
    )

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

    # A subset/sum/pipeline relation proved by the recomputation engine is an
    # explanation, never an inconsistency.
    if reconciliation.get("relations") and classification != "confirmed_inconsistency":
        classification = "clarified"
        expl = (
            "Los tamaños de muestra se explican por relaciones de subconjunto o etapas del pipeline: "
            + "; ".join(reconciliation["relations"][:3])
            + "."
        )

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


def _figure_in_chunks(raw: str, chunks: Iterable[Any] | None) -> bool:
    """True when the figure appears literally anywhere in the indexed paper text."""
    if not chunks:
        return False
    target = raw.replace(",", "")
    pattern = re.compile(r"(?<![\w.])" + re.escape(target) + r"(?![\w])")
    for chunk in chunks:
        text = str(getattr(chunk, "text", "") or "").replace(",", "")
        if pattern.search(text):
            return True
    return False


def _numbers_in_text(text: str) -> list[tuple[float, str, bool, str]]:
    """Extract (value, raw token, is_percent, context) from prose, skipping years."""
    found: list[tuple[float, str, bool, str]] = []
    for match in re.finditer(r"(?<![\w.])(\d+(?:[.,]\d+)?)(\s*%)?", text or ""):
        raw = match.group(1)
        try:
            value = float(raw.replace(",", "."))
        except ValueError:
            continue
        is_percent = bool(match.group(2))
        if not is_percent and "." not in raw and 1900 <= value <= 2100:
            continue  # publication year, not a result
        context = text[max(0, match.start() - 60) : min(len(text), match.end() + 40)]
        found.append((value, raw, is_percent, context))
    return found


def _value_supported(value: float, is_percent: bool, supported: list[float], tolerance: float) -> bool:
    """Check a summary value against evidence, allowing display rounding and %/fraction units.

    Unit conversion rescales the candidate, never the tolerance: 0.22 and 22%
    are compared in percentage points with the same rounding tolerance.
    """
    for candidate in supported:
        if abs(value - candidate) <= tolerance:
            return True
        if is_percent and abs(value - candidate * 100.0) <= tolerance:
            return True
        if not is_percent and candidate >= 1.0 and abs(value * 100.0 - candidate) <= tolerance:
            return True
    return False


def _positive_significance_claim(text: str) -> bool:
    """True when the text asserts a significant improvement (not a negated statement)."""
    for match in re.finditer(r"(?i)\b(?:significantly|significant)\s+(?:improv\w*|increas\w*|benefit\w*|better)", text):
        prefix = text[max(0, match.start() - 24) : match.start()].lower()
        if re.search(r"(?:not|no|without|did not|didn't|sin)\s*$", prefix):
            continue
        return True
    return bool(re.search(r"(?i)\bmejora significativa\b", text))


def validate_dossier_consistency(dossier: ReviewDossier, chunks: Iterable[Any] | None = None) -> ReviewDossier:
    """Detect internal numeric/upper-bound contradictions between summary, claims, and verified quotes."""
    contradictions: list[InternalContradiction] = []
    summary_text = dossier.summary or ""
    bound_matches = list(
        re.finditer(
            r"(?i)(?:at most|no more than|up to|como máximo|a lo sumo|<=)\s*(\d+(?:\.\d+)?)\s*%",
            summary_text,
        )
    )
    bound_flagged: set[float] = set()
    if bound_matches:
        evidence_pcts: list[tuple[float, str, str, str]] = []

        for chk in dossier.evidence_check or []:
            for cit in chk.citations or []:
                quote = cit.evidence_quote or ""
                for m in re.finditer(r"(\d+(?:\.\d+)?)\s*%", quote):
                    context = quote[max(0, m.start() - 100) : min(len(quote), m.end() + 100)]
                    evidence_pcts.append((float(m.group(1)), quote, cit.location or cit.source_file, context))
            for m in re.finditer(r"(\d+(?:\.\d+)?)\s*%", chk.claim_text or ""):
                claim_context = chk.claim_text[max(0, m.start() - 100) : min(len(chk.claim_text), m.end() + 100)]
                evidence_pcts.append((float(m.group(1)), chk.claim_text, f"Claim #{chk.claim_number}", claim_context))

        for bm in bound_matches:
            bound_val = float(bm.group(1))
            ctx_low = summary_text[max(0, bm.start() - 60) : min(len(summary_text), bm.end() + 40)].lower()
            summary_topic = metric_topic(ctx_low)
            higher = [
                (val, snip, loc, evidence_context)
                for val, snip, loc, evidence_context in evidence_pcts
                if val > bound_val + 0.05
                and bool(summary_topic & metric_topic(evidence_context))
            ]
            if higher:
                bound_flagged.add(bound_val)
                vals_str = ", ".join(sorted({f"{v}%" for v, _, _, _ in higher}))
                cid = f"IC-{len(contradictions) + 1}"
                expl = (
                    f"El resumen afirma un límite máximo de {bound_val}%, pero el propio dossier/evidencia "
                    f"reporta valores superiores ({vals_str})."
                )
                contradictions.append(
                    InternalContradiction(
                        contradiction_id=cid,
                        sections_involved=["summary", "evidence_check"],
                        snippets=[bm.group(0), *[s[:120] for _, s, _, _ in higher[:3]]],
                        locations=["Resumen", *[l for _, _, l, _ in higher[:3]]],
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

    # 2. Verify that every Verified claim has sufficient grounded evidence
    checks = dossier.evidence_check or []
    for chk in checks:
        cits = chk.citations or []
        for cit in cits:
            if cit.verified and not cit.text_exists:
                cit.text_exists = True
            if cit.claim_supported and not (cit.verified and cit.source_correct and cit.location_correct and cit.claim_relevant):
                cit.claim_supported = False
        if chk.verdict == "Verified":
            has_grounded = any(
                cit.verified
                and cit.text_exists
                and (
                    not cit.validation_history
                    or (cit.source_correct and cit.location_correct and cit.claim_relevant)
                )
                for cit in cits
            )
            if not has_grounded:
                chk.verdict = "Cannot be assessed"
                chk.scientific_status = "INSUFFICIENT_EVIDENCE"
                chk.rationale = _append_note(
                    chk.rationale,
                    "[Consistencia: degradada a Cannot be assessed porque ninguna cita supera todos los controles de fuente, ubicación y relevancia.]",
                )
                contradictions.append(
                    InternalContradiction(
                        contradiction_id=f"IC-{len(contradictions) + 1}",
                        sections_involved=["evidence_check", "citations"],
                        snippets=[chk.claim_text[:120]],
                        locations=[f"Claim #{chk.claim_number}"],
                        discrepancy_type="verified_without_sufficient_evidence",
                        severity="high",
                        resolution_status="flagged_for_authors",
                        explanation=f"La afirmación #{chk.claim_number} figuraba como Verified sin citas con fuente, ubicación y relevancia verificadas.",
                    )
                )

    # 3. Non-assessable claims must not be presented as all-confirmed in summary
    cannot_count = sum(1 for c in checks if c.verdict == "Cannot be assessed")
    contradicted_count = sum(1 for c in checks if c.verdict == "Contradicted")
    if (cannot_count > 0 or contradicted_count > 0) and re.search(
        r"(?i)\b(?:all\s+\d*\s*claims?\s+(?:are\s+)?(?:verified|confirmed)|todas\s+las\s+afirmaciones\s+(?:fueron\s+)?verificadas|100%\s+(?:verified|verificadas))\b",
        summary_text,
    ):
        contradictions.append(
            InternalContradiction(
                contradiction_id=f"IC-{len(contradictions) + 1}",
                sections_involved=["summary", "evidence_check"],
                snippets=[summary_text[:140]],
                locations=["Resumen"],
                compared_values=[f"verified={len(checks) - cannot_count - contradicted_count}/{len(checks)}"],
                discrepancy_type="summary_overstates_verification",
                severity="high",
                resolution_status="flagged_for_authors",
                explanation=f"El resumen afirma verificación total, pero existen {cannot_count} afirmación(es) no evaluables y {contradicted_count} contradicha(s).",
            )
        )

    # 4. Metric comparisons & main-vs-supplemental numeric discrepancies
    for mc in dossier.metric_comparisons or []:
        if mc.status == "discrepancy":
            p_loc = mc.published.source_location or "Texto principal"
            r_loc = mc.recomputed.source_location or "Tabla/Suplemento"
            is_supp = any(k in f"{p_loc} {r_loc}".lower() for k in ("supplement", "correction", "suplement", "table", "tabla", "csv", "xlsx"))
            contradictions.append(
                InternalContradiction(
                    contradiction_id=f"IC-{len(contradictions) + 1}",
                    sections_involved=["main_results", "supplements" if is_supp else "tables_or_data"],
                    snippets=[mc.explanation[:140] or mc.published.metric_name],
                    locations=[p_loc, r_loc],
                    compared_values=[f"{mc.published.value} ({mc.published.unit})".strip(), f"{mc.recomputed.value} ({mc.recomputed.unit})".strip()],
                    discrepancy_type="main_vs_supplement_discrepancy" if is_supp else "metric_discrepancy",
                    severity="high",
                    resolution_status="flagged_for_authors",
                    explanation=mc.explanation or f"Discrepancia métrica entre {mc.published.value} y {mc.recomputed.value}.",
                )
            )

    # 5. Unclarified sample-size / denominator inconsistencies
    for sd in dossier.sample_discrepancies or []:
        if sd.classification == "confirmed_inconsistency":
            contradictions.append(
                InternalContradiction(
                    contradiction_id=f"IC-{len(contradictions) + 1}",
                    sections_involved=["sample_sizes", "denominators"],
                    snippets=sd.analysis_contexts[:2],
                    locations=sd.locations[:4] or ["Manuscrito"],
                    compared_values=sd.sample_sizes,
                    discrepancy_type="confirmed_denominator_inconsistency",
                    severity="high",
                    resolution_status="flagged_for_authors",
                    explanation=sd.explanation,
                )
            )

    # 6. Conclusions vs limitations
    has_limits = bool(
        dossier.audit_limitations
        or dossier.reporting_gaps.missing_information
        or any(lvl.level == "computational_reproduction" and not lvl.performed for lvl in (dossier.verification_levels or []))
    )
    if has_limits and re.search(
        r"(?i)\b(?:fully\s+reproduced|completely\s+reproduced|no\s+limitations|sin\s+limitaciones|totalmente\s+reproducido)\b",
        f"{summary_text} {dossier.recommendation_rationale or ''}",
    ):
        contradictions.append(
            InternalContradiction(
                contradiction_id=f"IC-{len(contradictions) + 1}",
                sections_involved=["conclusions", "limitations"],
                snippets=[summary_text[:140]],
                locations=["Resumen / Justificación"],
                discrepancy_type="conclusions_exceed_limitations",
                severity="medium",
                resolution_status="unresolved",
                explanation="Las conclusiones o justificación declaran reproducción completa o ausencia de limitaciones pese a existir limitaciones documentadas.",
            )
        )

    # 7. Executive summary audit: every figure must be traceable to a claim or
    # verified evidence. Discrepancies are recorded; values are never replaced.
    all_verified_citations = [
        citation
        for chk in checks
        for citation in [
            *(chk.citations or []),
            *[c for sub in (chk.subclaims or []) for c in (sub.citations or [])],
        ]
        if citation.verified
    ]
    supported_entries: list[tuple[float, str]] = [
        (float(len(checks)), f"{len(checks)} claims"),
        (float(len(all_verified_citations)), f"{len(all_verified_citations)} verified citations"),
    ]
    for chk in checks:
        supported_entries.extend((v, ctx) for v, _, _, ctx in _numbers_in_text(chk.claim_text))
        for sub in chk.subclaims or []:
            supported_entries.extend((v, ctx) for v, _, _, ctx in _numbers_in_text(sub.text))
    for citation in all_verified_citations:
        supported_entries.extend((v, ctx) for v, _, _, ctx in _numbers_in_text(citation.evidence_quote))
    for qc in dossier.data_and_code_check.quantitative_checks or []:
        supported_entries.extend(
            (v, ctx) for v, _, _, ctx in _numbers_in_text(f"{qc.published_result} {qc.recomputed_result}")
        )
    for comparison in dossier.metric_comparisons or []:
        supported_entries.extend(
            (v, ctx) for v, _, _, ctx in _numbers_in_text(f"{comparison.published.value} {comparison.recomputed.value}")
        )
    supported_numbers = [value for value, _ in supported_entries]

    reported: set[tuple[float, bool]] = set()
    for value, raw, is_percent, context in _numbers_in_text(summary_text):
        decimals = len(re.split(r"[.,]", raw)[1]) if re.search(r"[.,]\d", raw) else 0
        tolerance = max(0.5 * (10 ** -decimals), 1e-6)
        key = (round(value, 6), is_percent)
        if key in reported or value in bound_flagged or _value_supported(value, is_percent, supported_numbers, tolerance):
            continue
        # The figure may exist elsewhere in the paper (abstract, results,
        # table): that is not a contradiction even if it was not a verified citation.
        if _figure_in_chunks(raw, chunks):
            continue
        role = number_role(context)
        unit = number_unit(context)
        related = [
            (candidate, candidate_ctx)
            for candidate, candidate_ctx in supported_entries
            if metric_topic(context) & metric_topic(candidate_ctx)
            and roles_comparable(role, number_role(candidate_ctx))
            and (unit == number_unit(candidate_ctx) or unit == "plain" or number_unit(candidate_ctx) == "plain")
            and not (
                any(marker in candidate_ctx.lower() for marker in SUBPOPULATION_MARKERS)
                and not any(marker in context.lower() for marker in SUBPOPULATION_MARKERS)
            )
        ]
        if not related:
            continue
        nearest, _ = min(related, key=lambda item: abs(value - item[0]))
        if value > 0 and nearest > 0 and max(value, nearest) / min(value, nearest) > 20:
            continue  # clearly different magnitudes
        reported.add(key)
        label = f"{raw}{'%' if is_percent else ''}"
        contradictions.append(
            InternalContradiction(
                contradiction_id=f"IC-{len(contradictions) + 1}",
                sections_involved=["summary", "evidence_check"],
                snippets=[context[:140]],
                locations=["Resumen"],
                compared_values=[f"resumen={label}", f"evidencia más cercana={nearest}"],
                discrepancy_type="summary_value_not_in_evidence",
                severity="low",
                resolution_status="unresolved",
                explanation=(
                    f"No confirmado: el resumen cita {label} y la evidencia comparable más cercana es {nearest}. "
                    "Puede ser otra subpoblación o un redondeo; no se sustituye automáticamente."
                ),
            )
        )

    # 7b. Summary must not turn non-significant results into significant or
    # clinically important benefits.
    evidence_low = " ".join(citation.evidence_quote for citation in all_verified_citations).lower()
    p_matches = re.findall(r"p\s*([=<>])\s*(0?\.\d+)", evidence_low)
    evidence_non_significant = any(
        operator == ">" or float(p) > 0.05 for operator, p in p_matches
    ) or any(phrase in evidence_low for phrase in ("not significant", "no significant", "did not significantly"))
    if evidence_non_significant and re.search(
        r"(?i)clinically (?:significant|important)|importante clínicamente|mejora clínica",
        summary_text,
    ):
        contradictions.append(
            InternalContradiction(
                contradiction_id=f"IC-{len(contradictions) + 1}",
                sections_involved=["summary", "evidence_check"],
                snippets=[summary_text[:140]],
                locations=["Resumen"],
                discrepancy_type="clinical_importance_from_statistical_evidence",
                severity="high",
                resolution_status="flagged_for_authors",
                explanation="El resumen presenta un beneficio clínicamente importante mientras la evidencia verificada no alcanza significación estadística.",
            )
        )
    if evidence_non_significant and _positive_significance_claim(summary_text):
        contradictions.append(
            InternalContradiction(
                contradiction_id=f"IC-{len(contradictions) + 1}",
                sections_involved=["summary", "evidence_check"],
                snippets=[summary_text[:140]],
                locations=["Resumen"],
                discrepancy_type="summary_significance_exceeds_evidence",
                severity="high",
                resolution_status="flagged_for_authors",
                explanation="El resumen afirma una mejora significativa, pero la evidencia verificada reporta p > 0.05 o no significación.",
            )
        )

    # 7c. Percentage in the summary vs an explicit n/N fraction of the SAME
    # quantity (same statistic, unit and population; p vs 1-p allowed).
    flagged_percentages: set[float] = set()
    for value, raw, is_percent, context in _numbers_in_text(summary_text):
        if not is_percent or value in flagged_percentages:
            continue
        role = number_role(context)
        unit = number_unit(context)
        topic = metric_topic(context)
        if not topic:
            continue
        for citation in all_verified_citations:
            quote = citation.evidence_quote or ""
            for match in re.finditer(r"(\d+(?:\.\d+)?)\s*(?:/|of|de)\s*(\d+(?:\.\d+)?)", quote):
                numerator, denominator = float(match.group(1)), float(match.group(2))
                if not denominator:
                    continue
                evidence_context = quote[max(0, match.start() - 80) : match.end() + 80]
                evidence_role = number_role(evidence_context)
                evidence_unit = number_unit(evidence_context)
                if not roles_comparable(role, evidence_role):
                    continue
                if unit != evidence_unit and unit != "plain" and evidence_unit != "plain":
                    continue
                shared_topic = topic & metric_topic(evidence_context)
                if not shared_topic:
                    continue
                # A sub-population figure cannot contradict a global frequency.
                evidence_low = evidence_context.lower()
                summary_low = context.lower()
                if any(marker in evidence_low for marker in SUBPOPULATION_MARKERS) and not any(
                    marker in summary_low for marker in SUBPOPULATION_MARKERS
                ):
                    continue
                expected = numerator / denominator * 100.0
                if frozenset({role, evidence_role}) in COMPLEMENTARY_ROLES:
                    expected = 100.0 - expected  # specificity vs false-positive rate, etc.
                decimals = len(re.split(r"[.,]", raw)[1]) if re.search(r"[.,]\d", raw) else 0
                tolerance = max(0.5 * (10 ** -decimals), 1e-6)
                if abs(value - expected) <= tolerance:
                    continue
                if value > 0 and expected > 0 and max(value, expected) / min(value, expected) > 20:
                    continue
                confirmed = role == evidence_role and len(shared_topic) >= 2
                flagged_percentages.add(value)
                contradictions.append(
                    InternalContradiction(
                        contradiction_id=f"IC-{len(contradictions) + 1}",
                        sections_involved=["summary", "evidence_check"],
                        snippets=[context[:140], quote[max(0, match.start() - 40) : match.end() + 40][:140]],
                        locations=["Resumen", citation.location or citation.source_file],
                        compared_values=[f"resumen={raw}%", f"evidencia={numerator:g}/{denominator:g}={expected:.1f}%"],
                        discrepancy_type="summary_percentage_denominator_mismatch",
                        severity="high" if confirmed else "low",
                        resolution_status="flagged_for_authors" if confirmed else "unresolved",
                        explanation=(
                            f"Contradicción confirmada: el resumen reporta {raw}% y la fracción verificada del mismo estadístico da {expected:.1f}%."
                            if confirmed
                            else f"No confirmado: {raw}% frente a {numerator:g}/{denominator:g}={expected:.1f}%. "
                            "Difieren el estadístico, la unidad o la subpoblación; no se cuenta como contradicción."
                        ),
                    )
                )
                break

    dossier.internal_contradictions = contradictions
    return dossier


def _tokens_ocr(text: object) -> set[str]:
    """Tokens from both the standard and the OCR-tolerant normalization."""
    from verifier import _ocr_normalize

    base = _tokens(text)
    folded = {t for t in re.findall(r"[a-z0-9]+", _ocr_normalize(str(text or ""))) if len(t) >= 3}
    return base | folded


def _extract_verbatim_candidate(claim_text: str, chunk: Any) -> str | None:
    """Extract the highest-overlap verbatim sentence or CSV row from a chunk without altering characters."""
    c_nums = set(re.findall(r"\d+(?:\.\d+)?", claim_text or ""))
    c_toks = _tokens_ocr(claim_text)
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
        # Split on sentence punctuation only: splitting on newlines would cut
        # OCR sentences mid-line and lose the verbatim full sentence.
        sentence_parts = re.split(r"(?<=[.!?])\s+", chunk.text)
        line_parts = chunk.text.splitlines()
        candidates = list(dict.fromkeys(
            part.strip() for part in [*sentence_parts, *line_parts] if len(part.strip()) >= 15
        ))
    best_line = None
    best_score = 0.0
    best_overlap = 0.0
    for cand in candidates:
        cand_toks = _tokens_ocr(cand)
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
        _expand_truncated_quote,
        _source_not_evidence,
        detect_overclaiming,
        detect_statistical_misinterpretation,
        stamp_citation_provenance,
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
                    verdict_before = chk.verdict
                    promoted = False
                    for best_c, best_score in hits:
                        if best_score < 0.15:
                            continue
                        quote = _extract_verbatim_candidate(chk.claim_text, best_c)
                        if not quote:
                            continue
                        if _source_not_evidence(best_c, chk.claim_text, quote):
                            continue  # README/summary sheets/titles are never result evidence
                        expanded = _expand_truncated_quote(quote, best_c)
                        if expanded is None:
                            continue
                        quote = expanded
                        if not verify_quote_in_chunk(quote, best_c):
                            continue
                        loc = f"PDF p. {best_c.page}, {best_c.section}" if best_c.page else f"{best_c.source_file}:L{best_c.line_start or 1}"
                        rel_status = verify_quote_relevance(chk.claim_text, quote)
                        if rel_status != "located_relevant":
                            chk.candidate_evidences.append(
                                EvidenceCandidate(
                                    chunk_id=best_c.chunk_id, source_file=best_c.source_file,
                                    location=loc, quote=quote, retrieval_score=best_score,
                                    state="REJECTED", location_verified=True, text_verified=True,
                                    relevance_verified=False, source_correct=True, location_correct=True,
                                    supports_claim=False, claim_supported=False,
                                    rejection_reason=f"Rechazado en recuperación: {rel_status}.",
                                )
                            )
                            continue
                        overclaim_reason = detect_overclaiming(chk.claim_text, quote)
                        if overclaim_reason is not None:
                            chk.candidate_evidences.append(
                                EvidenceCandidate(
                                    chunk_id=best_c.chunk_id, source_file=best_c.source_file,
                                    location=loc, quote=quote, retrieval_score=best_score,
                                    state="PARTIALLY_SUPPORTS", location_verified=True, text_verified=True,
                                    relevance_verified=True, source_correct=True, location_correct=True,
                                    supports_claim=False, claim_supported=False,
                                    rejection_reason=overclaim_reason,
                                )
                            )
                            continue
                        stat_hit = detect_statistical_misinterpretation(chk.claim_text, quote)
                        if stat_hit is not None:
                            chk.candidate_evidences.append(
                                EvidenceCandidate(
                                    chunk_id=best_c.chunk_id, source_file=best_c.source_file,
                                    location=loc, quote=quote, retrieval_score=best_score,
                                    state="REJECTED", location_verified=True, text_verified=True,
                                    relevance_verified=True, source_correct=True, location_correct=True,
                                    supports_claim=False, claim_supported=False, rejection_reason=stat_hit[1],
                                )
                            )
                            continue
                        # Passed all deterministic grounding checks!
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
                            text_exists=True,
                            location_correct=True,
                            source_correct=True,
                            claim_relevant=True,
                            claim_supported=True,
                            evidence_state="SUPPORTS_CLAIM",
                            support_relation="direct_support",
                            retrieval_score=best_score,
                            match_type="literal",
                        )
                        subclaims_ok = all(sub.verdict == "Verified" for sub in chk.subclaims) if chk.subclaims else True
                        cit.claim_supported = subclaims_ok
                        cit.support_relation = "direct_support" if subclaims_ok else "partial_support"
                        chk.citations.append(cit)
                        stamp_citation_provenance(
                            cit,
                            best_c,
                            paper_id=dossier.paper_id,
                            claim_id=chk.claim_id or f"C{chk.claim_number}",
                        )
                        chk.candidate_evidences.append(
                            EvidenceCandidate(
                                chunk_id=best_c.chunk_id, source_file=best_c.source_file,
                                location=loc, quote=quote, retrieval_score=best_score,
                                state="SUPPORTS_CLAIM" if subclaims_ok else "PARTIALLY_SUPPORTS",
                                location_verified=True, text_verified=True,
                                relevance_verified=True, source_correct=True, location_correct=True,
                                supports_claim=subclaims_ok, claim_supported=subclaims_ok,
                                rejection_reason="" if subclaims_ok else "Evidencia recuperada, pero no todas las subafirmaciones están verificadas.",
                                match_type="literal",
                            )
                        )
                        if subclaims_ok:
                            chk.verdict = "Verified"
                            chk.scientific_status = "SUPPORTED"
                            chk.citation_verification_status = "verified"
                            chk.recovery_status = "evidence_found"
                            chk.rationale = f"{chk.rationale} [Recuperación adaptativa verificada en {loc}.]"
                        else:
                            # A located quote does not verify a composite claim:
                            # unresolved sub-claims keep the main verdict open.
                            chk.verdict = "Cannot be assessed"
                            chk.scientific_status = "PARTIALLY_SUPPORTED"
                            chk.recovery_status = "insufficient_evidence"
                            chk.rationale = (
                                f"{chk.rationale} [Recuperación adaptativa: cita literal localizada en {loc}, "
                                "pero quedan subafirmaciones sin verificar.]"
                            )
                        dossier.evidence_recovery.append(
                            EvidenceRecovery(
                                claim_id=chk.claim_id or f"C{chk.claim_number}",
                                claim_text=chk.claim_text,
                                outcome="evidence_found",
                                searched_scope=[best_c.source_file],
                                candidate_citations=[cit],
                                verdict_before=verdict_before,
                                verdict_after=chk.verdict,
                                explanation=f"Recuperación adaptativa en {loc}: cita literal con controles independientes.",
                                attempts=[{"stage": "adaptive_recovery", "outcome": "evidence_found", "note": loc}],
                                candidates_found=len(hits),
                                evidences_grounded=1,
                                evidences_relevant=1,
                                subclaims_supported=sum(1 for sub in chk.subclaims if sub.verdict == "Verified"),
                                verdict_changed=verdict_before != chk.verdict,
                            )
                        )
                        later_recovered += 1
                        promoted = True
                        break
                    if not promoted:
                        uncovered += 1
                        if hits and hits[0][1] > 0.15:
                            best_c, best_score = hits[0]
                            note = (
                                f"Búsqueda adaptativa revisó {len(hits)} candidatos (mejor={best_c.source_file}, "
                                f"score={best_score}), pero ninguno superó el grounding estricto."
                            )
                            dossier.evidence_recovery.append(
                                EvidenceRecovery(
                                    claim_id=chk.claim_id or f"C{chk.claim_number}",
                                    claim_text=chk.claim_text,
                                    outcome="insufficient_evidence",
                                    searched_scope=sorted({c.source_file for c, _ in hits}),
                                    verdict_before=verdict_before,
                                    verdict_after=chk.verdict,
                                    explanation=note,
                                    attempts=[{"stage": "adaptive_recovery", "outcome": "insufficient_evidence", "note": note}],
                                    candidates_found=len(hits),
                                    candidates_discarded=len(hits),
                                    verdict_changed=verdict_before != chk.verdict,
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


_RECOVERY_OUTCOME_RANK = {
    "not_searched": 0,
    "no_evidence": 1,
    "insufficient_evidence": 2,
    "evidence_found": 3,
    "not_needed": 4,
}


def consolidate_recovery_registry(dossier: ReviewDossier) -> ReviewDossier:
    """Keep one recovery record per claim/sub-claim without losing attempt history."""
    consolidated: dict[tuple[str, str], EvidenceRecovery] = {}
    for record in dossier.evidence_recovery or []:
        key = (record.claim_id, record.subclaim_id)
        existing = consolidated.get(key)
        if existing is None:
            consolidated[key] = record.model_copy(deep=True)
            continue
        existing.searched_scope = list(dict.fromkeys([*existing.searched_scope, *record.searched_scope]))
        seen = {(c.chunk_id, c.normalized_snippet or c.evidence_quote) for c in existing.candidate_citations}
        for citation in record.candidate_citations:
            citation_key = (citation.chunk_id, citation.normalized_snippet or citation.evidence_quote)
            if citation_key not in seen:
                existing.candidate_citations.append(citation)
                seen.add(citation_key)
        existing.attempts.extend(
            record.attempts
            or [{"stage": record.outcome, "outcome": record.outcome, "note": record.explanation}]
        )
        for attr in (
            "candidates_found",
            "candidates_discarded",
            "evidences_grounded",
            "evidences_relevant",
            "subclaims_supported",
        ):
            setattr(existing, attr, getattr(existing, attr) + getattr(record, attr))
        existing.verdict_changed = existing.verdict_changed or record.verdict_changed
        if _RECOVERY_OUTCOME_RANK.get(record.outcome, 0) > _RECOVERY_OUTCOME_RANK.get(existing.outcome, 0):
            existing.outcome = record.outcome
        existing.verdict_after = record.verdict_after
        if record.explanation and record.explanation not in existing.explanation:
            existing.explanation = f"{existing.explanation} {record.explanation}".strip()
    dossier.evidence_recovery = list(consolidated.values())
    return dossier


def _rollup_composite_verdict(check: ClaimCheck) -> None:
    """Apply the single shared aggregation policy to a composite claim."""
    from decision import aggregate_claim_verdict
    from verifier import finalize_verdict_rationale

    verdict, status, _note = aggregate_claim_verdict(check)
    check.verdict = verdict
    check.scientific_status = status
    note_code = note_message = ""
    if check.verdict == "Cannot be assessed":
        pending = [sub.verdict for sub in check.subclaims if sub.verdict != "Verified"]
        if pending:
            note_code = "Sub-claims pending"
            note_message = f"{len(check.subclaims) - len(pending)}/{len(check.subclaims)} verified"
    finalize_verdict_rationale(check, note_code=note_code, note_message=note_message)


_SIGNIFICANCE_TEXT_RE = re.compile(
    r"(significan|differ(?:ed|s|ence)?\s+significantly|p\s*[=<>]|\bZ\s*[=:]|chi|χ²|Fisher|"
    r"odds\s+ratio|hazard\s+ratio|confidence\s+interval)",
    re.IGNORECASE,
)
_Z_TEXT_RE = re.compile(r"\bZ\s*[=:]?\s*(-?\d+(?:[.,]\d+)?)", re.IGNORECASE)
_P_TEXT_RE = re.compile(r"\bP\s*[=<>]\s*(\d*[.,]?\d+)", re.IGNORECASE)
_NEGATED_SIGNIFICANCE_RE = re.compile(
    r"\b(?:not|no|without|did not|does not|was not|were not)\b[^.;]{0,50}\b(?:significant|significantly|significance)\b",
    re.IGNORECASE,
)


def _claim_statistic_values(text: str) -> tuple[set[str], set[str]]:
    """Z and P values written in a claim or in a check result."""
    z = {m.group(1).replace(",", ".") for m in _Z_TEXT_RE.finditer(text or "")}
    p = {m.group(1).replace(",", ".") for m in _P_TEXT_RE.finditer(text or "")}
    return z, p


def _failing_check_supports(text: str, checks: list[QuantitativeCheck]) -> bool:
    """True when a linked, failing check reports the same statistic.

    Only an execution-backed check that already carries the paper's own
    statistic can justify treating a significance sub-claim separately; a free
    number in the prose never does.
    """
    z, p = _claim_statistic_values(text)
    for check in checks:
        if not check.execution_id or check.status not in {"discrepancy", "not_reproducible"}:
            continue
        check_z, check_p = _claim_statistic_values(check.published_result or "")
        if (z and z & check_z) or (p and p & check_p):
            return True
    return False


def _join_verified_subclaims(subclaims: list[Any]) -> str:
    parts: list[str] = []
    for sub in subclaims:
        text = re.sub(r"^\s*\d+[a-z]?[).:]\s*", "", (getattr(sub, "text", "") or "").strip())
        parts.append(text.rstrip(". "))
    return "; ".join(part for part in parts if part) + "."


def _value_spelling_in_quote(value: Any, quote: str) -> str | None:
    """Return the literal numeric spelling matching a transcribed value."""
    try:
        target = float(value)
    except (TypeError, ValueError):
        return None
    for match in re.finditer(r"(?<![A-Za-z])\d+(?:[.,]\d+)?", quote or ""):
        raw = match.group(0)
        try:
            if abs(float(raw.replace(",", ".")) - target) < 1e-9:
                return raw
        except ValueError:
            continue
    return None


def _reported_stat_field(item: Any, key: str, default: Any = None) -> Any:
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def _reported_stat_source_quote(
    statistic_input: Any,
    chunks: list[Any],
    claim_terms: set[str],
) -> tuple[Any, str] | None:
    """Find a literal quote containing all transcribed values, including OCR variants.

    The model's quote is preferred only when it is present in an indexed chunk.
    If OCR converted a symbol (for example, ``+/-`` to ``t``), retrieve an exact
    span around the complete numeric signature from one chunk. No approximate
    quote is accepted or emitted.
    """
    supplied_quote = str(_reported_stat_field(statistic_input, "evidence_quote", "") or "").strip()
    for chunk in chunks:
        if supplied_quote and verify_quote_in_chunk(supplied_quote, chunk):
            return chunk, supplied_quote

    values = [
        *_reported_stat_field(statistic_input, "frequencies", [])[:2],
        *_reported_stat_field(statistic_input, "standard_errors", [])[:2],
        _reported_stat_field(statistic_input, "published_value"),
        _reported_stat_field(statistic_input, "published_p"),
    ]
    values = [value for value in values if value is not None]
    if len(values) < 3:
        return None

    number_pattern = re.compile(r"(?<![A-Za-z])\d+(?:[.,]\d+)?(?:e[+−-]?\d+)?", re.IGNORECASE)
    for chunk in chunks:
        text = getattr(chunk, "text", "") or ""
        matches = list(number_pattern.finditer(text))
        locations: list[tuple[int, int]] = []
        for value in values:
            try:
                target = float(value)
            except (TypeError, ValueError):
                locations = []
                break
            occurrence = next(
                (
                    match
                    for match in matches
                    if abs(float(match.group(0).replace(",", ".")) - target) < 1e-9
                ),
                None,
            )
            if occurrence is None:
                locations = []
                break
            locations.append((occurrence.start(), occurrence.end()))
        if len(locations) != len(values):
            continue
        start = max(0, min(left for left, _ in locations) - 180)
        end = min(len(text), max(right for _, right in locations) + 30)
        while start > 0 and text[start - 1] not in " \n\t":
            start -= 1
        while end < len(text) and text[end] not in " \n\t":
            end += 1
        quote = text[start:end].strip()
        if (
            len(quote) <= 1200
            and len(claim_terms & _claim_terms(quote)) >= 3
            and verify_quote_in_chunk(quote, chunk)
        ):
            return chunk, quote
    return None


def _pending_reported_stat_claim(
    text: str,
    statistic_inputs: Iterable[Any],
    checks: list[QuantitativeCheck],
    chunks: list[Any],
) -> tuple[str, Citation] | None:
    """Build a pending statistic claim from a matched check and literal source quote."""
    terms = _claim_terms(text)
    if not terms:
        return None
    for item in statistic_inputs:
        statistic = str(_reported_stat_field(item, "statistic", "z") or "z").lower()
        published_value = _reported_stat_field(item, "published_value")
        published_p = _reported_stat_field(item, "published_p")
        if published_value is None:
            continue
        source_quote = _reported_stat_source_quote(item, chunks, terms)
        if source_quote is None:
            continue
        chunk, quote = source_quote
        if not any(
            check.status == "discrepancy"
            and check.comparability in {"not_equivalent", "uncertain"}
            and check.execution_id
            and _failing_check_supports(quote, [check])
            for check in checks
        ):
            continue
        literal_statistic = _value_spelling_in_quote(published_value, quote)
        literal_p = _value_spelling_in_quote(published_p, quote) if published_p is not None else None
        if literal_statistic is None or (published_p is not None and literal_p is None):
            continue
        citation = _citation_for_quote(
            chunk,
            quote,
            "Cita literal con el estadístico publicado cuya equivalencia no se pudo establecer.",
        )
        if not citation.verified:
            continue
        label = {"z": "Z", "chi2": "chi-square", "fisher": "Fisher exact-test"}.get(statistic, statistic)
        pending_text = f"The reported {label} statistic was {literal_statistic}"
        if literal_p is not None:
            pending_text += f" (P = {literal_p})"
        return pending_text + ".", citation
    return None


def _split_flat_claims_from_reported_statistics(
    dossier: ReviewDossier,
    chunks: list[Any],
    checks: list[QuantitativeCheck],
    next_number: int,
) -> tuple[list[ClaimCheck], list[tuple[str, str]]]:
    """Split a flat result/significance claim when the source quote grounds both.

    The model can omit subclaims entirely. In that case, only create a separate
    pending statistic claim when a declared statistic matches an execution-
    backed failing check and the full literal quote is available in indexed
    evidence. The measurement claim keeps the quoted estimates; significance
    is never promoted by this pass.
    """
    new_claims: list[ClaimCheck] = []
    rewrites: list[tuple[str, str]] = []
    for claim in list(dossier.evidence_check):
        original_text = claim.claim_text or ""
        if claim.subclaims or not _SIGNIFICANCE_TEXT_RE.search(original_text):
            continue
        if _NEGATED_SIGNIFICANCE_RE.search(original_text):
            continue
        claim_terms = _claim_terms(original_text)
        if not claim_terms:
            continue

        for statistic_input in dossier.reported_statistics or []:
            statistic = str(_reported_stat_field(statistic_input, "statistic", "z") or "z").lower()
            published_value = _reported_stat_field(statistic_input, "published_value")
            published_p = _reported_stat_field(statistic_input, "published_p")
            if published_value is None:
                continue
            source_quote = _reported_stat_source_quote(statistic_input, chunks, claim_terms)
            if source_quote is None:
                continue
            chunk, quote = source_quote
            relevant_checks = [
                check for check in checks
                if (
                    check.status == "discrepancy"
                    and check.comparability in {"not_equivalent", "uncertain"}
                    and check.execution_id
                    and _failing_check_supports(quote, [check])
                )
            ]
            if not relevant_checks:
                continue
            frequencies = list(_reported_stat_field(statistic_input, "frequencies", []) or [])
            standard_errors = list(_reported_stat_field(statistic_input, "standard_errors", []) or [])
            literal_frequencies = [_value_spelling_in_quote(value, quote) for value in frequencies[:2]]
            literal_errors = [_value_spelling_in_quote(value, quote) for value in standard_errors[:2]]
            if len(literal_frequencies) != 2 or any(value is None for value in literal_frequencies):
                continue
            if standard_errors and (len(literal_errors) != 2 or any(value is None for value in literal_errors)):
                continue

            citation = _citation_for_quote(
                chunk,
                quote,
                "Cita literal con las estimaciones y el estadístico declarado.",
            )
            if not citation.verified:
                continue
            old_text = original_text
            measurement_text = re.sub(
                r"\b(?:statistically\s+)?significant(?:ly)?\b", "", original_text,
                flags=re.IGNORECASE,
            )
            measurement_text = re.sub(r"\s+([,.;:])", r"\1", measurement_text)
            measurement_text = re.sub(r"\s{2,}", " ", measurement_text).strip()
            measurement_text = measurement_text.rstrip(".; ")
            reported_pair = f"{literal_frequencies[0]} vs {literal_frequencies[1]}"
            if standard_errors:
                reported_pair = (
                    f"{literal_frequencies[0]} ± {literal_errors[0]} vs "
                    f"{literal_frequencies[1]} ± {literal_errors[1]}"
                )
            measurement_text = f"{measurement_text} (reported estimates: {reported_pair})."

            statistic_label = {"z": "Z", "chi2": "chi-square", "fisher": "Fisher exact-test"}.get(
                statistic, statistic
            )
            literal_statistic = _value_spelling_in_quote(published_value, quote)
            literal_p = _value_spelling_in_quote(published_p, quote) if published_p is not None else None
            if literal_statistic is None or (published_p is not None and literal_p is None):
                continue
            pending_text = f"The reported {statistic_label} statistic was {literal_statistic}"
            if literal_p is not None:
                pending_text += f" (P = {literal_p})"
            pending_text += "."
            if any(
                existing.verdict == "Cannot be assessed"
                and _norm(existing.claim_text) == _norm(pending_text)
                for existing in dossier.evidence_check
            ):
                continue

            claim.claim_text = measurement_text
            claim.verdict = "Verified"
            claim.scientific_status = "SUPPORTED"
            claim.citation_verification_status = "verified"
            claim.citations = [citation]
            claim.rationale = (
                "The reported estimates are transcribed from a literal source quote. "
                "The associated significance claim is listed separately because the "
                "declared test was not reproduced and its method is not equivalent or declared."
            )
            rewrites.append((old_text, measurement_text))
            new_claims.append(
                ClaimCheck(
                    claim_id=f"C{next_number}",
                    claim_number=next_number,
                    claim_text=pending_text,
                    verdict="Cannot be assessed",
                    scientific_status="INSUFFICIENT_EVIDENCE",
                    citation_verification_status="verified",
                    rationale=(
                        "The paper reports this statistic, but the linked deterministic "
                        "recalculation does not reproduce it and the variance/test method "
                        "is not declared."
                    ),
                    citations=[citation],
                )
            )
            next_number += 1
            break
    return new_claims, rewrites


def split_measurement_and_significance(
    dossier: ReviewDossier,
    chunks: Iterable[Any] | None = None,
) -> ReviewDossier:
    """Give a pending significance assertion its own top-level claim.

    A composite claim that bundles verified measurements with a significance
    assertion that a linked deterministic check could not reproduce answers two
    different questions. The assertion moves to its own claim with the pending
    verdict; the parent keeps only the verified measurements and is rebuilt
    from their text. This decomposes the claim and never upgrades the pending
    assertion, so a composite claim is still never Verified while a mandatory
    sub-claim remains unverified.
    """
    chunk_list = list(chunks or [])
    checks = list(dossier.data_and_code_check.quantitative_checks or [])
    if not checks or not dossier.evidence_check:
        return dossier

    next_number = max((c.claim_number for c in dossier.evidence_check), default=0) + 1
    new_claims: list[ClaimCheck] = []
    rewrites: list[tuple[str, str]] = []
    for claim in dossier.evidence_check:
        subclaims = list(claim.subclaims or [])
        if subclaims and chunks:
            for subclaim in subclaims:
                sub_text = getattr(subclaim, "text", "") or ""
                if (
                    subclaim.verdict != "Verified"
                    or not _SIGNIFICANCE_TEXT_RE.search(sub_text)
                    or _NEGATED_SIGNIFICANCE_RE.search(sub_text)
                ):
                    continue
                pending = _pending_reported_stat_claim(
                    f"{claim.claim_text} {sub_text} {subclaim.rationale}",
                    dossier.reported_statistics or [],
                    checks,
                    chunk_list,
                )
                if pending is None:
                    continue
                pending_text, citation = pending
                subclaim.text = pending_text
                subclaim.verdict = "Cannot be assessed"
                subclaim.rationale = (
                    "El estadístico aparece en una cita literal, pero el chequeo determinista "
                    "enlazado no lo reproduce y el método no está declarado."
                )
                subclaim.citations = [citation]
        if len(subclaims) < 2:
            continue
        verified = [sub for sub in subclaims if sub.verdict == "Verified"]
        pending = [
            sub
            for sub in subclaims
            if sub.verdict == "Cannot be assessed"
            and _SIGNIFICANCE_TEXT_RE.search(getattr(sub, "text", "") or "")
            and re.search(r"\d", getattr(sub, "text", "") or "")
            and _failing_check_supports(getattr(sub, "text", "") or "", checks)
        ]
        if not verified or not pending:
            continue
        existing = {_norm(c.claim_text) for c in dossier.evidence_check}
        moved = [sub for sub in pending if _norm(sub.text) not in existing]
        if not moved:
            continue
        old_text = claim.claim_text
        moved_ids = {id(sub) for sub in moved}
        claim.subclaims = [sub for sub in subclaims if id(sub) not in moved_ids]
        if claim.subclaims and all(sub.verdict == "Verified" for sub in claim.subclaims):
            claim.claim_text = _join_verified_subclaims(claim.subclaims)
            claim.citations = [citation for sub in claim.subclaims for citation in sub.citations]
            if _norm(old_text) != _norm(claim.claim_text):
                rewrites.append((old_text, claim.claim_text))
        _rollup_composite_verdict(claim)
        for sub in moved:
            new_claims.append(
                ClaimCheck(
                    claim_id=f"C{next_number}",
                    claim_number=next_number,
                    claim_text=sub.text.strip(),
                    verdict="Cannot be assessed",
                    scientific_status="INSUFFICIENT_EVIDENCE",
                    rationale=sub.rationale,
                    citations=list(sub.citations),
                )
            )
            next_number += 1

    flat_claims, flat_rewrites = _split_flat_claims_from_reported_statistics(
        dossier, chunk_list, checks, next_number
    )
    new_claims.extend(flat_claims)
    rewrites.extend(flat_rewrites)
    if not new_claims:
        return dossier
    dossier.evidence_check.extend(new_claims)
    main_claims = list(dossier.main_claims or [])
    for old_text, new_text in rewrites:
        main_claims = [new_text if _norm(item) == _norm(old_text) else item for item in main_claims]
    for claim in new_claims:
        if not any(_norm(item) == _norm(claim.claim_text) for item in main_claims):
            main_claims.append(claim.claim_text)
    dossier.main_claims = main_claims
    return dossier


SEMANTIC_RETRIEVER = None


def search_semantic_evidence(claim_text: str, chunks: Iterable[Any], limit: int = 6) -> list[dict[str, Any]]:
    """Optional semantic-retrieval hook; it never verifies anything by itself.

    An integration may set ``SEMANTIC_RETRIEVER`` to a callable returning
    ``[{"chunk": ..., "quote": ..., "score": ...}]``. Without an embedding
    backend this returns nothing instead of pretending to be semantic.
    """
    if SEMANTIC_RETRIEVER is None:
        return []
    try:
        return list(SEMANTIC_RETRIEVER(claim_text, list(chunks), limit))
    except Exception:
        return []


def _adjacent_chunks(chunk: Any, chunks: list[Any]) -> list[Any]:
    """Return indexed neighbours of a chunk (same file, same or adjacent page)."""
    page = getattr(chunk, "page", None)
    out = []
    for other in chunks:
        if getattr(other, "chunk_id", None) == getattr(chunk, "chunk_id", None):
            continue
        if getattr(other, "source_file", None) != getattr(chunk, "source_file", None):
            continue
        other_page = getattr(other, "page", None)
        if page is None or other_page is None:
            if getattr(other, "line_start", None) and getattr(chunk, "line_start", None):
                if abs(other.line_start - chunk.line_start) <= 40:
                    out.append(other)
            continue
        if abs(other_page - page) <= 1:
            out.append(other)
    return out[:4]


def recover_subclaim_evidence(dossier: ReviewDossier, chunks: Iterable[Any]) -> ReviewDossier:
    """Retrieve exact quotes for sub-claims that have no verified citation.

    Retrieval and verification are separate stages:

    A. retrieval proposes sentences from indexed chunks (term search, BM25,
       adjacent chunks, alternative numeric queries, and an optional semantic
       hook);
    B. verification checks the quote literally against the chunk and runs
       independent relevance, overclaim and statistical guards;
    C. presentation keeps the rejected candidates with their match type and
       reason.

    A paraphrase is never promoted to a citation, and semantic similarity alone
    never verifies anything.
    """
    from models import EvidenceCandidate
    from verifier import (
        _expand_truncated_quote,
        _source_not_evidence,
        detect_overclaiming,
        detect_statistical_misinterpretation,
        ensure_subclaim_ids,
        stamp_citation_provenance,
        verify_quote_in_chunk,
        verify_quote_relevance,
    )

    chunk_list = list(chunks)
    try:
        from perf import HybridRetriever

        retriever = HybridRetriever(chunk_list)
    except Exception:
        retriever = None

    for check in dossier.evidence_check or []:
        ensure_subclaim_ids(check)
        for sub in check.subclaims or []:
            if any(cit.verified for cit in sub.citations or []):
                continue

            # A. Retrieval (recall only; nothing is accepted here).
            proposals: list[dict[str, Any]] = []
            queries = [q for q in (sub.text, check.claim_text) if q]
            numbers = sorted(_numbers(sub.text))
            if numbers:
                queries.append(" ".join(f"{n:g}" for n in numbers))
            for query in queries:
                for item in search_evidence(query, chunk_list, limit=4):
                    proposals.append(
                        {"chunk": item["chunk"], "quote": item["quote"], "score": float(item.get("score", 0.0)), "match_type": "terms"}
                    )
                if retriever is not None:
                    for chunk, score in retriever.search(query, top_k=3):
                        quote = _extract_verbatim_candidate(sub.text, chunk)
                        if quote:
                            proposals.append({"chunk": chunk, "quote": quote, "score": float(score), "match_type": "bm25"})
                for item in search_semantic_evidence(query, chunk_list, limit=3):
                    proposals.append(
                        {"chunk": item["chunk"], "quote": item["quote"], "score": float(item.get("score", 0.0)), "match_type": "semantic"}
                    )
            # Adaptive step: consult neighbours of the best retrieved chunk.
            if proposals:
                best = max(proposals, key=lambda item: item["score"])
                for neighbour in _adjacent_chunks(best["chunk"], chunk_list):
                    quote = _extract_verbatim_candidate(sub.text, neighbour)
                    if quote:
                        proposals.append({"chunk": neighbour, "quote": quote, "score": best["score"], "match_type": "bm25"})

            # B/C. Verification and presentation.
            seen: set[tuple[str, str]] = set()
            for proposal in proposals:
                chunk = proposal["chunk"]
                quote = proposal["quote"]
                key = (chunk.chunk_id, _norm(quote))
                if key in seen:
                    continue
                seen.add(key)
                literal_before = verify_quote_in_chunk(quote, chunk)
                expanded = _expand_truncated_quote(quote, chunk)
                if expanded is None:
                    reason = (
                        "Paráfrasis o resumen: el fragmento no es una cita literal del documento."
                        if not literal_before
                        else "Cita truncada a mitad de palabra/frase y no se pudo extender."
                    )
                    check.candidate_evidences.append(
                        EvidenceCandidate(
                            chunk_id=chunk.chunk_id,
                            source_file=chunk.source_file,
                            location=_location(chunk),
                            quote=quote,
                            retrieval_score=proposal["score"],
                            state="REJECTED",
                            location_verified=True,
                            text_verified=False,
                            relevance_verified=False,
                            supports_claim=False,
                            rejection_reason=reason,
                            match_type=proposal["match_type"],  # type: ignore[arg-type]
                        )
                    )
                    continue
                quote = expanded
                literal = verify_quote_in_chunk(quote, chunk)
                display_match = "literal" if literal else proposal["match_type"]
                if not literal:
                    check.candidate_evidences.append(
                        EvidenceCandidate(
                            chunk_id=chunk.chunk_id,
                            source_file=chunk.source_file,
                            location=_location(chunk),
                            quote=quote,
                            retrieval_score=proposal["score"],
                            state="REJECTED",
                            location_verified=True,
                            text_verified=False,
                            relevance_verified=False,
                            supports_claim=False,
                            rejection_reason="Paráfrasis o resumen: el fragmento no es una cita literal del documento.",
                            match_type=display_match,  # type: ignore[arg-type]
                        )
                    )
                    continue
                source_reason = _source_not_evidence(chunk, sub.text, quote)
                if source_reason:
                    check.candidate_evidences.append(
                        EvidenceCandidate(
                            chunk_id=chunk.chunk_id,
                            source_file=chunk.source_file,
                            location=_location(chunk),
                            quote=quote,
                            retrieval_score=proposal["score"],
                            state="REJECTED",
                            location_verified=True,
                            text_verified=True,
                            relevance_verified=False,
                            supports_claim=False,
                            rejection_reason=source_reason,
                            match_type=display_match,  # type: ignore[arg-type]
                        )
                    )
                    continue
                relevance = verify_quote_relevance(sub.text, quote)
                if relevance != "located_relevant":
                    check.candidate_evidences.append(
                        EvidenceCandidate(
                            chunk_id=chunk.chunk_id,
                            source_file=chunk.source_file,
                            location=_location(chunk),
                            quote=quote,
                            retrieval_score=proposal["score"],
                            state="REJECTED",
                            location_verified=True,
                            text_verified=True,
                            relevance_verified=False,
                            supports_claim=False,
                            rejection_reason=f"Rechazado: {relevance}.",
                            match_type=display_match,  # type: ignore[arg-type]
                        )
                    )
                    continue
                overclaim = detect_overclaiming(sub.text, quote)
                stat_hit = detect_statistical_misinterpretation(sub.text, quote)
                if overclaim or stat_hit:
                    reason = overclaim or stat_hit[1]
                    check.candidate_evidences.append(
                        EvidenceCandidate(
                            chunk_id=chunk.chunk_id,
                            source_file=chunk.source_file,
                            location=_location(chunk),
                            quote=quote,
                            retrieval_score=proposal["score"],
                            state="PARTIALLY_SUPPORTS",
                            location_verified=True,
                            text_verified=True,
                            relevance_verified=True,
                            supports_claim=False,
                            rejection_reason=reason,
                            match_type=display_match,  # type: ignore[arg-type]
                        )
                    )
                    continue
                citation = Citation(
                    chunk_id=chunk.chunk_id,
                    source_file=chunk.source_file,
                    location=_location(chunk),
                    evidence_quote=quote,
                    pdf_page=getattr(chunk, "page", None),
                    printed_page=getattr(chunk, "printed_page", None),
                    line_start=getattr(chunk, "line_start", None),
                    line_end=getattr(chunk, "line_end", None),
                    verified=True,
                    text_exists=True,
                    location_correct=True,
                    source_correct=True,
                    claim_relevant=True,
                    claim_supported=True,
                    support_relation="direct_support",
                    evidence_state="SUPPORTS_CLAIM",
                    match_type="literal",
                    why_relevant="Cita literal recuperada para la subafirmación y validada de forma independiente.",
                )
                stamp_citation_provenance(
                    citation,
                    chunk,
                    paper_id=dossier.paper_id,
                    claim_id=check.claim_id or f"C{check.claim_number}",
                )
                sub.citations.append(citation)
                sub.verdict = "Verified"
                sub.rationale = _append_note(sub.rationale, "[Evidencia literal recuperada del documento indexado.]")
                check.candidate_evidences.append(
                    EvidenceCandidate(
                        chunk_id=chunk.chunk_id,
                        source_file=chunk.source_file,
                        location=_location(chunk),
                        quote=quote,
                        retrieval_score=proposal["score"],
                        state="SUPPORTS_CLAIM",
                        location_verified=True,
                        text_verified=True,
                        relevance_verified=True,
                        supports_claim=True,
                        claim_supported=True,
                        match_type="literal",
                    )
                )
                break
        _rollup_composite_verdict(check)
    return dossier


def finalize_all_rationales(dossier: ReviewDossier) -> ReviewDossier:
    """Regenerate every claim/sub-claim rationale from its FINAL verdict.

    Idempotent and order-independent: it runs after every stage that can change
    a verdict, so no automatic note can contradict the displayed verdict.
    """
    from verifier import finalize_verdict_rationale

    for check in dossier.evidence_check or []:
        code = message = ""
        pending = [sub.verdict for sub in check.subclaims if sub.verdict != "Verified"]
        if check.verdict == "Cannot be assessed":
            if check.subclaims and pending:
                code = "Sub-claims pending"
                message = f"{len(check.subclaims) - len(pending)}/{len(check.subclaims)} verified"
            elif not check.citations:
                code = "No verified citation"
                message = "no citation passed literal, location and relevance checks"
        finalize_verdict_rationale(check, note_code=code, note_message=message)
        for sub in check.subclaims or []:
            sub_code = sub_message = ""
            if sub.verdict == "Cannot be assessed":
                if not sub.citations:
                    sub_code, sub_message = "No verified citation", "no citation passed grounding"
                else:
                    sub_code, sub_message = "Pending support", "citation did not pass all independent checks"
            finalize_verdict_rationale(sub, note_code=sub_code, note_message=sub_message)
    return dossier


_CORRECTION_FILE_RE = re.compile(r"(?i)correction|erratum|errata|corrigendum")
_CORRECTION_STATEMENT_RE = re.compile(
    r"(?i)[^.\n]{0,200}(?:should read|should have been|should be|instead of|incorrectly|incorrect|reversed|inverted|regret)[^.\n]{0,320}"
)
_CORRECTION_PAIR_RE = re.compile(
    r"(?P<old>\d+(?:[.,]\d+)?)\s*(?:should\s+(?:read|be|have\s+been)|instead\s+of|was\s+incorrectly(?:\s+reported\s+as)?)\s*(?P<new>\d+(?:[.,]\d+)?)",
    re.IGNORECASE,
)
_CORRECTION_DOT = "\u0002"


def _protect_decimal_dots(text: str) -> str:
    """Keep 0.45 as one token so sentence terminators do not cut it."""
    return re.sub(r"(?<=\d)\.(?=\d)", _CORRECTION_DOT, text or "")


def _sentence_with_number(text: str, number: str) -> str:
    """The shortest literal sentence containing ``number``, or ''."""
    for sentence in re.split(r"(?<=[.!?])\s+", text or ""):
        if number in sentence:
            return sentence.strip()
    return ""


def _replace_number(text: str, old: str, new: str) -> str:
    """Replace a whole numeric token, never part of a longer number."""
    return re.sub(rf"(?<![\d.]){re.escape(old)}(?![\d])", new, text or "", count=1)


def extract_corrections(dossier: ReviewDossier, chunks: Iterable[Any]) -> ReviewDossier:
    """COR-01: read corrections inside the folder and check whether this copy already has them.

    A correction is part of the paper package, not a third-party assessment. It
    is never cited as a result: it is registered, mapped to affected claims, and
    only produces a possible finding when the corrected value is absent.

    When the correction gives an old -> new value and the affected sub-claim
    still quotes the old one, the sub-claim is rewritten with the corrected
    value. One consolidated ``[COR-01: ...]`` note per claim records the literal
    correction and paper sentences; it is stored in ``recovery_note`` because
    final rationales are regenerated from verdicts later.
    """
    chunk_list = list(chunks)
    correction_chunks = [c for c in chunk_list if _CORRECTION_FILE_RE.search(getattr(c, "source_file", ""))]
    if not correction_chunks:
        return dossier
    paper_numbers = {
        number.replace(",", ".")
        for chunk in chunk_list
        if not _CORRECTION_FILE_RE.search(chunk.source_file)
        for number in re.findall(r"\d+(?:[.,]\d+)?", chunk.text or "")
    }
    existing = {record.correction_id for record in dossier.correction_register}
    claims_by_id = {(check.claim_id or f"C{check.claim_number}"): check for check in dossier.evidence_check}
    correction_notes: dict[str, list[str]] = {}
    for chunk in correction_chunks:
        protected_text = _protect_decimal_dots(chunk.text or "")
        for match in _CORRECTION_STATEMENT_RE.finditer(protected_text):
            statement = _WS_RE.sub(" ", match.group(0).replace(_CORRECTION_DOT, ".")).strip()
            if len(statement) < 25:
                continue
            numbers = {number.replace(",", ".") for number in re.findall(r"\d+(?:[.,]\d+)?", statement)}
            if not numbers:
                status, paper_says = "cannot_map", ""
            else:
                present = {number for number in numbers if number in paper_numbers}
                status = "already_applied" if present == numbers else "not_applied_in_this_copy"
                paper_says = (
                    "todos los valores corregidos ya aparecen en el paper"
                    if present == numbers
                    else f"valores de la corrección no encontrados en el paper: {sorted(numbers - present)[:5]}"
                )
            correction_id = "COR-" + hashlib.sha256(f"{chunk.chunk_id}|{statement}".encode("utf-8")).hexdigest()[:8]
            if correction_id in existing:
                continue
            existing.add(correction_id)
            affected = [
                (check.claim_id or f"C{check.claim_number}")
                for check in dossier.evidence_check
                if numbers
                & set(
                    re.findall(
                        r"\d+(?:\.\d+)?",
                        f"{check.claim_text} {' '.join(citation.evidence_quote for citation in check.citations)}",
                    )
                )
            ]
            citation = None
            if verify_quote_in_chunk(statement, chunk):
                citation = Citation(
                    chunk_id=chunk.chunk_id,
                    source_file=chunk.source_file,
                    location=_location(chunk),
                    evidence_quote=statement,
                    verified=True,
                    text_exists=True,
                    location_correct=True,
                    source_correct=True,
                    claim_relevant=True,
                )
            # Literal paper sentence for the uncorrected value (never the correction file).
            paper_quote, paper_location = "", ""
            for number in sorted(numbers):
                for paper_chunk in chunk_list:
                    if _CORRECTION_FILE_RE.search(paper_chunk.source_file):
                        continue
                    sentence = _sentence_with_number(paper_chunk.text or "", number)
                    if sentence and verify_quote_in_chunk(sentence, paper_chunk):
                        paper_quote, paper_location = sentence, _location(paper_chunk)
                        break
                if paper_quote:
                    break
            pairs = [
                (pair.group("old").replace(",", "."), pair.group("new").replace(",", "."))
                for pair in _CORRECTION_PAIR_RE.finditer(statement)
            ]
            for claim_id in affected:
                claim = claims_by_id.get(claim_id)
                if claim is None:
                    continue
                notes = correction_notes.setdefault(claim_id, [])
                if citation:
                    notes.append(f'corrección "{statement[:140]}" ({citation.location})')
                else:
                    notes.append(f"corrección: {statement[:140]}")
                if paper_quote:
                    notes.append(f'paper "{paper_quote[:140]}" ({paper_location})')
                for old, new in pairs:
                    rewritten = []
                    for sub in claim.subclaims:
                        if old in (sub.text or ""):
                            sub.text = _replace_number(sub.text, old, new)
                            rewritten.append(sub.subclaim_id or "subafirmación")
                    notes.append(
                        f"valor {old} -> {new}" + (f" en {', '.join(rewritten)}" if rewritten else " (sin subafirmación con ese valor)")
                    )
            dossier.correction_register.append(
                CorrectionRecord(
                    correction_id=correction_id,
                    correction_file=chunk.source_file,
                    location=_location(chunk),
                    statement=statement,
                    paper_says=paper_says,
                    status=status,  # type: ignore[arg-type]
                    affected_claim_ids=affected,
                    citation=citation,
                )
            )
            if status == "not_applied_in_this_copy" and affected:
                dossier.findings.append(
                    Finding(
                        finding_type="apparent_discrepancy",
                        statement=f"Corrección de la carpeta no aplicada en esta copia: {statement[:180]}",
                        evidence_source=chunk.source_file,
                        locations=[_location(chunk)] + ([paper_location] if paper_location else []),
                        citations=[citation] if citation else [],
                        severity="medium",
                        confidence="Medium",
                        explanation=paper_says,
                        recommended_action="Comprobar si el claim usa el valor corregido.",
                        origin="deterministic",
                    )
                )
    # One consolidated notes list per claim, kept in a durable field.
    for claim_id, notes in correction_notes.items():
        claim = claims_by_id.get(claim_id)
        if claim is None:
            continue
        unique = list(dict.fromkeys(notes))
        block = "[COR-01: " + "; ".join(unique) + "]"
        existing_note = claim.recovery_note or ""
        if "[COR-01:" in existing_note:
            existing_note = re.sub(r"\s*\[COR-01:[^\]]*\]", "", existing_note).strip()
        claim.recovery_note = (existing_note + " " + block).strip()
    return dossier


def _question_topic_bucket(text: str) -> str:
    low = _norm(text)
    if any(k in low for k in ("reclassif", "reclasif")):
        return "reclassification"
    if any(k in low for k in ("denominator", "denominador", "sample size", "tamaño de muestra", "tamano de muestra")):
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


def deduplicate_author_questions(
    questions: Iterable[str], verified_quotes_text: str = ""
) -> tuple[list[str], list[dict[str, str]]]:
    """Group author questions about the same problem; keep genuinely distinct ones.

    Numeric signatures guard every merge: two questions about the same topic but
    with different figures (for example 4% vs 2.6%) stay separate because they
    point at different evidence.
    """
    cleaned: list[str] = []
    merged: list[dict[str, str]] = []
    seen_by_bucket: dict[str, list[tuple[set[str], set[str], str]]] = {}
    for question in questions:
        text = _WS_RE.sub(" ", str(question)).strip()
        if not text:
            continue
        bucket = _question_topic_bucket(text)
        tokens = _tokens(text)
        numbers = set(re.findall(r"\d+(?:\.\d+)?", text))
        previous = seen_by_bucket.setdefault(bucket, [])
        threshold = 0.35 if bucket != "other" else 0.70
        narrow = bucket in {"reclassification", "supplement", "reproduction"}
        duplicate_of = next(
            (
                prev_text
                for prev_tokens, prev_numbers, prev_text in previous
                if tokens
                and prev_tokens
                and not (numbers and prev_numbers and numbers != prev_numbers)
                and (
                    len(tokens & prev_tokens) / max(len(tokens | prev_tokens), 1) >= threshold
                    or (bucket != "other" and numbers and prev_numbers and numbers == prev_numbers)
                    or (narrow and not (numbers and prev_numbers and numbers != prev_numbers))
                )
            ),
            None,
        )
        if duplicate_of is not None:
            merged.append({"kept": duplicate_of, "merged": text, "bucket": bucket})
            continue
        if (
            len(tokens) >= 4
            and verified_quotes_text
            and sum(1 for token in tokens if token in verified_quotes_text) / len(tokens) >= 0.85
        ):
            merged.append({"kept": "verified evidence", "merged": text, "bucket": bucket})
            continue
        previous.append((tokens, numbers, text))
        cleaned.append(text)
    return cleaned, merged


_QUESTION_TEMPLATES = {
    "en": {
        "confirmed_error": "Could you clarify or correct the confirmed discrepancy: {statement}?",
        "confirmed_contradiction": "How is the confirmed contradiction reconciled: {statement}?",
        "apparent_discrepancy": "Could you clarify the apparent discrepancy: {statement}?",
        "missing_information": "Could you provide the missing information: {statement}?",
        "methodological_limitation": "Could you justify or bound the methodological limitation: {statement}?",
        "not_reproducible": "Could you share the data, parameters or code needed to reproduce: {statement}?",
        "insufficient_evidence": "Could you provide the evidence that is missing for: {statement}?",
    },
    "es": {
        "confirmed_error": "¿Pueden aclarar o corregir la discrepancia confirmada: {statement}?",
        "confirmed_contradiction": "¿Cómo se reconcilia la contradicción confirmada: {statement}?",
        "apparent_discrepancy": "¿Pueden aclarar la diferencia aparente: {statement}?",
        "missing_information": "¿Pueden proporcionar la información faltante: {statement}?",
        "methodological_limitation": "¿Pueden justificar o acotar la limitación metodológica: {statement}?",
        "not_reproducible": "¿Pueden compartir los datos, parámetros o código necesarios para reproducir: {statement}?",
        "insufficient_evidence": "¿Pueden aportar la evidencia que falta para: {statement}?",
    },
}

_SPANISH_MARKERS = {
    "el", "la", "los", "las", "de", "del", "que", "en", "y", "con", "por", "para",
    "una", "un", "se", "es", "son", "fue", "no", "al", "como", "más", "mas", "sin", "sobre",
}
_ENGLISH_MARKERS = {
    "the", "of", "in", "and", "with", "for", "that", "this", "is", "are", "was", "were",
    "not", "on", "by", "as", "from", "to", "has", "have", "had", "but", "or", "at",
}


def _text_language(text: str) -> str:
    """Coarse language of a statement ('en' or 'es') to keep one language per item."""
    words = set(re.findall(r"[a-záéíóúñ]+", (text or "").lower()))
    return "es" if len(words & _SPANISH_MARKERS) > len(words & _ENGLISH_MARKERS) else "en"


_QUESTION_WORTHY_SEVERITY = {
    "confirmed_error": {"high", "medium"},
    "confirmed_contradiction": {"high", "medium"},
    "apparent_discrepancy": {"high", "medium"},
    "missing_information": {"high", "medium"},
    "not_reproducible": {"high", "medium"},
}


def derive_questions_from_findings(dossier: ReviewDossier, limit: int = 10) -> ReviewDossier:
    """Add one grounded question per pending finding, then deduplicate semantically.

    Only findings that genuinely need an author response and are severe enough
    generate a question; the cap keeps the list actionable.
    """
    questions = list(dossier.questions_for_authors or [])
    derived = 0
    for finding in dossier.findings or []:
        if derived >= limit:
            break
        if finding.resolution_status == "merged":
            continue
        allowed_severities = _QUESTION_WORTHY_SEVERITY.get(finding.finding_type)
        if not allowed_severities or finding.severity not in allowed_severities:
            continue
        template = _QUESTION_TEMPLATES[_text_language(finding.statement)].get(finding.finding_type)
        statement = (finding.statement or "").strip()
        if not template or not statement:
            continue
        questions.append(template.format(statement=statement[:180]))
        derived += 1
    dossier.questions_for_authors, _ = deduplicate_author_questions(questions)
    return dossier


def build_recommendation_explanation(dossier: ReviewDossier, basis: list[str]) -> ReviewDossier:
    """Record exactly which registered artifacts drove the recommendation.

    Drivers reference existing IDs only. Findings already merged are not
    counted again, and audit limitations are listed as excluded because they
    affect confidence, not the paper's merits.
    """
    drivers: list[RecommendationDriver] = []
    seen_references: set[str] = set()

    def add_driver(kind: str, reference: str, severity: str, category: str, statement: str) -> None:
        key = f"{kind}:{reference}" if reference else f"{kind}:{_norm_key(statement)[:60]}"
        if key in seen_references:
            return
        seen_references.add(key)
        drivers.append(
            RecommendationDriver(
                driver_id=f"D-{len(drivers) + 1:02d}",
                kind=kind,  # type: ignore[arg-type]
                reference=reference,
                severity=severity,  # type: ignore[arg-type]
                category=category,  # type: ignore[arg-type]
                statement=statement[:240],
            )
        )

    for finding in dossier.findings or []:
        if finding.resolution_status == "merged":
            continue
        category = {
            "confirmed_error": "scientific",
            "confirmed_contradiction": "scientific",
            "apparent_discrepancy": "scientific",
            "methodological_limitation": "methodological",
            "missing_information": "documentation",
            "not_reproducible": "methodological",
            "insufficient_evidence": "documentation",
        }.get(finding.finding_type, "editorial")
        add_driver("finding", finding.finding_id, finding.severity, category, finding.statement)
    for claim in dossier.evidence_check or []:
        if claim.verdict == "Contradicted" or claim.scientific_status == "CONTRADICTED":
            add_driver(
                "claim",
                claim.claim_id or f"C{claim.claim_number}",
                "high",
                "scientific",
                claim.claim_text,
            )
    unconfirmed_internal: list[InternalContradiction] = []
    for contradiction in dossier.internal_contradictions or []:
        if contradiction.resolution_status == "reconciled":
            continue
        if contradiction.severity == "high" and contradiction.resolution_status == "flagged_for_authors":
            add_driver(
                "internal_contradiction",
                contradiction.contradiction_id,
                contradiction.severity,
                "statistical",
                contradiction.explanation,
            )
        else:
            unconfirmed_internal.append(contradiction)

    excluded: list[RecommendationDriver] = []
    for contradiction in unconfirmed_internal:
        excluded.append(
            RecommendationDriver(
                driver_id=f"X-{len(excluded) + 1:02d}",
                kind="internal_contradiction",
                reference=contradiction.contradiction_id,
                severity=contradiction.severity,
                category="statistical",
                statement=f"No confirmada: {contradiction.explanation}"[:240],
                counted_once=False,
            )
        )
    for limitation in dossier.audit_limitations or []:
        excluded.append(
            RecommendationDriver(
                driver_id=f"X-{len(excluded) + 1:02d}",
                kind="audit_limitation",
                severity="low",
                category="editorial",
                statement=limitation[:240],
                counted_once=False,
            )
        )

    severity_summary = {"high": 0, "medium": 0, "low": 0}
    for driver in drivers:
        severity_summary[driver.severity] += 1

    dossier.recommendation_explanation = RecommendationExplanation(
        recommendation=dossier.recommendation,
        confidence=dossier.confidence,
        drivers=drivers,
        excluded=excluded,
        severity_summary=severity_summary,
        rationale="; ".join(basis),
    )
    return dossier


_SYSTEM_QUESTION_MARKERS = (
    "auditor", "audit system", "paperaudit", "verificador", "pipeline", "this system", "el sistema",
)


def _unify_question_language(question: str) -> str:
    """Rewrite a mixed-language question so its frame matches the embedded text."""
    match = re.match(r"^(.*?:)\s*(.*)$", question)
    if not match:
        return question
    frame, body = match.group(1), match.group(2)
    if not body.strip():
        return question
    body_lang = _text_language(body)
    frame_lang = _text_language(frame)
    if body_lang == frame_lang:
        return question
    return f"Could you clarify: {body}" if body_lang == "en" else f"¿Pueden aclarar: {body}"


def sanitize_author_questions(dossier: ReviewDossier) -> ReviewDossier:
    """Keep questions about the paper, not about the auditing system.

    Code / supplementary-material / controlled-access requests are capped at one
    each so the same limitation is not asked repeatedly.
    """
    cleaned: list[str] = []
    counts: dict[str, int] = {}
    access_asked = 0
    code_available = any(
        ("code" in item.lower() or "script" in item.lower()) and "no analysis code" not in item.lower()
        for item in [
            *dossier.data_and_code_check.verified,
            *dossier.data_and_code_check.failed,
            *dossier.data_and_code_check.could_not_run,
        ]
    )
    supplement_referenced = any(
        re.search(r"(?i)supplement|appendix", item)
        for item in [
            *dossier.reporting_gaps.missing_information,
            *dossier.data_and_code_check.verified,
            *dossier.data_and_code_check.could_not_run,
        ]
    )
    controlled_access = any(
        "controlled access" in item.lower() or "dbgap" in item.lower() or "restricted access" in item.lower()
        for item in [*dossier.data_and_code_check.could_not_run, *dossier.reporting_gaps.missing_information]
    )
    finding_numbers: set[str] = set()
    for finding in dossier.findings or []:
        finding_numbers |= set(re.findall(r"\d+(?:\.\d+)?%?", finding.statement))
    for investigation in dossier.sample_size_investigations or []:
        finding_numbers |= set(re.findall(r"\d+(?:\.\d+)?%?", investigation.sample_size))
    # A deterministic check that failed is a registered finding even when its
    # metric name carries no digits; its published/recomputed values ground a
    # question about those exact figures.
    for check in dossier.data_and_code_check.quantitative_checks or []:
        if check.status in {"discrepancy", "not_reproducible"}:
            finding_numbers |= set(
                re.findall(r"\d+(?:\.\d+)?%?", f"{check.published_result} {check.recomputed_result}")
            )
    for raw in dossier.questions_for_authors or []:
        question = _WS_RE.sub(" ", str(raw)).strip()
        if not question:
            continue
        question = _unify_question_language(question)
        low = question.lower()
        if "columns sum to one" in low or "columnas suman 1" in low:
            continue  # no distribution context: the check does not apply
        if _unfounded_percentage_claim(question):
            continue  # percentages from incompatible contexts
        question_numbers = set(re.findall(r"\d+(?:\.\d+)?%?", question))
        if dossier.findings and len(question_numbers) >= 2 and not _numbers_covered(question_numbers, finding_numbers):
            continue  # asks about figures no registered finding supports
        if any(marker in low for marker in _SYSTEM_QUESTION_MARKERS):
            continue
        if any(k in low for k in ("controlled access", "dbgap", "acceso controlado", "restricted access")):
            if not controlled_access or access_asked >= 1:
                continue
            access_asked += 1
            cleaned.append(question)
            continue
        bucket = _question_topic_bucket(question)
        if bucket == "reproduction" and not code_available:
            continue  # recorded as an audit limitation instead
        if bucket == "supplement" and not supplement_referenced:
            continue
        cap = 1 if bucket in {"reproduction", "supplement"} else 99
        if counts.get(bucket, 0) >= cap:
            continue
        counts[bucket] = counts.get(bucket, 0) + 1
        cleaned.append(question)
    dossier.questions_for_authors = cleaned
    return dossier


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
    # Only confirmed high findings raise severity; an apparent discrepancy with
    # an undocumented denominator is a pending question, not a contradiction.
    high_confirmed = [f for f in high_findings if f.finding_type in ("confirmed_error", "confirmed_contradiction")]
    high_apparent = [f for f in high_findings if f.finding_type == "apparent_discrepancy"]
    high_internal = [
        ic for ic in (dossier.internal_contradictions or [])
        if ic.severity == "high" and ic.resolution_status == "flagged_for_authors"
    ]
    qcs = dossier.data_and_code_check.quantitative_checks or []
    qc_verified = [q for q in qcs if q.status == "verified"]
    open_pending = [
        f for f in (dossier.findings or [])
        if f.resolution_status != "merged" and f.severity in {"high", "medium"}
    ]

    def _ids(items: list) -> str:
        return ", ".join(f.finding_id for f in items[:3] if getattr(f, "finding_id", ""))

    # Explicit, reproducible policy (documented in README):
    #   Reject: >=2 contradicted claims OR >=2 confirmed high findings
    #   Major:  >=1 contradicted claim OR >=1 confirmed high finding OR high
    #           internal contradiction OR no verified claim OR (cannot ratio
    #           >= 0.5 and no verified claim)
    #   Accept: every claim verified, no open high/medium finding, no pending
    #           internal contradiction
    #   Minor:  everything else with pending issues
    basis: list[str] = []
    if len(contradicted) >= 2 or len(high_confirmed) >= 2:
        dossier.recommendation = "Reject"
        basis.append(
            f"{len(contradicted)} afirmación(es) contradicha(s) y {len(high_confirmed)} hallazgo(s) "
            f"confirmado(s) de severidad alta [{_ids(high_confirmed)}] invalidan las conclusiones."
        )
    elif contradicted or high_confirmed or high_internal:
        dossier.recommendation = "Major revision"
        if contradicted or high_confirmed:
            basis.append(
                f"Se detectaron {len(contradicted)} afirmación(es) contradicha(s) y "
                f"{len(high_confirmed)} hallazgo(s) confirmado(s) de severidad alta [{_ids(high_confirmed)}]."
            )
        if high_internal:
            basis.append(
                f"{len(high_internal)} contradicción(es) interna(s) de severidad alta registrada(s) "
                f"[{', '.join(ic.contradiction_id for ic in high_internal[:3])}]."
            )
    elif (
        not not_assessed
        and verified
        and not open_pending
        and not high_internal
        and not dossier.reporting_gaps.documented_problems
        and not dossier.reporting_gaps.missing_information
    ):
        dossier.recommendation = "Accept"
        basis.append(
            f"Todas las afirmaciones ({len(verified)}/{len(checks)}) y {len(qc_verified)} "
            "chequeos cuantitativos fueron verificados sin problemas abiertos."
        )
    else:
        dossier.recommendation = "Minor revision"
        presentation_findings = [
            f for f in high_findings
            if f.finding_type not in ("confirmed_error", "confirmed_contradiction", "apparent_discrepancy")
        ]
        if presentation_findings:
            basis.append(
                f"{len(presentation_findings)} observación(es) de presentación/documentación sin invalidar los resultados numéricos verificados."
            )
        if high_apparent:
            basis.append(
                f"{len(high_apparent)} discrepancia(s) aparente(s) de severidad alta pendiente(s) de "
                f"denominador o métrica documentada [{_ids(high_apparent)}]."
            )
        if not_assessed:
            basis.append(
                f"{len(not_assessed)}/{len(checks)} afirmación(es) permanecen no evaluables o con respaldo parcial."
            )
        if dossier.reporting_gaps.documented_problems:
            basis.append(
                f"{len(dossier.reporting_gaps.documented_problems)} problema(s) de documentación identificado(s)."
            )
        if not basis:
            basis.append("Resultados principales verificados con brechas menores de trazabilidad o datos suplementarios.")

    dossier.problem_classification = {
        "scientific_errors": [f.statement for f in (dossier.findings or []) if f.finding_type in ("confirmed_error", "confirmed_contradiction")],
        "methodological_errors": [f.statement for f in (dossier.findings or []) if f.finding_type == "methodological_limitation"],
        "interpretation_issues": [f.statement for f in (dossier.findings or []) if f.finding_type == "apparent_discrepancy"],
        "documentation_issues": list(dossier.reporting_gaps.documented_problems or []),
        "reproducibility_limitations": [
            lvl.method for lvl in (dossier.verification_levels or [])
            if lvl.level in ("independent_recalculation", "computational_reproduction") and not lvl.performed
        ],
        "missing_supplements": list(dossier.reporting_gaps.missing_information or []),
    }

    dossier.is_assisted_recommendation = True
    dossier.recommendation_basis = basis
    other_tiers = [t for t in ("Accept", "Minor revision", "Major revision", "Reject") if t.lower() != dossier.recommendation.lower()]
    rationale_text = (dossier.recommendation_rationale or "").strip()
    rationale_low = rationale_text.lower()
    if any(tier.lower() in rationale_low for tier in other_tiers):
        rationale_text = f"[Calibrado a {dossier.recommendation}: {'; '.join(basis)}]"
    elif "asistida" not in rationale_low and "assisted" not in rationale_low:
        rationale_text = f"{rationale_text} [Recomendación asistida ({dossier.recommendation}) basada en: {'; '.join(basis)}]".strip()
    dossier.recommendation_rationale = rationale_text
    build_recommendation_explanation(dossier, basis)

    # Topic-aware semantic deduplication of author questions
    sanitize_author_questions(dossier)
    verified_quotes_text = " ".join(
        citation.evidence_quote.lower()
        for check in verified
        for citation in (check.citations or [])
    )
    dossier.questions_for_authors, _ = deduplicate_author_questions(
        dossier.questions_for_authors or [], verified_quotes_text
    )
    return dossier


def calibrate_confidence(dossier: ReviewDossier, assets: dict[str, object] | None = None) -> ReviewDossier:
    """Calibrate separated confidence axes; verified citations alone never force High overall confidence."""
    if dossier.audit_status == "contingency":
        dossier.confidence = "Low"
        dossier.confidence_breakdown = ConfidenceBreakdown(
            documental_extraction="Low",
            evidence_verification="Low",
            methodological_evaluation="Low",
            editorial_recommendation="Low",
            overall="Low",
            rationale="Auditoría en estado de contingencia; confianza global baja.",
        )
        return dossier

    checks = dossier.evidence_check or []
    verified_claims = sum(1 for c in checks if c.verdict == "Verified")
    cannot_claims = sum(1 for c in checks if c.verdict == "Cannot be assessed")
    total_claims = len(checks)
    missing_info = len(dossier.reporting_gaps.missing_information or [])
    unresolved_ic = [ic for ic in (dossier.internal_contradictions or []) if ic.resolution_status != "reconciled"]
    uncertain_comp = [m for m in (dossier.metric_comparisons or []) if m.comparability == "uncertain"]
    repro_levels = {lvl.level: lvl.performed for lvl in (dossier.verification_levels or [])}
    no_recalc = not repro_levels.get("independent_recalculation", False)
    no_repro = not repro_levels.get("computational_reproduction", False)

    # 1. Documental extraction confidence
    cov = dossier.context_coverage
    if cov and cov.total_available_chunks > 0 and cov.uncovered_claims == 0:
        doc_conf = "High"
    elif cov and cov.total_available_chunks > 0:
        doc_conf = "Medium"
    else:
        doc_conf = "Medium" if checks else "Low"

    # 2. Evidence verification confidence
    if total_claims == 0:
        ev_conf = "Low"
    elif cannot_claims == 0 and verified_claims == total_claims:
        ev_conf = "High"
    elif verified_claims > 0:
        ev_conf = "Medium"
    else:
        ev_conf = "Low"

    # 3. Methodological evaluation confidence
    if unresolved_ic or uncertain_comp or (no_recalc and no_repro and missing_info > 0):
        meth_conf = "Low" if (len(unresolved_ic) >= 2 or (uncertain_comp and missing_info > 0)) else "Medium"
    elif no_repro:
        meth_conf = "Medium"
    else:
        meth_conf = "High"

    # 4. Editorial recommendation confidence
    if not unresolved_ic and cannot_claims == 0 and not uncertain_comp:
        rec_conf = "High" if ev_conf == "High" else "Medium"
    elif len(unresolved_ic) >= 2 or (total_claims > 0 and cannot_claims >= total_claims):
        rec_conf = "Low"
    else:
        rec_conf = "Medium"

    # Overall confidence: capped by limitations, missing data, unresolved contradictions, and non-assessable claims
    rank = {"Low": 0, "Medium": 1, "High": 2}
    inv_rank = {0: "Low", 1: "Medium", 2: "High"}
    overall_score = min(rank[doc_conf], rank[ev_conf], rank[meth_conf], rank[rec_conf])
    if (cannot_claims > 0 or unresolved_ic or missing_info > 0 or no_repro) and overall_score > 1:
        overall_score = 1
    if (len(unresolved_ic) >= 2 and cannot_claims > 0) and overall_score > 0:
        overall_score = 0
    overall = inv_rank[overall_score]

    reasons: list[str] = []
    if cannot_claims:
        reasons.append(f"{cannot_claims} afirmación(es) no evaluables")
    if unresolved_ic:
        reasons.append(f"{len(unresolved_ic)} contradicción(es) pendiente(s)")
    if missing_info:
        reasons.append(f"{missing_info} elemento(s) de información faltante")
    if no_repro:
        reasons.append("sin reproducción computacional ejecutada")
    if not reasons:
        reasons.append("sin limitaciones críticas pendientes")

    dossier.confidence = overall  # type: ignore[assignment]
    if dossier.recommendation_explanation is not None:
        # Single source of truth: the explanation and the dossier show the same confidence.
        dossier.recommendation_explanation.confidence = dossier.confidence
    dossier.confidence_breakdown = ConfidenceBreakdown(
        documental_extraction=doc_conf,  # type: ignore[arg-type]
        evidence_verification=ev_conf,  # type: ignore[arg-type]
        methodological_evaluation=meth_conf,  # type: ignore[arg-type]
        editorial_recommendation=rec_conf,  # type: ignore[arg-type]
        overall=overall,  # type: ignore[arg-type]
        rationale="Calibración separada por ejes; factores: " + ", ".join(reasons) + ".",
    )
    return dossier


def run_pre_publication_validator(
    dossier: ReviewDossier,
    chunks: list[Any],
    assets: dict[str, object],
) -> ReviewDossier:
    """Mandatory pre-publication gate checking all 10 dossier consistency invariants."""
    check_items: list[PrePublicationCheckItem] = []
    blocking_errors: list[str] = []
    pending_issues: list[str] = []

    # 1. Summary does not contradict claims
    summary_ics = [ic for ic in (dossier.internal_contradictions or []) if "summary" in ic.sections_involved]
    if summary_ics:
        pending_issues.extend(ic.explanation for ic in summary_ics)
    check_items.append(PrePublicationCheckItem(
        check_id="PP-01",
        name="Resumen coherente con afirmaciones",
        passed=len(summary_ics) == 0,
        blocking=any(ic.severity == "high" and ic.resolution_status == "unresolved" for ic in summary_ics),
        details="Sin contradicciones resumen-afirmaciones." if not summary_ics else f"{len(summary_ics)} contradicción(es) detectada(s).",
    ))

    # 2. Valid verdicts on all claims
    valid_verdicts = {"Verified", "Contradicted", "Cannot be assessed"}
    bad_verdicts = [c for c in (dossier.evidence_check or []) if c.verdict not in valid_verdicts]
    check_items.append(PrePublicationCheckItem(
        check_id="PP-02",
        name="Veredictos válidos en afirmaciones",
        passed=len(bad_verdicts) == 0,
        blocking=len(bad_verdicts) > 0,
        details="Todos los veredictos son válidos." if not bad_verdicts else f"{len(bad_verdicts)} veredicto(s) inválido(s).",
    ))

    # 3. Evidences correspond to claims
    ungrounded_verified = [
        c for c in (dossier.evidence_check or [])
        if c.verdict == "Verified" and not any(cit.verified and cit.text_exists for cit in (c.citations or []))
    ]
    if ungrounded_verified:
        for c in ungrounded_verified:
            c.verdict = "Cannot be assessed"
            c.scientific_status = "INSUFFICIENT_EVIDENCE"
        check_items.append(PrePublicationCheckItem(
            check_id="PP-03",
            name="Correspondencia evidencia-afirmación",
            passed=True,
            auto_repaired=True,
            details=f"Degradadas {len(ungrounded_verified)} afirmación(es) Verified sin cita verificada.",
        ))
    else:
        check_items.append(PrePublicationCheckItem(
            check_id="PP-03",
            name="Correspondencia evidencia-afirmación",
            passed=True,
            details="Todas las afirmaciones Verified poseen citas verificadas.",
        ))

    # 4 & 5. Metrics equivalence and discrepancy classification
    bad_metrics = [m for m in (dossier.metric_comparisons or []) if m.comparability != "equivalent" and m.status == "discrepancy"]
    check_items.append(PrePublicationCheckItem(
        check_id="PP-04",
        name="Equivalencia métrica y clasificación de discrepancias",
        passed=len(bad_metrics) == 0,
        blocking=len(bad_metrics) > 0,
        details="Ninguna métrica no equivalente fue marcada como discrepancia." if not bad_metrics else f"{len(bad_metrics)} métrica(s) mal clasificada(s).",
    ))

    # 6. Recommendation matches justification
    rec_low = dossier.recommendation.lower()
    rat_low = (dossier.recommendation_rationale or "").lower()
    other_tiers = [t.lower() for t in ("Accept", "Minor revision", "Major revision", "Reject") if t.lower() != rec_low]
    rec_mismatch = any(t in rat_low for t in other_tiers)
    if rec_mismatch:
        refine_editorial_recommendation_and_questions(dossier)
        rat_low = (dossier.recommendation_rationale or "").lower()
        rec_mismatch = any(t in rat_low for t in other_tiers)
    check_items.append(PrePublicationCheckItem(
        check_id="PP-05",
        name="Coherencia recomendación-justificación",
        passed=not rec_mismatch,
        blocking=rec_mismatch,
        auto_repaired=not rec_mismatch,
        details="La justificación coincide con la recomendación final." if not rec_mismatch else "La justificación menciona otra categoría editorial.",
    ))

    # 7. Confidence justified
    cb = dossier.confidence_breakdown
    conf_ok = cb is not None and cb.overall == dossier.confidence
    if not conf_ok:
        calibrate_confidence(dossier, assets)
        cb = dossier.confidence_breakdown
        conf_ok = cb is not None and cb.overall == dossier.confidence
    check_items.append(PrePublicationCheckItem(
        check_id="PP-06",
        name="Calibración de confianza",
        passed=conf_ok,
        blocking=not conf_ok,
        details=cb.rationale if cb else "Sin desglose de confianza.",
    ))

    # 8. No duplicate questions (exact or semantically redundant)
    questions = [q for q in (dossier.questions_for_authors or []) if q.strip()]
    _, merged_questions = deduplicate_author_questions(questions)
    dup_qs = bool(merged_questions)
    check_items.append(PrePublicationCheckItem(
        check_id="PP-07",
        name="Ausencia de preguntas duplicadas",
        passed=not dup_qs,
        blocking=False,
        details="Sin preguntas duplicadas." if not dup_qs else f"Persisten {len(merged_questions)} pregunta(s) semánticamente duplicada(s).",
    ))

    # 9. Limitations not presented as scientific errors
    misclassified_limits = [
        f for f in (dossier.findings or [])
        if f.finding_type in ("confirmed_error", "confirmed_contradiction")
        and any(k in f.statement.lower() for k in ("missing code", "sin código", "no code", "no individual data"))
    ]
    check_items.append(PrePublicationCheckItem(
        check_id="PP-08",
        name="Limitaciones separadas de errores científicos",
        passed=len(misclassified_limits) == 0,
        blocking=len(misclassified_limits) > 0,
        details="Limitaciones metodológicas/documentales separadas de errores confirmados." if not misclassified_limits else "Limitación clasificada como error confirmado.",
    ))

    # 10. No invented explanations for uncertain comparisons
    invented = [
        m for m in (dossier.metric_comparisons or [])
        if m.comparability == "uncertain" and m.difference_category not in ("insufficient_information",)
    ]
    check_items.append(PrePublicationCheckItem(
        check_id="PP-09",
        name="Sin explicaciones inventadas",
        passed=len(invented) == 0,
        blocking=len(invented) > 0,
        details="Comparaciones inciertas conservan estado insufficient_information." if not invented else "Comparación incierta con categoría no respaldada.",
    ))

    # 11. Claim counters partition the claim set (no double counting)
    from stability import summarize_claim_outcomes

    outcome = summarize_claim_outcomes(dossier.evidence_check or [])
    outcome_verdicts = outcome["verdicts"]
    outcome_statuses = outcome["scientific_status"]
    assert isinstance(outcome_verdicts, dict) and isinstance(outcome_statuses, dict)
    ind = dossier.indicators
    counters_ok = (
        sum(outcome_verdicts.values()) == outcome["total"]
        and sum(outcome_statuses.values()) == outcome["total"]
        and (
            ind is None
            or (
                ind.total_claims == outcome["total"]
                and ind.supported_claims == outcome_statuses["supported"]
                and ind.partially_supported_claims == outcome_statuses["partially_supported"]
                and ind.contradicted_claims == outcome_statuses["contradicted"]
                and ind.insufficient_evidence_claims == outcome_statuses["insufficient_evidence"]
                and ind.not_assessable_claims == outcome_statuses["not_assessable"]
            )
        )
    )
    check_items.append(PrePublicationCheckItem(
        check_id="PP-10",
        name="Contadores de afirmaciones consistentes",
        passed=counters_ok,
        blocking=not counters_ok,
        details=(
            "Veredictos y estados suman el total y coinciden con los indicadores del dossier."
            if counters_ok
            else "Los contadores no particionan las afirmaciones o no coinciden con los indicadores del dossier."
        ),
    ))

    # 12. Recommendation drivers must reference existing registered artifacts
    explanation = dossier.recommendation_explanation
    findings_by_id = {f.finding_id: f for f in (dossier.findings or []) if f.finding_id}
    claim_ids = {c.claim_id or f"C{c.claim_number}" for c in (dossier.evidence_check or [])}
    contradiction_ids = {ic.contradiction_id for ic in (dossier.internal_contradictions or [])}
    missing_refs: list[str] = []
    severity_mismatch: list[str] = []
    if explanation:
        for driver in explanation.drivers:
            if driver.kind == "finding" and driver.reference:
                if driver.reference not in findings_by_id:
                    missing_refs.append(driver.reference)
                elif findings_by_id[driver.reference].severity != driver.severity:
                    severity_mismatch.append(driver.reference)
            elif driver.kind == "claim" and driver.reference and driver.reference not in claim_ids:
                missing_refs.append(driver.reference)
            elif driver.kind == "internal_contradiction" and driver.reference and driver.reference not in contradiction_ids:
                missing_refs.append(driver.reference)
        if explanation.recommendation != dossier.recommendation:
            missing_refs.append(f"recommendation:{explanation.recommendation}")
    check_items.append(PrePublicationCheckItem(
        check_id="PP-11",
        name="Referencias de la recomendación existen",
        passed=not missing_refs,
        blocking=bool(missing_refs),
        details="Todos los motivos de la recomendación apuntan a artefactos registrados." if not missing_refs else f"Referencias inexistentes: {sorted(set(missing_refs))[:5]}.",
    ))
    check_items.append(PrePublicationCheckItem(
        check_id="PP-12",
        name="Severidad de la recomendación coincide con la registrada",
        passed=not severity_mismatch,
        blocking=bool(severity_mismatch),
        details="Las severidades usadas coinciden con los hallazgos." if not severity_mismatch else f"Severidades distintas a las registradas: {sorted(set(severity_mismatch))[:5]}.",
    ))

    for item in check_items:
        if item.blocking and not item.passed:
            blocking_errors.append(f"[{item.check_id}] {item.name}: {item.details}")
        elif not item.passed:
            pending_issues.append(f"[{item.check_id}] {item.name}: {item.details}")

    for ic in dossier.internal_contradictions or []:
        if ic.resolution_status != "reconciled" and ic.explanation not in pending_issues:
            pending_issues.append(ic.explanation)

    dossier.pre_publication_report = PrePublicationReport(
        passed=len(blocking_errors) == 0,
        blocking_errors=blocking_errors,
        pending_issues=pending_issues,
        checks=check_items,
    )
    return dossier


_CITABLE_FINDING_TYPES = {
    "confirmed_error",
    "confirmed_contradiction",
    "apparent_discrepancy",
    "not_reproducible",
}


def _finding_source_candidates(finding: Finding, chunks: Iterable[Any]) -> list[tuple[int, Any]]:
    """Rank indexed chunks that can serve as a literal source for a finding."""
    locations = [*finding.locations, finding.evidence_source]
    statement = finding.statement
    statement_numbers = set(re.findall(r"\d+(?:[.,]\d+)?%?", statement))
    candidates: list[tuple[int, Any]] = []
    for chunk in chunks:
        text = getattr(chunk, "text", "") or ""
        if not text.strip() or not getattr(chunk, "chunk_id", ""):
            continue
        source = getattr(chunk, "source_file", "") or ""
        score = 0
        if source:
            if source in statement:
                score += 8
            for location in locations:
                if location and (source in location or location in source):
                    score += 6
                    break
        page = getattr(chunk, "page", None)
        if page is not None:
            for location in locations:
                match = re.search(r"(?:PDF\s*)?p(?:age)?\.?\s*(\d+)", location or "", re.I)
                if match and int(match.group(1)) == page:
                    score += 4
                    break
        if statement_numbers:
            chunk_numbers = set(re.findall(r"\d+(?:[.,]\d+)?%?", text))
            score += min(3, len(statement_numbers & chunk_numbers))
        if score:
            candidates.append((score, chunk))
    return candidates


def _attach_finding_source_citations(dossier: ReviewDossier, chunks: Iterable[Any]) -> None:
    """Attach a literal source chunk to numeric findings that have no citation.

    The quote is the exact indexed chunk text, never a paraphrase. The final
    precision-grounding pass still verifies it and drops it if it is not literal.
    """
    for finding in dossier.findings:
        if finding.citations or finding.finding_type not in _CITABLE_FINDING_TYPES:
            continue
        candidates = _finding_source_candidates(finding, chunks)
        if not candidates:
            continue
        _, chunk = max(candidates, key=lambda item: (item[0], -len(getattr(item[1], "text", "") or "")))
        source = getattr(chunk, "source_file", "") or ""
        location = finding.locations[0] if finding.locations else source
        if getattr(chunk, "page", None) is not None and not location:
            location = f"PDF p. {chunk.page}, {getattr(chunk, 'section', 'Unknown')}"
        finding.citations = [
            Citation(
                chunk_id=getattr(chunk, "chunk_id", ""),
                source_file=source,
                location=location or source or "unknown",
                evidence_quote=(getattr(chunk, "text", "") or "").strip(),
                pdf_page=getattr(chunk, "page", None),
                printed_page=getattr(chunk, "printed_page", None),
                line_start=getattr(chunk, "line_start", None),
                line_end=getattr(chunk, "line_end", None),
                why_relevant="Fragmento literal que contiene los valores o la ubicación discutidos.",
                verified=False,
            )
        ]


def finalize_dossier(
    dossier: ReviewDossier,
    chunks: Iterable[Any],
    assets: dict[str, object],
    initial_chunk_ids: set[str] | None = None,
) -> ReviewDossier:
    """Run all precision post-processing in the correct order before export."""
    from stability import compute_dossier_indicators, deduplicate_semantic_claims

    chunk_list = list(chunks)
    chunks_by_id = {
        chunk.chunk_id: chunk
        for chunk in chunk_list
        if getattr(chunk, "chunk_id", None)
    }
    enrich_assets(assets, chunk_list)
    dossier.data_and_code_check.execution_records = _execution_records(dossier, assets, include_dossier=False)
    _merge_execution_checks(dossier)
    merge_dispatched_checks(dossier, assets)
    merge_author_questions_from_assets(dossier, assets)
    _drop_inapplicable_checks(dossier)
    merge_metric_comparisons_from_assets(dossier, assets)
    apply_metric_comparability(dossier)
    _sample_fallback(dossier, assets)
    validate_sample_size_investigations(dossier)
    classify_sample_discrepancies(dossier)
    _merge_economic_items(dossier, assets)
    validate_economic_analysis(dossier)
    normalize_reporting_gaps(dossier)
    audit_supplement_references(dossier, chunk_list)
    _recovery_fallback(dossier, chunk_list)
    deduplicate_semantic_claims(dossier)
    add_main_table_claims(dossier, chunk_list)
    add_sample_composition_claims(dossier, chunk_list)
    validate_dossier_consistency(dossier, chunk_list)
    recover_from_omitted_chunks(dossier, chunk_list, initial_chunk_ids=initial_chunk_ids)
    recover_subclaim_evidence(dossier, chunk_list)
    consolidate_recovery_registry(dossier)
    validate_dossier_consistency(dossier, chunk_list)
    _reapply_evidence_floor(dossier, chunks_by_id)
    extract_corrections(dossier, chunk_list)
    add_deterministic_findings(dossier, chunk_list)
    classify_findings(dossier)
    split_measurement_and_significance(dossier, chunk_list)
    derive_questions_from_findings(dossier)
    # Trust only literal citations before deciding which findings still need a
    # deterministic source anchor.
    verify_precision_citations(dossier, chunks_by_id)
    _attach_finding_source_citations(dossier, chunk_list)
    sanitize_published_results(dossier)
    build_verification_register(dossier, assets)
    build_three_level_verification(dossier, assets)
    refine_editorial_recommendation_and_questions(dossier)
    calibrate_confidence(dossier, assets)
    compute_dossier_indicators(dossier)
    run_pre_publication_validator(dossier, chunk_list, assets)

    # Verify citations added by the deterministic attachment and recovery
    # passes. A quote that is not literally present is dropped here.
    verify_precision_citations(dossier, chunks_by_id)
    # Finalization can add or recover claims after the first grounding pass.
    # Re-ground every claim citation now, then refresh the pre-publication gate
    # and its derived counts so exported files describe only evidence that passed.
    dossier, _final_grounding_stats = verify_dossier_grounding(dossier, chunks_by_id)
    finalize_all_rationales(dossier)
    compute_dossier_indicators(dossier)
    run_pre_publication_validator(dossier, chunk_list, assets)
    compute_dossier_indicators(dossier)
    return dossier
