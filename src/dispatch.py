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
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import NormalDist
from typing import Any, Callable, Iterable

from decision import contexts_comparable
from models import ExecutionRecord
from recompute import (
    classify_table_shape,
    contingency,
    count_unique,
    implied_count,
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
        if chi2 is not None:
            recomputed += f"; chi2={float(chi2):g}"
        fisher_text = f"{float(result['p_fisher']):.4g}" if result.get("p_fisher") is not None else ""
        if fisher_text:
            recomputed += f"; Fisher_p={fisher_text}"

        output = {
            "counts": [a, b],
            "denominators": [n_a, n_b],
            "z_pooled": f"{z_pooled:.2f}" if z_pooled is not None else None,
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

        outcomes.append(
            DispatchOutcome(
                rule_id="REC-06+REC-02",
                status=status,
                technique="REC-06+REC-02",
                execution=execution,
                question=question,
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


@dataclass(frozen=True)
class TextRule:
    rule_id: str
    pattern: re.Pattern[str]
    handler: Callable[[str, str], list[DispatchOutcome]]


TEXT_RULES: tuple[TextRule, ...] = (
    TextRule("REC-06+REC-02", _FREQ_N_RE, _frequency_statistic_rule),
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


@dataclass(frozen=True)
class TableRule:
    rule_id: str
    shapes: tuple[str, ...]
    handler: Callable[[list[str], list[list[str]], str, str], DispatchOutcome | None]


TABLE_RULES: tuple[TableRule, ...] = (
    TableRule("REC-05", ("individual_values", "group_counts", "frequencies", "per_sample", "unknown"), _unique_key_check),
    TableRule("REC-03", ("individual_values", "group_counts", "frequencies"), _summary_stats_check),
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
