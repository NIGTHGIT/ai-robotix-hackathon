"""Generic dispatch from inspected tables/text to the recomputation engine.

This module implements no technique of its own. It maps a table shape
(``recompute.classify_table_shape``) or a conservative text pattern to an
existing pure ``recompute`` function, converts the result into a
``QuantitativeCheck`` (with its ``ExecutionRecord``) and, only when the
published estimator cannot be compared, into one author question.

Rules kept here once, for every caller:

- no rule -> ``not_applicable``: no check, no finding, no question;
- a figure taken from the paper text passes ``decision.contexts_comparable``
  (MAG-01) before it is compared with a recomputed value;
- an undeclared or different estimator is ``not_comparable``, never a
  confirmed discrepancy;
- a table with censored values is not compared with a naive summary.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import NormalDist
from typing import Any, Callable, Iterable

from decision import contexts_comparable
from models import ExecutionRecord
from recompute import (
    classification_metrics,
    classify_table_shape,
    compare_object_to_text,
    contingency,
    count_unique,
    difference_from_reported_se,
    exactly_vs_at_least,
    implied_count,
    label_order_consistency,
    median_stratum_vs_global,
    reconcile_denominators,
    summary_stats,
)
from version import ENGINE_VERSION

NOT_APPLICABLE = "not_applicable"


@dataclass
class DispatchOutcome:
    """One dispatched technique result, already shaped for the dossier."""

    rule_id: str
    status: str = NOT_APPLICABLE
    technique: str = ""
    check: dict[str, Any] | None = None
    execution: dict[str, Any] | None = None
    metric_comparison: dict[str, Any] | None = None
    question: str = ""

    @property
    def applicable(self) -> bool:
        return self.status != NOT_APPLICABLE


def collect(report: dict[str, Any], outcomes: Iterable[DispatchOutcome]) -> None:
    """Append dispatched artifacts to an ``inspect_paper_assets`` report."""
    for outcome in outcomes:
        if not outcome.applicable:
            continue
        if outcome.execution is not None:
            report.setdefault("executions", []).append(outcome.execution)
        if outcome.check is not None:
            report.setdefault("quantitative_checks", []).append(outcome.check)
        if outcome.metric_comparison is not None:
            report.setdefault("metric_comparisons", []).append(outcome.metric_comparison)
        if outcome.question:
            report.setdefault("author_questions", []).append(outcome.question)


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def _to_float(value: Any) -> float | None:
    try:
        return float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def _decimals(value: float) -> int:
    text = str(value)
    return len(text.split(".")[1]) if "." in text else 0


def _rounding_tolerance(published: float) -> float:
    """Half a unit of the published precision, with a small safety margin."""
    return max(0.01, 0.75 * 10 ** -_decimals(published))


def _execution(
    source: str,
    operation: str,
    parameters: dict[str, Any],
    output: dict[str, Any],
    limitations: str,
    input_hash: str = "",
) -> dict[str, Any]:
    canonical = json.dumps(
        {"file": source, "input": input_hash, "op": operation, "params": parameters, "out": output},
        sort_keys=True,
        default=str,
    )
    execution_id = "EX-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:10]
    return ExecutionRecord(
        execution_id=execution_id,
        source_file=source,
        input_hash=input_hash,
        operation=operation,
        parameters=parameters,
        output=output,
        execution_timestamp=datetime.now(timezone.utc).isoformat(),
        software_version=ENGINE_VERSION,
        execution_status="success",
        limitations=limitations,
    ).model_dump()


def _check(
    *,
    claim_or_metric: str,
    data_used: str,
    procedure: str,
    recomputed_result: str,
    published_result: str,
    difference: str,
    conclusion: str,
    status: str,
    execution_id: str,
    comparability: str = "equivalent",
    comparability_reason: str = "",
    category: str = "quantitative",
    metric_definition: str = "",
    unit: str = "",
    denominator: str = "",
    population: str = "",
    calculation_method: str = "",
    aggregation_level: str = "table",
) -> dict[str, Any]:
    return {
        "claim_or_metric": claim_or_metric,
        "data_used": data_used,
        "procedure": procedure,
        "recomputed_result": recomputed_result,
        "published_result": published_result,
        "difference": difference,
        "conclusion": conclusion,
        "status": status,
        "category": category,
        "execution_id": execution_id,
        "metric_definition": metric_definition,
        "unit": unit,
        "denominator": denominator,
        "population": population,
        "calculation_method": calculation_method,
        "aggregation_level": aggregation_level,
        "comparability": comparability,
        "comparability_reason": comparability_reason,
    }


# ---------------------------------------------------------------------------
# Text rules (work on a PDF-only paper)
# ---------------------------------------------------------------------------

_FREQ_N_RE = re.compile(
    r"(?P<freq>\d+(?:[.,]\d+)?)\s*(?P<pct>%?)\s*\(\s*[nN]\s*=\s*(?P<n>\d+)\s*\)"
)
_Z_PUBLISHED_RE = re.compile(
    r"\bZ\s*(?:publicado|reported|observed|value|statistic|estad[ií]stico)?\s*[=:]?\s*(?P<value>-?\d+(?:[.,]\d+)?)",
    re.IGNORECASE,
)
_CHI_PUBLISHED_RE = re.compile(
    r"(?:\bchi\s*(?:-|\s)?\s*(?:square|squared|cuadrado)\b|χ²|χ2|\bchi2\b)"
    r"\s*(?:publicado|reported|observed|value|statistic|estad[ií]stico)?\s*[=:]?\s*(?P<value>\d+(?:[.,]\d+)?)",
    re.IGNORECASE,
)
_FISHER_PUBLISHED_RE = re.compile(
    r"\bFisher\b[^.\n]{0,60}?\bp\s*[=:]?\s*(?P<value>\d*[.,]?\d+)",
    re.IGNORECASE,
)
_SENTENCE_RE = re.compile(r"[^.!?\n]+(?:[.!?]+|$)")
_DECIMAL_DOT = "\u0001"


def _sentences(text: str) -> list[str]:
    """Split into sentences without breaking decimal numbers like 0.50."""
    protected = re.sub(r"(?<=\d)\.(?=\d)", _DECIMAL_DOT, text or "")
    return [match.group(0).replace(_DECIMAL_DOT, ".") for match in _SENTENCE_RE.finditer(protected)]
_COMPARISON_WORDS = re.compile(r"\b(vs\.?|versus|compared|comparad|frente a|between|entre)\b", re.IGNORECASE)
_P_PUBLISHED_RE = re.compile(r"\bp\s*[=:]\s*(?P<value>0?[.,]\d+|\d+[.,]\d+)", re.IGNORECASE)
# Two estimates each with a reported standard error: ``0.50 +/- 0.06``.
# ``t`` is a common OCR rendering of the plus-minus sign; it only counts as a
# separator here when it stands alone between two numbers.
_SE_STAT_RE = re.compile(
    r"(?P<estimate>\d+(?:[.,]\d+)?)\s*(?P<estimate_pct>%?)\s*"
    r"(?:±|\+/-|\+-|\bt\b)\s*"
    r"(?P<se>\d+(?:[.,]\d+)?)\s*(?P<se_pct>%?)"
)
_WHITESPACE_RE = re.compile(r"\s+")
_PLAIN_SENTENCE_RE = re.compile(r"[^.!?]+(?:[.!?]+|$)")


def _normalized_sentences(text: str) -> list[str]:
    """Sentences over whitespace-normalized text.

    PDF extraction hard-wraps lines, so one statistical statement can contain
    newlines. Joining whitespace before splitting keeps the estimates, their
    standard errors and the test statistic in the same sentence.
    """
    flat = _WHITESPACE_RE.sub(" ", text or "")
    protected = re.sub(r"(?<=\d)\.(?=\d)", _DECIMAL_DOT, flat)
    return [
        match.group(0).replace(_DECIMAL_DOT, ".").strip()
        for match in _PLAIN_SENTENCE_RE.finditer(protected)
    ]


def _se_pair(match: re.Match[str]) -> tuple[float, float]:
    estimate = float(match.group("estimate").replace(",", "."))
    error = float(match.group("se").replace(",", "."))
    if match.group("estimate_pct"):
        estimate /= 100.0
    if match.group("se_pct") or match.group("estimate_pct"):
        # A percentage estimate reports its error in percentage points.
        error /= 100.0
    return estimate, error


def _metric_spec(
    name: str,
    value: str,
    *,
    definition: str,
    unit: str,
    denominator: str,
    population: str,
    calculation_method: str,
    source_location: str,
    aggregation_level: str = "group comparison",
) -> dict[str, str]:
    return {
        "metric_name": name,
        "value": value,
        "definition": definition,
        "unit": unit,
        "denominator": denominator,
        "population": population,
        "inclusion_criteria": "same declared comparison",
        "calculation_method": calculation_method,
        "aggregation_level": aggregation_level,
        "source_location": source_location,
    }


def _unpooled_z(a: int, n_a: int, b: int, n_b: int) -> float | None:
    """Unpooled two-proportion Z, as an explicitly labeled alternative."""
    if not (n_a and n_b):
        return None
    p1, p2 = a / n_a, b / n_b
    se = math.sqrt(p1 * (1 - p1) / n_a + p2 * (1 - p2) / n_b)
    return (p1 - p2) / se if se else None


def _pair(match: re.Match[str]) -> tuple[float, int]:
    frequency = float(match.group("freq").replace(",", "."))
    if match.group("pct"):
        frequency /= 100.0
    return frequency, int(match.group("n"))


def _published_statistic(sentence: str) -> tuple[str, float] | None:
    """(estimator, published value) declared in the same statement, if any."""
    fisher = _FISHER_PUBLISHED_RE.search(sentence)
    if fisher:
        value = _to_float(fisher.group("value"))
        if value is not None:
            return "fisher", value
    chi = _CHI_PUBLISHED_RE.search(sentence)
    if chi:
        value = _to_float(chi.group("value"))
        if value is not None:
            return "chi2", value
    z = _Z_PUBLISHED_RE.search(sentence)
    if z:
        value = _to_float(z.group("value"))
        if value is not None:
            return "z", value
    return None


def _z_from_p(p_value: float | None) -> float | None:
    if p_value is None:
        return None
    p_value = min(max(p_value, 0.0), 1.0)
    if p_value <= 0.0:
        return None
    return abs(NormalDist().inv_cdf(1.0 - p_value / 2.0))


def _frequency_statistic_rule(text: str, source: str) -> list[DispatchOutcome]:
    """REC-06 + REC-02: declared frequencies/n against the published statistic."""
    outcomes: list[DispatchOutcome] = []
    for sentence in _sentences(text):
        pairs = list(_FREQ_N_RE.finditer(sentence))
        if len(pairs) != 2:
            continue
        statistic = _published_statistic(sentence)
        if statistic is None and not _COMPARISON_WORDS.search(sentence):
            continue
        (freq_a, n_a), (freq_b, n_b) = _pair(pairs[0]), _pair(pairs[1])
        if not (0.0 <= freq_a <= 1.0 and 0.0 <= freq_b <= 1.0) or n_a <= 0 or n_b <= 0:
            continue
        implied_a = implied_count(freq_a, n_a)
        implied_b = implied_count(freq_b, n_b)
        if implied_a["status"] != "consistent" or implied_b["status"] != "consistent":
            continue
        a, b = int(implied_a["nearest"]), int(implied_b["nearest"])
        table = [[a, n_a - a], [b, n_b - b]]
        if any(cell < 0 for row in table for cell in row):
            continue
        result = contingency(table)
        z_pooled = _z_from_p(result.get("p_z_pooled"))
        chi2 = result.get("chi2")
        published = statistic[0] if statistic else ""
        published_value = statistic[1] if statistic else None
        published_p_match = _P_PUBLISHED_RE.search(sentence)
        published_p = _to_float(published_p_match.group("value")) if published_p_match else None

        # MAG-01: only compare figures whose local contexts describe the same
        # magnitude. The statement that contains both is the shared context.
        comparable_context = contexts_comparable(sentence, sentence)
        estimator_matches: bool | None = None
        if published == "z" and published_value is not None and z_pooled is not None:
            estimator_matches = abs(abs(published_value) - z_pooled) <= _rounding_tolerance(published_value)
        elif published == "chi2" and published_value is not None and chi2 is not None:
            estimator_matches = abs(published_value - float(chi2)) <= _rounding_tolerance(published_value)
        elif published == "fisher" and published_value is not None and result.get("p_fisher") is not None:
            estimator_matches = abs(published_value - float(result["p_fisher"])) <= _rounding_tolerance(published_value)

        recomputed = f"counts={a}/{n_a} vs {b}/{n_b}"
        if z_pooled is not None:
            recomputed += f"; Z_pooled={z_pooled:.2f}"
        z_unpooled = _unpooled_z(a, n_a, b, n_b)
        if z_unpooled is not None:
            recomputed += f"; Z_unpooled={z_unpooled:.2f}"
        if chi2 is not None:
            recomputed += f"; chi2={float(chi2):g}"
        fisher_text = f"{float(result['p_fisher']):.4g}" if result.get("p_fisher") is not None else ""
        if fisher_text:
            recomputed += f"; Fisher_p={fisher_text}"

        output = {
            "counts": [a, b],
            "denominators": [n_a, n_b],
            "z_pooled": f"{z_pooled:.2f}" if z_pooled is not None else None,
            "z_unpooled": f"{z_unpooled:.2f}" if z_unpooled is not None else None,
            "chi2": f"{float(chi2):g}" if chi2 is not None else None,
            "p_fisher": fisher_text or None,
        }
        execution = _execution(
            source,
            "frequencies_statistic",
            {
                "frequencies": [freq_a, freq_b],
                "denominators": [n_a, n_b],
                "published_estimator": published,
                "published_value": published_value,
            },
            output,
            "REC-06 infiere conteos de frecuencia x n (con rango de redondeo); REC-02 recalcula Z agrupada, chi-cuadrado y Fisher. Un estimador no declarado o distinto no se compara numéricamente.",
        )

        if not comparable_context:
            outcomes.append(
                DispatchOutcome(
                    rule_id="MAG-01",
                    status="not_comparable",
                    technique="MAG-01",
                    execution=execution,
                    check=_check(
                        claim_or_metric="Two-proportion test statistic from declared frequencies",
                        data_used=source,
                        procedure="REC-06 implied counts; REC-02 contingency; MAG-01 context gate.",
                        recomputed_result=recomputed,
                        published_result=f"{published or 'estimator'}={published_value}" if published_value is not None else "not declared",
                        difference="Magnitudes no comparables: contextos diferentes.",
                        conclusion="Las cifras publicadas y las frecuencias declaradas no comparten contexto suficiente; no se comparan.",
                        status="discrepancy",
                        execution_id=execution["execution_id"],
                        comparability="uncertain",
                        comparability_reason="MAG-01: contextos no comparables (misma magnitud no demostrada).",
                        metric_definition="Two-proportion test statistic",
                        unit="statistic",
                        denominator=f"{n_a} and {n_b}",
                        calculation_method="frequency x n; pooled two-proportion Z; chi-square; Fisher",
                    ),
                )
            )
            continue

        if statistic is None:
            status = "consistent"
            conclusion = "Conteos implicados consistentes con las frecuencias y n declarados; no hay estadístico publicado que comparar."
            question = ""
            comparability = "equivalent"
            published_text = "not declared"
            difference = "N/A"
        elif estimator_matches is True:
            status = "consistent"
            conclusion = f"El {published} publicado es consistente con el recalculado dentro del redondeo."
            question = ""
            comparability = "equivalent"
            published_text = f"{published}={published_value}"
            difference = "Dentro del redondeo publicado."
        else:
            status = "not_comparable"
            estimator_name = published.upper()
            conclusion = (
                f"El {estimator_name} publicado no coincide con el recalculado con SE agrupada; "
                "el estimador, la corrección o el método de varianza no están documentados, así que la diferencia no se confirma."
            )
            question = (
                f"¿Qué estimador, corrección o método de varianza usaron para el estadístico {estimator_name} publicado"
                " frente a las frecuencias y n declarados?"
            )
            comparability = "not_equivalent"
            published_text = f"{published}={published_value}"
            difference = "Estimador publicado distinto o no declarado."

        published_label = f"{published.upper()}={published_value}" if statistic else "not declared"
        if published_p is not None:
            published_label += f"; p={published_p}"
        if statistic:
            published_text = published_label
        comparison = None
        if statistic:
            comparison = {
                "comparison_id": "CMP-" + hashlib.sha256(
                    f"{source}|{a}|{b}|{n_a}|{n_b}|{published_value}".encode("utf-8")
                ).hexdigest()[:8],
                "published": _metric_spec(
                    "Two-proportion Z statistic",
                    published_label,
                    definition=(
                        "two-proportion Z statistic"
                        if estimator_matches is True
                        else "test statistic as published (estimator not established)"
                    ),
                    unit="statistic",
                    denominator=f"n={n_a} and n={n_b}",
                    population="groups described in the same statement",
                    calculation_method=(
                        "pooled SE (two-proportion Z)"
                        if estimator_matches is True
                        else f"{published or 'not declared'} (estimator not established)"
                    ),
                    source_location=source,
                ),
                "recomputed": _metric_spec(
                    "Two-proportion Z statistic",
                    f"Z_pooled={z_pooled:.2f}" if z_pooled is not None else recomputed,
                    definition="two-proportion Z statistic",
                    unit="statistic",
                    denominator=f"n={n_a} and n={n_b}",
                    population="groups described in the same statement",
                    calculation_method="pooled SE (two-proportion Z)"
                    + ("; unpooled alternative recorded" if z_unpooled is not None else ""),
                    source_location=source,
                ),
                "comparability": comparability,
                "comparability_reason": (
                    "Misma tabla de frecuencias y n declarados."
                    if comparability == "equivalent"
                    else "El estimador publicado no está declarado o difiere del recalculado; no se declara discrepancia confirmada."
                ),
                "differences": [
                    f"publicado {published_label} frente a Z_pooled={z_pooled:.2f}"
                    if z_pooled is not None
                    else published_label
                ],
                "status": "consistent" if status == "consistent" else "not_comparable",
                "explanation": conclusion,
            }

        outcomes.append(
            DispatchOutcome(
                rule_id="REC-06+REC-02",
                status=status,
                technique="REC-06+REC-02",
                execution=execution,
                question=question,
                metric_comparison=comparison,
                check=_check(
                    claim_or_metric="Two-proportion test statistic from declared frequencies",
                    data_used=source,
                    procedure="REC-06 implied counts (frequency x n); REC-02 contingency (pooled Z, chi-square, Fisher); MAG-01 context gate.",
                    recomputed_result=recomputed,
                    published_result=published_text,
                    difference=difference,
                    conclusion=conclusion,
                    status="verified" if status == "consistent" else "discrepancy",
                    execution_id=execution["execution_id"],
                    comparability=comparability,
                    comparability_reason=(
                        "Misma tabla de frecuencias y n declarados."
                        if comparability == "equivalent"
                        else "El estimador publicado no está declarado o difiere del recalculado; no se declara discrepancia confirmada."
                    ),
                    metric_definition="Two-proportion test statistic",
                    unit="statistic",
                    denominator=f"{n_a} and {n_b}",
                    population="groups described in the same statement",
                    calculation_method="frequency x n; pooled two-proportion Z; chi-square; Fisher",
                ),
            )
        )
    return outcomes


def _frequency_se_rule(text: str, source: str) -> list[DispatchOutcome]:
    """REC-02 (SE variant): audit a declared Z from two estimates +/- SE.

    The paper may report ``0.50 +/- 0.06`` and ``0.16 +/- 0.03`` without
    denominators. The standard identity ``Z = (a-b)/sqrt(se_a^2+se_b^2)`` still
    tests the declared statistic without assuming the unit behind each estimate
    (participants, alleles, samples). Fires only when one statement has exactly
    two estimates with a standard error, a published Z and no exact
    denominators; when denominators exist the count-based rule is stronger.
    """
    outcomes: list[DispatchOutcome] = []
    for sentence in _normalized_sentences(text):
        pairs = list(_SE_STAT_RE.finditer(sentence))
        if len(pairs) != 2:
            continue
        if len(_FREQ_N_RE.findall(sentence)) == 2:
            continue
        statistic = _published_statistic(sentence)
        if statistic is None:
            continue
        published_test, published_value = statistic
        if published_test != "z":
            continue
        estimate_a, se_a = _se_pair(pairs[0])
        estimate_b, se_b = _se_pair(pairs[1])
        if not (0.0 <= estimate_a <= 1.0 and 0.0 <= estimate_b <= 1.0):
            continue
        if not (0.0 < se_a < 0.5 and 0.0 < se_b < 0.5):
            continue
        p_match = _P_PUBLISHED_RE.search(sentence)
        published_p = _to_float(p_match.group("value")) if p_match else None
        result = difference_from_reported_se(
            estimate_a,
            se_a,
            estimate_b,
            se_b,
            published_statistic=published_value,
            published_test=published_test,
            published_p=published_p,
        )
        if result.get("status") == "not_performed":
            continue
        z_recomputed = float(result["z"])
        p_recomputed = float(result["p_two_sided"])
        consistent = result.get("status") == "consistent"
        difference = round(abs(abs(z_recomputed) - abs(published_value)), 4)
        published_text = f"Z={published_value:g}"
        if published_p is not None:
            published_text += f"; p={published_p:g}"
        recomputed_text = (
            f"Z_from_reported_SE={z_recomputed:.2f}; p_two_sided={p_recomputed:.2e}"
        )
        if consistent:
            conclusion = (
                f"El Z publicado ({published_value:g}) coincide con el Z recalculado a "
                f"partir de las estimaciones y sus errores estándar declarados "
                f"({z_recomputed:.2f})."
            )
            comparability_reason = (
                "Mismas estimaciones y errores estándar declarados; el Z se reproduce."
            )
        else:
            conclusion = (
                f"El Z publicado ({published_value:g}) no se reproduce a partir de las "
                f"estimaciones y sus errores estándar declarados ({z_recomputed:.2f}); el "
                f"método de varianza no está documentado, así que no se declara una "
                f"contradicción confirmada."
            )
            comparability_reason = (
                "El método de varianza no está declarado y el Z publicado no se "
                "reproduce; no se declara discrepancia confirmada."
            )
        execution = _execution(
            source,
            "difference_from_reported_se",
            {
                "estimate_a": estimate_a,
                "se_a": se_a,
                "estimate_b": estimate_b,
                "se_b": se_b,
                "published_test": published_test,
                "published_value": published_value,
                "published_p": published_p,
            },
            {
                # Formatted exactly as the check displays them so the
                # execution record can be linked to the check (Level 3).
                "z": f"{z_recomputed:.2f}",
                "p_two_sided": f"{p_recomputed:.2e}",
                "se_difference": f"{float(result['se_difference']):.6f}",
                "status": result["status"],
            },
            "REC-02 (SE variant): Z from two reported estimates and their standard "
            "errors. The denominator/unit behind each estimate is never inferred.",
        )
        question = ""
        if not consistent:
            p_suffix = f" y P = {published_p:g}" if published_p is not None else ""
            question = (
                f"¿Qué estimador o método de varianza produce el Z = {published_value:g}"
                f"{p_suffix} publicado, si las estimaciones y sus errores estándar "
                f"declarados implican Z ≈ {z_recomputed:.2f}?"
            )
        outcomes.append(
            DispatchOutcome(
                rule_id="REC-02+SE",
                status="consistent" if consistent else "discrepancy",
                technique="two-estimate difference from reported standard errors",
                question=question,
                execution=execution,
                check=_check(
                    claim_or_metric=(
                        f"Reported Z={published_value:g} vs two-group difference from "
                        "reported standard errors"
                    ),
                    data_used=source,
                    procedure=(
                        "REC-02 (SE variant): Z = (estimate_A - estimate_B) / "
                        "sqrt(SE_A^2 + SE_B^2); two-sided normal p; comparison with "
                        "the published Z and P when declared."
                    ),
                    recomputed_result=recomputed_text,
                    published_result=published_text,
                    difference=f"{difference:.2f} (Z units)",
                    conclusion=conclusion,
                    status="verified" if consistent else "discrepancy",
                    execution_id=execution["execution_id"],
                    comparability="equivalent" if consistent else "not_equivalent",
                    comparability_reason=comparability_reason,
                    metric_definition=(
                        "Two-group difference Z from reported estimates and standard errors"
                    ),
                    unit="Z statistic",
                    denominator="standard errors as reported",
                    population="groups described in the same statement",
                    calculation_method=(
                        "difference of two estimates from reported standard errors: "
                        "(a-b)/sqrt(se_a^2+se_b^2); two-sided normal p"
                    ),
                    aggregation_level="group comparison",
                ),
            )
        )
    return outcomes


@dataclass(frozen=True)
class TextRule:
    rule_id: str
    pattern: re.Pattern[str]
    handler: Callable[[str, str], list[DispatchOutcome]]


TEXT_RULES: tuple[TextRule, ...] = (
    TextRule("REC-06+REC-02", _FREQ_N_RE, _frequency_statistic_rule),
    TextRule("REC-02+SE", _SE_STAT_RE, _frequency_se_rule),
)


def dispatch_text(text: str, *, source: str) -> list[DispatchOutcome]:
    """Apply every text rule whose pattern occurs in ``text``."""
    outcomes: list[DispatchOutcome] = []
    for rule in TEXT_RULES:
        if rule.pattern.search(text or ""):
            outcomes.extend(rule.handler(text or "", source))
    return outcomes


# ---------------------------------------------------------------------------
# Table rules
# ---------------------------------------------------------------------------

_ID_HINTS = ("id", "sample", "patient", "subject", "donor", "gene", "key", "record", "case")
_COUNT_HINTS = ("count", "total", "pct", "percent", "%", "freq", "proportion", "share")
_SUMMARY_HINTS = ("mean", "median", "average", "sd", "std", "stdev")
_CENSOR_HINTS = ("survival", "follow", "time to", "censored", "event", "dead", "death")


def _count_like(header: str) -> bool:
    """Header names a count/percentage column (standalone ``n``, not any 'n')."""
    low = header.lower().strip()
    return low == "n" or bool(re.search(r"(?<![a-z])n(?![a-z])", low)) or any(h in low for h in _COUNT_HINTS)


def _dict_rows(headers: list[str], rows: list[list[str]]) -> list[dict[str, str]]:
    return [
        {header: (row[idx] if idx < len(row) else "") for idx, header in enumerate(headers)}
        for row in rows
    ]


def _numeric_value(raw: Any) -> float | None:
    """Numeric value, keeping censored tokens (``<5``, ``12+``) as their number."""
    text = str(raw).strip()
    value = _to_float(text)
    if value is not None:
        return value
    cleaned = re.sub(r"^[<>]=?\s*", "", text).rstrip("+").strip()
    return _to_float(cleaned)


def _numeric_values(rows: list[list[str]], index: int) -> list[float]:
    values: list[float] = []
    for row in rows:
        if index < len(row):
            value = _numeric_value(row[index])
            if value is not None:
                values.append(value)
    return values


def _is_censored(header: str, raw_values: list[str]) -> bool:
    low = header.lower()
    if any(hint in low for hint in _CENSOR_HINTS):
        return True
    for raw in raw_values:
        token = str(raw).strip().lower()
        if token in {"na", "n/a", "null", "none"} or any(mark in token for mark in ("<", ">", "+")):
            return True
    return False


def _unique_key_check(headers: list[str], rows: list[list[str]], source: str, input_hash: str) -> DispatchOutcome | None:
    """REC-05 on a table with an entity-like key column."""
    key = next(
        (
            header
            for header in headers
            if any(hint == header.strip().lower() or hint in header.lower() for hint in _ID_HINTS)
            and not _count_like(header)
        ),
        None,
    )
    if not key or len(rows) < 5:
        return None
    result = count_unique(_dict_rows(headers, rows), key, exclude_values=(key, "na", "n/a", "none", "null"))
    if result["rows"] < 5:
        return None
    output = {
        "unique": result["unique"],
        "rows": result["rows"],
        "duplicated_keys": result["duplicated_keys"],
    }
    execution = _execution(
        source,
        "count_unique",
        {"key_column": key},
        output,
        "Cuenta entidades distintas; valores vacíos, NA y la cabecera se excluyen. Un duplicado puede ser una fila repetida legítima.",
        input_hash=input_hash,
    )
    duplicates = "; ".join(result["duplicated_keys"][:5])
    conclusion = f"{result['unique']} valores únicos en {result['rows']} filas de '{key}'."
    if duplicates:
        conclusion += f" Claves repetidas: {duplicates}."
    return DispatchOutcome(
        rule_id="REC-05",
        status="consistent",
        technique="REC-05",
        execution=execution,
        check=_check(
            claim_or_metric=f"Unique entities in column '{key}'",
            data_used=source,
            procedure="REC-05 count_unique with header/NA exclusion.",
            recomputed_result=f"unique={result['unique']}; rows={result['rows']}",
            published_result="not declared",
            difference="N/A",
            conclusion=conclusion,
            status="verified",
            execution_id=execution["execution_id"],
            category="structural",
            metric_definition="Distinct entity count",
            unit="entities",
            denominator=f"{result['rows']} non-empty rows",
            calculation_method="distinct non-empty values of the key column",
            aggregation_level="table",
        ),
    )


def _summary_stats_check(headers: list[str], rows: list[list[str]], source: str, input_hash: str) -> DispatchOutcome | None:
    """REC-03 on a table with individual values and an optional published summary."""
    numeric_columns: list[tuple[str, int]] = []
    for index, header in enumerate(headers):
        values = _numeric_values(rows, index)
        if len(values) >= 5 and not _count_like(header):
            numeric_columns.append((header, index))
    if not numeric_columns:
        return None
    summary_col = next((h for h in headers if any(hint in h.lower() for hint in _SUMMARY_HINTS)), None)
    individual, index = next(((h, i) for h, i in numeric_columns if h != summary_col), numeric_columns[0])
    values = _numeric_values(rows, index)
    raw_values = [row[index] if index < len(row) else "" for row in rows]
    published = None
    if summary_col:
        summary_index = headers.index(summary_col)
        published = next((v for v in _numeric_values(rows, summary_index)), None)
    censored = _is_censored(individual, raw_values)
    result = summary_stats(values, published=published, censored=censored)
    if result.get("status") == "not_performed":
        return None
    output = {
        "n": result["n"],
        "mean": result["mean"],
        "median": result["median"],
        "sd": result.get("sd"),
        "published": published,
        "censored": censored,
    }
    execution = _execution(
        source,
        "summary_stats",
        {"value_column": individual, "published_column": summary_col or ""},
        output,
        "Media/mediana/SD de los valores listados; con censura no se compara la mediana ingenua.",
        input_hash=input_hash,
    )
    if published is None:
        status, conclusion, comparability = "verified", "Estadísticos descriptivos recalculados; no hay resumen publicado en la tabla que comparar.", "equivalent"
    elif result.get("status") == "not_comparable":
        status = "discrepancy"
        conclusion = str(result.get("reason") or "Datos censurados: no comparables con una mediana ingenua.")
        comparability = "uncertain"
    elif result.get("status") == "consistent":
        status, conclusion, comparability = "verified", f"El resumen publicado coincide con la {result.get('matched')} recalculada.", "equivalent"
    else:
        status = "discrepancy"
        conclusion = "El resumen publicado no coincide con media ni mediana recalculadas."
        comparability = "equivalent"
    return DispatchOutcome(
        rule_id="REC-03",
        status=result.get("status", "consistent"),
        technique="REC-03",
        execution=execution,
        check=_check(
            claim_or_metric=f"Summary statistics of '{individual}'",
            data_used=source,
            procedure="REC-03 summary_stats with censoring guard.",
            recomputed_result=f"n={result['n']}; mean={result['mean']}; median={result['median']}; sd={result.get('sd')}",
            published_result=f"{summary_col}={published}" if published is not None else "not declared",
            difference=(
                f"matched={result.get('matched')}; diff={result.get('difference')}"
                if result.get("matched")
                else ("censored" if censored else "N/A")
            ),
            conclusion=conclusion,
            status=status,
            execution_id=execution["execution_id"],
            comparability=comparability,
            comparability_reason=(
                "Datos censurados: la mediana ingenua no es la mediana Kaplan-Meier." if censored else ""
            ),
            category="quantitative" if published is not None else "structural",
            metric_definition="Mean/median/SD of listed values",
            unit="value",
            denominator=str(result["n"]),
            calculation_method="arithmetic mean, median and sample SD",
        ),
    )


# ---------------------------------------------------------------------------
# REC-04 / DEN-02 / DEN-03 / REC-07
# ---------------------------------------------------------------------------

_LABEL_HINTS = ("label", "truth", "actual", "observed", "class", "diagnosis", "gold")
_PRED_HINTS = ("pred", "called", "classified")
_POSITIVE_HINTS = ("positive", "case", "cancer", "disease", "malignant", "abnormal", "yes", "true")
_PUBLISHED_METRIC_HINTS = {"sensitivity": "sensitivity", "specificity": "specificity", "accuracy": "accuracy"}


def _positive_label(labels: list[str]) -> str:
    unique = sorted(set(labels))
    for label in unique:
        if any(hint in label.lower() for hint in _POSITIVE_HINTS):
            return label
    counts = {label: labels.count(label) for label in unique}
    return min(counts, key=lambda label: counts[label]) if counts else ""


def _classification_check(
    headers: list[str], rows: list[list[str]], source: str, input_hash: str
) -> DispatchOutcome | None:
    """REC-04: sensitivity/specificity/accuracy from per-sample rows."""
    label_idx = next((i for i, h in enumerate(headers) if any(k in h.lower() for k in _LABEL_HINTS)), None)
    pred_idx = next(
        (i for i, h in enumerate(headers) if i != label_idx and any(k in h.lower() for k in _PRED_HINTS)),
        None,
    )
    if label_idx is None or pred_idx is None:
        return None
    pairs: list[tuple[str, str]] = []
    for row in rows:
        if label_idx < len(row) and pred_idx < len(row):
            label, pred = row[label_idx].strip(), row[pred_idx].strip()
            if label and pred and label.lower() not in {"na", "n/a"} and pred.lower() not in {"na", "n/a"}:
                pairs.append((label, pred))
    if len(pairs) < 5:
        return None
    positive = _positive_label([label for label, _ in pairs])
    result = classification_metrics(pairs, positive)

    published: dict[str, float] = {}
    for header_idx, header in enumerate(headers):
        for hint, key in _PUBLISHED_METRIC_HINTS.items():
            if hint in header.lower() and result.get(key) is not None:
                value = next((v for v in _numeric_values(rows, header_idx)), None)
                if value is not None:
                    if value > 1.0 and float(result[key]) <= 1.0:
                        value /= 100.0
                    published[key] = value
    mismatches = [key for key, value in published.items() if abs(value - float(result[key])) > 0.005]

    metrics_text = {
        key: f"{float(result[key]):.3f}"
        for key in ("sensitivity", "specificity", "accuracy")
        if result.get(key) is not None
    }
    recomputed = "; ".join(f"{key}={value}" for key, value in metrics_text.items())
    published_text = "; ".join(f"{key}={value}" for key, value in published.items()) or "not declared"
    output = {
        "positive_label": positive,
        "pairs": len(pairs),
        "counts": result["counts"],
        **metrics_text,
        "published": {key: str(value) for key, value in published.items()},
    }
    execution = _execution(
        source,
        "classification_metrics",
        {"label_column": headers[label_idx], "prediction_column": headers[pred_idx], "positive_label": positive},
        output,
        "Sensibilidad/especificidad calculadas sobre las filas suministradas; describen esta tabla, no el modelo del paper.",
        input_hash=input_hash,
    )
    if mismatches:
        status, conclusion, comparability = (
            "discrepancy",
            f"Las métricas publicadas {', '.join(mismatches)} no coinciden con las recalculadas por fila.",
            "uncertain",
        )
        question = f"¿Cómo calcularon {', '.join(mismatches)} publicado frente a las filas por muestra suministradas?"
    else:
        status = "verified"
        comparability = "equivalent"
        conclusion = (
            "Las métricas publicadas coinciden con las recalculadas."
            if published
            else "Métricas recalculadas por fila; no hay métrica publicada en la tabla que comparar."
        )
        question = ""
    return DispatchOutcome(
        rule_id="REC-04",
        status="consistent" if status == "verified" else "not_comparable",
        technique="REC-04",
        execution=execution,
        question=question,
        check=_check(
            claim_or_metric="Per-sample classification metrics",
            data_used=source,
            procedure="REC-04 classification_metrics on label/prediction rows.",
            recomputed_result=recomputed,
            published_result=published_text,
            difference="N/A" if not mismatches else f"mismatches={mismatches}",
            conclusion=conclusion,
            status=status,
            execution_id=execution["execution_id"],
            comparability=comparability,
            comparability_reason="Filas por muestra suministradas; la etiqueta positiva se infiere de la tabla." if comparability == "equivalent" else "La métrica publicada no está definida igual que la recalculada.",
            metric_definition="Sensitivity, specificity, accuracy",
            unit="proportion",
            denominator=str(len(pairs)),
            population=f"rows with positive label '{positive}'",
            calculation_method="tp/(tp+fn), tn/(tn+fp), (tp+tn)/n",
        ),
    )


def _union_check(
    headers: list[str], rows: list[list[str]], source: str, input_hash: str
) -> DispatchOutcome | None:
    """DEN-02 intent (sum vs union) using DEN-01's relation classifier."""
    total_idx = next(
        (i for i, h in enumerate(headers) if any(k in h.lower() for k in ("total", "union", "combined", "overall"))),
        None,
    )
    count_cols = [
        (header, index)
        for index, header in enumerate(headers)
        if index != total_idx
        and (_count_like(header) or any(k in header.lower() for k in ("events", "cases", "affected")))
    ]
    if len(count_cols) < 2 or total_idx is None:
        return None
    used = 0
    explained = 0
    unexplained: list[str] = []
    for row in rows:
        total = _to_float(row[total_idx]) if total_idx < len(row) else None
        parts = [_to_float(row[index]) for _, index in count_cols if index < len(row)]
        parts = [int(p) for p in parts if p is not None]
        if total is None or len(parts) < 2:
            continue
        total_int = int(total)
        used += 1
        result = reconcile_denominators(
            [{"n": part, "context": header} for (header, _), part in zip(count_cols, parts)]
            + [{"n": total_int, "context": "union/total"}]
        )
        relation = next((r for r in result.get("relations", []) if str(total_int) in r), "")
        if sum(parts) == total_int or (sum(parts) > total_int and all(part <= total_int for part in parts)):
            explained += 1
        else:
            unexplained.append(f"{'+'.join(map(str, parts))} vs {total_int}" + (f" ({relation})" if relation else ""))
    if used == 0:
        return None
    output = {"rows_used": used, "explained": explained, "unexplained": len(unexplained), "examples": unexplained[:3]}
    execution = _execution(
        source,
        "union_vs_sum",
        {"part_columns": [h for h, _ in count_cols], "total_column": headers[total_idx]},
        output,
        "Comprueba si el total es la unión de las partes (solapamiento) o su suma; no decide cuál es correcta sin la definición del paper.",
        input_hash=input_hash,
    )
    if unexplained:
        status, conclusion, comparability = (
            "discrepancy",
            "El total no se explica como suma ni como unión de las partes declaradas.",
            "uncertain",
        )
        question = "¿El total de la tabla es la unión de los grupos o su suma, y cómo trataron el solapamiento?"
    else:
        status, conclusion, comparability, question = (
            "verified",
            "Cada total se explica como suma exacta o como unión con solapamiento.",
            "equivalent",
            "",
        )
    return DispatchOutcome(
        rule_id="DEN-02",
        status="consistent" if status == "verified" else "not_comparable",
        technique="DEN-02 (clasificador de relaciones DEN-01)",
        execution=execution,
        question=question,
        check=_check(
            claim_or_metric="Part counts versus total/union",
            data_used=source,
            procedure="DEN-01 reconcile_denominators applied to parts + total (sum/subset relations).",
            recomputed_result=f"rows={used}; explained={explained}; unexplained={len(unexplained)}",
            published_result=f"total column '{headers[total_idx]}'",
            difference="; ".join(unexplained[:3]) or "N/A",
            conclusion=conclusion,
            status=status,
            execution_id=execution["execution_id"],
            comparability=comparability,
            comparability_reason="" if comparability == "equivalent" else "La definición de total (suma vs unión) no está documentada.",
            metric_definition="Sum versus union of overlapping groups",
            unit="count",
            denominator=f"{used} rows",
            calculation_method="sum(parts) compared with total; subset relation when overlap",
        ),
    )


def _exactly_at_least_check(
    headers: list[str], rows: list[list[str]], source: str, input_hash: str
) -> DispatchOutcome | None:
    """DEN-03: exactly-k versus at-least-k when the table declares the definition."""
    pct_idx = next(
        (
            i
            for i, h in enumerate(headers)
            if any(k in h.lower() for k in ("exactly", "exactamente", "at least", "al menos", "at_least", "atleast"))
            and any(k in h.lower() for k in ("pct", "percent", "%"))
        ),
        None,
    )
    if pct_idx is None:
        return None
    count_idx = next(
        (i for i, h in enumerate(headers) if i != pct_idx and _count_like(h)),
        None,
    )
    if count_idx is None:
        return None
    counts = [int(v) for v in _numeric_values(rows, count_idx)]
    published = next((v for v in _numeric_values(rows, pct_idx)), None)
    if len(counts) < 5 or published is None:
        return None
    digits = re.search(r"\d+", headers[pct_idx])
    k = int(digits.group(0)) if digits else max(counts)
    result = exactly_vs_at_least(counts, k, published)
    if result.get("status") == "not_performed":
        return None
    matches = result.get("matches") or []
    output = {
        "k": k,
        "exactly": str(result["exactly"]),
        "at_least": str(result["at_least"]),
        "published": str(published),
        "matches": matches,
    }
    execution = _execution(
        source,
        "exactly_vs_at_least",
        {"count_column": headers[count_idx], "percentage_column": headers[pct_idx], "k": k},
        output,
        "Compara la definición publicada (exactamente k o al menos k) con la distribución de conteos.",
        input_hash=input_hash,
    )
    if matches:
        status, conclusion, comparability, question = (
            "verified",
            f"El porcentaje publicado coincide con la definición '{matches[0]}'.",
            "equivalent",
            "",
        )
    else:
        status, conclusion, comparability = (
            "discrepancy",
            str(result.get("reason") or "La definición publicada no corresponde a exactamente-k ni a al-menos-k."),
            "uncertain",
        )
        question = f"¿El porcentaje publicado corresponde a exactamente {k} o a al menos {k}?"
    return DispatchOutcome(
        rule_id="DEN-03",
        status="consistent" if status == "verified" else "not_comparable",
        technique="DEN-03",
        execution=execution,
        question=question,
        check=_check(
            claim_or_metric=f"Exactly {k} versus at least {k}",
            data_used=source,
            procedure="DEN-03 exactly_vs_at_least over the count distribution.",
            recomputed_result=f"exactly={result['exactly']}; at_least={result['at_least']}",
            published_result=f"{published}",
            difference=f"k={k}",
            conclusion=conclusion,
            status=status,
            execution_id=execution["execution_id"],
            comparability=comparability,
            comparability_reason="" if comparability == "equivalent" else "La definición exactly/at-least no coincide con el porcentaje publicado.",
            metric_definition="Definition of the published percentage",
            unit="%",
            denominator=str(len(counts)),
            calculation_method="share of counts equal to / at least k",
        ),
    )


def _median_stratum_check(
    headers: list[str], rows: list[list[str]], source: str, input_hash: str
) -> DispatchOutcome | None:
    """REC-07: median of stratum rates versus the pooled rate."""
    numerator_idx = next(
        (i for i, h in enumerate(headers) if any(k in h.lower() for k in ("event", "case", "affected", "positive", "death"))),
        None,
    )
    denominator_idx = next(
        (
            i
            for i, h in enumerate(headers)
            if i != numerator_idx
            and any(k in h.lower() for k in ("at_risk", "denominator", "total", "participants"))
        ),
        None,
    )
    if numerator_idx is None or denominator_idx is None:
        return None
    strata: list[tuple[int, int]] = []
    for row in rows:
        if numerator_idx < len(row) and denominator_idx < len(row):
            numerator, denominator = _to_float(row[numerator_idx]), _to_float(row[denominator_idx])
            if numerator is not None and denominator is not None and denominator > 0 and 0 <= numerator <= denominator:
                strata.append((int(numerator), int(denominator)))
    if len(strata) < 3:
        return None
    result = median_stratum_vs_global(strata)
    if result.get("status") == "not_performed":
        return None
    differ = bool(result.get("differ"))
    median_text = f"{float(result['median_of_strata']):.2f}"
    pooled_text = f"{float(result['pooled']):.2f}"
    output = {
        "median_of_strata": median_text,
        "pooled": pooled_text,
        "strata": len(strata),
        "differ": differ,
    }
    execution = _execution(
        source,
        "median_stratum_vs_global",
        {"numerator_column": headers[numerator_idx], "denominator_column": headers[denominator_idx], "strata": len(strata)},
        output,
        "La mediana de tasas por estrato y la tasa agrupada son estimadores distintos; el paper debe definir cuál usa.",
        input_hash=input_hash,
    )
    if differ:
        status, conclusion, comparability = (
            "discrepancy",
            "La mediana de las tasas por estrato difiere de la tasa global agrupada.",
            "uncertain",
        )
        question = "¿La tasa principal del paper es la mediana por estrato o la tasa global agrupada?"
    else:
        status, conclusion, comparability, question = (
            "verified",
            "La mediana por estrato y la tasa agrupada coinciden.",
            "equivalent",
            "",
        )
    return DispatchOutcome(
        rule_id="REC-07",
        status="consistent" if status == "verified" else "not_comparable",
        technique="REC-07",
        execution=execution,
        question=question,
        check=_check(
            claim_or_metric="Median stratum rate versus pooled rate",
            data_used=source,
            procedure="REC-07 median_stratum_vs_global over numerator/denominator strata.",
            recomputed_result=f"median_strata={median_text}; pooled={pooled_text}",
            published_result="not declared",
            difference=f"{abs(float(result['median_of_strata']) - float(result['pooled'])):.2f}",
            conclusion=conclusion,
            status=status,
            execution_id=execution["execution_id"],
            comparability=comparability,
            comparability_reason="" if comparability == "equivalent" else "Mediana por estrato y tasa agrupada son estimadores distintos.",
            metric_definition="Stratum-weighted rate versus median of stratum rates",
            unit="%",
            denominator=str(sum(d for _, d in strata)),
            calculation_method="100*sum(n)/sum(d) versus median(100*n/d)",
        ),
    )


def _label_order_check(
    headers: list[str], rows: list[list[str]], source: str, input_hash: str
) -> DispatchOutcome | None:
    """DTA-02: printed label order versus the derived numeric order."""
    label_idx = next(
        (
            i
            for i, h in enumerate(headers)
            if any(k in h.lower() for k in ("label", "stage", "grade", "order", "rank", "class", "group"))
        ),
        None,
    )
    if label_idx is None:
        return None
    value_idx = next(
        (i for i, h in enumerate(headers) if i != label_idx and len(_numeric_values(rows, i)) >= 3),
        None,
    )
    if value_idx is None:
        return None
    labels = [row[label_idx].strip() for row in rows if label_idx < len(row) and row[label_idx].strip()]
    derived = _numeric_values(rows, value_idx)
    if len(labels) != len(derived) or len(derived) < 3:
        return None
    ordered_context = any(
        token in " ".join(labels).lower() for token in ("stage", "grade", "i", "ii", "iii", "iv")
    ) or any(k in headers[label_idx].lower() for k in ("stage", "grade", "order", "rank"))
    if not ordered_context:
        return None
    result = label_order_consistency(derived, labels)
    if result.get("status") == "not_performed":
        return None
    follows = str(result.get("follows"))
    printed_text = f"{float(result['printed_r']):.3f}"
    swapped_text = f"{float(result['swapped_r']):.3f}"
    output = {"printed_r": printed_text, "swapped_r": swapped_text, "follows": follows, "labels": labels[:8]}
    execution = _execution(
        source,
        "label_order_consistency",
        {"label_column": headers[label_idx], "value_column": headers[value_idx]},
        output,
        "r = ±1 solo prueba consistencia interna; cuál etiqueta es verdadera lo dice la corrección del paper.",
        input_hash=input_hash,
    )
    reversed_order = follows == "reversed"
    return DispatchOutcome(
        rule_id="DTA-02",
        status="not_comparable" if reversed_order else "consistent",
        technique="DTA-02",
        execution=execution,
        question=(
            "¿El orden de las etiquetas de la tabla corresponde al de los valores, o están invertidas?"
            if reversed_order
            else ""
        ),
        check=_check(
            claim_or_metric=f"Label order consistency in '{headers[label_idx]}'",
            data_used=source,
            procedure="DTA-02 label_order_consistency (printed order vs reversed order).",
            recomputed_result=f"printed_r={printed_text}; swapped_r={swapped_text}; follows={follows}",
            published_result="printed label order",
            difference=f"follows {follows}",
            conclusion=(
                "Los valores siguen el orden de etiquetas impreso."
                if not reversed_order
                else "Los valores siguen el orden inverso al de las etiquetas impresas; puede ser una tabla pre-corrección."
            ),
            status="verified" if not reversed_order else "discrepancy",
            execution_id=execution["execution_id"],
            comparability="equivalent" if not reversed_order else "uncertain",
            comparability_reason="" if not reversed_order else "El orden impreso no coincide con el derivado; la corrección diría cuál es correcto.",
            metric_definition="Order correlation between labels and values",
            unit="correlation",
            denominator=str(len(derived)),
            calculation_method="correlation of values with printed order and with reversed order",
        ),
    )


@dataclass(frozen=True)
class TableRule:
    rule_id: str
    shapes: tuple[str, ...]
    handler: Callable[[list[str], list[list[str]], str, str], DispatchOutcome | None]


TABLE_RULES: tuple[TableRule, ...] = (
    TableRule("REC-05", ("individual_values", "group_counts", "frequencies", "per_sample", "unknown"), _unique_key_check),
    TableRule("REC-03", ("individual_values", "group_counts", "frequencies"), _summary_stats_check),
    TableRule("REC-04", ("per_sample",), _classification_check),
    TableRule("DEN-02", ("group_counts", "frequencies", "unknown"), _union_check),
    TableRule("DEN-03", ("group_counts", "unknown"), _exactly_at_least_check),
    TableRule("REC-07", ("group_counts", "unknown"), _median_stratum_check),
    TableRule("DTA-02", ("group_counts", "individual_values", "unknown"), _label_order_check),
)


def dispatch_table(
    headers: list[str],
    rows: list[list[str]],
    *,
    source: str,
    input_hash: str = "",
) -> list[DispatchOutcome]:
    """Apply every table rule that matches the classified shape."""
    if not headers or not rows:
        return []
    shape = classify_table_shape(headers, rows)
    outcomes: list[DispatchOutcome] = []
    for rule in TABLE_RULES:
        if shape not in rule.shapes:
            continue
        outcome = rule.handler(headers, rows, source, input_hash)
        if outcome is not None and outcome.applicable:
            outcomes.append(outcome)
    return outcomes


# ---------------------------------------------------------------------------
# DTA-01: data object versus text figures (needs both a table and paper text)
# ---------------------------------------------------------------------------

_DOCUMENTED_FILTER_RE = re.compile(
    r"(?i)(?:data|records|samples|patients|cases|genes)[^.]{0,80}(?:were |was )?"
    r"(?:filtered|excluded|removed|restricted)|(?:after|applying)[^.]{0,40}(?:filter|exclusion)"
    r"|(?:subset|derived)\s+(?:of|from)"
)


def extract_category_counts(
    headers: list[str],
    rows: list[list[str]],
    *,
    source: str,
) -> dict[str, Any] | None:
    """Category -> count for one table, used later by DTA-01."""
    if not headers or len(rows) < 2:
        return None
    category_idx = next(
        (
            i
            for i, h in enumerate(headers)
            if not _numeric_values(rows, i)
            and 2 <= len({row[i].strip() for row in rows if i < len(row) and row[i].strip()}) <= 30
        ),
        None,
    )
    if category_idx is None:
        return None
    count_idx = next(
        (i for i, h in enumerate(headers) if i != category_idx and _count_like(h) and len(_numeric_values(rows, i)) >= 2),
        None,
    )
    if count_idx is None:
        return None
    categories: dict[str, int] = {}
    for row in rows:
        if category_idx < len(row) and count_idx < len(row):
            label = row[category_idx].strip()
            value = _to_float(row[count_idx])
            if label and value is not None:
                categories[label] = categories.get(label, 0) + int(value)
    if len(categories) < 2:
        return None
    return {"source": source, "categories": categories}


def dispatch_cross_text(
    objects: Iterable[dict[str, Any]],
    text: str,
    *,
    source: str,
) -> list[DispatchOutcome]:
    """DTA-01: compare parsed data-object counts with figures stated in the text."""
    outcomes: list[DispatchOutcome] = []
    documented_filter = bool(_DOCUMENTED_FILTER_RE.search(text or ""))
    for obj in objects:
        categories = obj.get("categories") or {}
        text_counts: dict[str, int] = {}
        for category in categories:
            if len(str(category)) < 3:
                continue
            match = re.search(
                r"(?<![A-Za-z0-9])"
                + re.escape(str(category))
                + r"[^.\n]{0,40}?(?:(?:n\s*=\s*|[:=]\s*)(\d+)"
                + r"|(\d+)\s+(?:samples|patients|cases|records|genes|individuals|participants))",
                text or "",
                re.IGNORECASE,
            )
            if match:
                text_counts[str(category)] = int(match.group(1) or match.group(2))
        if len(text_counts) < 3:
            continue
        object_counts = {category: int(categories[category]) for category in text_counts}
        result = compare_object_to_text(object_counts, text_counts)
        object_total = int(result["object_total"])
        text_total = int(result["text_total"])
        differences = int(len(result["differences"]))
        output = {
            "object_total": object_total,
            "text_total": text_total,
            "differences": differences,
            "status": result["status"],
            "documented_filter": documented_filter,
        }
        execution = _execution(
            source,
            "object_vs_text_counts",
            {"object_file": obj.get("source", ""), "categories": sorted(text_counts)},
            output,
            "Compara conteos del objeto de datos con cifras del texto; un subconjunto filtrado documentado no es un error.",
        )
        derived = result["status"] == "not_comparable"
        if result["status"] == "consistent":
            status, conclusion, comparability, question = (
                "verified",
                "Los conteos del objeto de datos coinciden con las cifras del texto.",
                "equivalent",
                "",
            )
        elif derived and documented_filter:
            status, conclusion, comparability, question = (
                "verified",
                "No comparable: el objeto es un subconjunto filtrado y el filtro está documentado; no se declara hallazgo.",
                "not_applicable",
                "",
            )
        else:
            status = "discrepancy"
            comparability = "uncertain"
            conclusion = (
                "Los conteos del objeto no coinciden con el texto"
                + ("; el objeto tiene menos registros (posible derivado filtrado no documentado)." if derived else ".")
            )
            question = "¿El objeto de datos y las cifras del texto describen la misma población, o aplicaron un filtro no documentado?"
        outcomes.append(
            DispatchOutcome(
                rule_id="DTA-01",
                status="consistent" if status == "verified" else "not_comparable",
                technique="DTA-01",
                execution=execution,
                question=question,
                check=_check(
                    claim_or_metric="Data object counts versus text figures",
                    data_used=f"{obj.get('source', '')}; {source}",
                    procedure="DTA-01 compare_object_to_text with a documented-filter guard.",
                    recomputed_result=f"object_total={object_total}; text_total={text_total}",
                    published_result="; ".join(f"{k}={v}" for k, v in sorted(text_counts.items())[:6]),
                    difference=f"differences={differences}",
                    conclusion=conclusion,
                    status=status,
                    execution_id=execution["execution_id"],
                    comparability=comparability,
                    comparability_reason=(
                        "" if comparability == "equivalent"
                        else ("Subconjunto derivado con filtro documentado." if derived and documented_filter
                              else "No se demostró que objeto y texto usen la misma definición/población.")
                    ),
                    metric_definition="Category counts from a data object versus the paper text",
                    unit="count",
                    denominator=f"text_total={text_total}",
                    population="data object versus text statement",
                    calculation_method="per-category counts compared one to one",
                ),
            )
        )
    return outcomes



# ---------------------------------------------------------------------------
# Hybrid extraction: the LLM transcribes inputs, the engine recomputes
# ---------------------------------------------------------------------------


def _field(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def dispatch_reported_statistics(items: Iterable[Any], *, source: str) -> list[DispatchOutcome]:
    """REC-06 + REC-02 from structured inputs extracted by the reviewer LLM.

    The model never computes the statistic: it only fills frequencies,
    denominators, the published value and the estimator it read. This function
    rebuilds the same text shape the deterministic rule already understands and
    keeps the extracted literal quote in the check.
    """
    outcomes: list[DispatchOutcome] = []
    for item in items:
        frequencies = [float(v) for v in (_field(item, "frequencies") or [])]
        denominators = [int(v) for v in (_field(item, "denominators") or [])]
        standard_errors = [float(v) for v in (_field(item, "standard_errors") or [])]
        if len(frequencies) != 2:
            continue
        statistic = str(_field(item, "statistic") or "z").lower()
        value = _field(item, "published_value")
        published_p = _field(item, "published_p")
        estimator = str(_field(item, "estimator_declared") or "")
        quote = str(_field(item, "evidence_quote") or "").strip()
        if len(denominators) != 2 and len(standard_errors) == 2:
            # No denominator was declared, but the paper gave mean +/- SE: the
            # engine can still test the reported Z without inventing a count.
            if statistic != "z":
                continue
            sentence = (
                f"{frequencies[0]:g} ± {standard_errors[0]:g} vs "
                f"{frequencies[1]:g} ± {standard_errors[1]:g}"
            )
            if value is not None:
                sentence += f" (Z = {float(value):g})"
            if published_p is not None:
                sentence += f", p={float(published_p):g}"
            if estimator:
                sentence += f" ({estimator})"
            for outcome in _frequency_se_rule(sentence, source):
                if quote and outcome.check:
                    outcome.check["published_result"] = (
                        f'{outcome.check["published_result"]} [literal: "{quote[:200]}"]'
                    )
                outcomes.append(outcome)
            continue
        if len(denominators) != 2:
            continue
        sentence = f"frequencies {frequencies[0]:g} (n={denominators[0]}) vs {frequencies[1]:g} (n={denominators[1]})"
        if value is not None:
            sentence += f" and Fisher p {float(value):g}" if statistic == "fisher" else f" and {statistic} publicado {float(value):g}"
        if published_p is not None:
            sentence += f", p={float(published_p):g}"
        if estimator:
            sentence += f" ({estimator})"
        for outcome in _frequency_statistic_rule(sentence, source):
            if quote and outcome.check:
                outcome.check["published_result"] = (
                    f'{outcome.check["published_result"]} [literal: "{quote[:200]}"]'
                )
            outcomes.append(outcome)
    return outcomes
