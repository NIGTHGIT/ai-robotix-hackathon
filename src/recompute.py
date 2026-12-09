"""General recomputation engine (REC/DEN/DTA techniques).

Pure, paper-agnostic functions over data structures (rows, counts, values).
Each function returns a dict with a canonical ``status`` from
``decision.QUANTITATIVE_OUTCOMES``-compatible values plus the inputs it used, so
callers can render a verification record, a finding, or a question without
re-implementing the arithmetic.

No function knows about a specific paper or domain.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from typing import Any, Iterable, Literal

Shape = Literal["frequencies", "group_counts", "per_sample", "individual_values", "unknown"]


# ---------------------------------------------------------------------------
# 1. Common base
# ---------------------------------------------------------------------------


def classify_table_shape(headers: list[str], rows: list[list[str]]) -> Shape:
    """Classify a table by shape, not by domain.

    - ``per_sample``: one row per sample with a label-like and a prediction-like
      (or score + threshold) column.
    - ``frequencies``: numeric columns in [0, 1] whose values look like parts of
      one exhaustive set.
    - ``group_counts``: a categorical column plus integer counts.
    - ``individual_values``: one numeric column with many individual values.
    - ``unknown`` otherwise.
    """
    low = [h.lower() for h in headers]
    numeric_rows = [[_to_float(v) for v in row] for row in rows]
    numeric_cols = 0
    for idx in range(len(headers)):
        values = [r[idx] for r in numeric_rows if idx < len(r) and r[idx] is not None]
        if values and len(values) >= max(2, len(rows) // 2):
            numeric_cols += 1

    label_col = any(any(k in h for k in ("label", "truth", "actual", "observed", "class", "diagnosis")) for h in low)
    pred_col = any(any(k in h for k in ("pred", "called", "classified", "score", "probability")) for h in low)
    if label_col and pred_col:
        return "per_sample"

    for idx in range(len(headers)):
        values = [r[idx] for r in numeric_rows if idx < len(r) and r[idx] is not None]
        if len(values) >= 2 and all(0.0 <= v <= 1.0 for v in values):
            if any(k in low[idx] for k in ("freq", "proportion", "share", "prob", "rate")):
                return "frequencies"

    if numeric_cols >= 1 and any(not any(k in h for k in ("n", "count", "total", "cases", "pct", "%")) for h in low):
        return "group_counts" if len(headers) >= 2 else "individual_values"
    if len(headers) == 1 and len(rows) >= 5:
        return "individual_values"
    return "unknown"


def _to_float(value: Any) -> float | None:
    try:
        return float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def extract_numbers_with_context(text: str, window: int = 60) -> list[dict[str, Any]]:
    """Every number with its local context window (subject/statistic/unit hint)."""
    import re

    out: list[dict[str, Any]] = []
    for match in re.finditer(r"\d+(?:[.,]\d+)?\s*%?", text or ""):
        out.append(
            {
                "token": match.group(0).strip(),
                "value": _to_float(match.group(0).rstrip("%")),
                "is_percent": match.group(0).strip().endswith("%"),
                "context": text[max(0, match.start() - window) : match.end() + window],
            }
        )
    return out


# ---------------------------------------------------------------------------
# 2. REC-02: contingency tests
# ---------------------------------------------------------------------------


def contingency(table: list[list[int]], published_p: float | None = None, published_test: str = "") -> dict[str, Any]:
    """chi-square, Fisher (2x2) and two-proportion Z with a pooled SE.

    Compares only the significance conclusion when the published test differs
    from the recomputed one; never compares a chi-square with a Z numerically.
    """
    from scipy.stats import chi2_contingency, fisher_exact

    expected_low = False
    try:
        _chi2, p_chi, _dof, expected = chi2_contingency(table)
        expected_low = bool(min(min(row) for row in expected) < 5)
    except Exception:
        p_chi = None
    fisher_p = None
    if len(table) == 2 and len(table[0]) == 2:
        _, fisher_p = fisher_exact(table)
    z_pooled = None
    try:
        (a, b), (c, d) = table
        p1, p2 = a / (a + b), c / (c + d)
        pool = (a + c) / (a + b + c + d)
        se = math.sqrt(pool * (1 - pool) * (1 / (a + b) + 1 / (c + d)))
        if se:
            z = (p1 - p2) / se
            z_pooled = 2 * (1 - 0.5 * (1 + math.erf(abs(z) / math.sqrt(2))))
    except Exception:
        z_pooled = None

    preferred_p = fisher_p if (expected_low and fisher_p is not None) else p_chi
    status = "consistent"
    significance_agrees = None
    if published_p is not None and preferred_p is not None:
        significance_agrees = (published_p < 0.05) == (preferred_p < 0.05)
        declared = (published_test or "").lower()
        if declared and declared not in {"chi2", "chi-square", "fisher", "binomial", "z"}:
            # A different estimator (adjusted, clustered, ...) is not numerically
            # comparable; only the significance conclusion can be compared.
            status = "not_comparable"
        elif not significance_agrees:
            status = "confirmed_discrepancy"
        else:
            status = "consistent"
    return {
        "chi2": round(_chi2, 4) if p_chi is not None else None,
        "p_chi": p_chi,
        "p_fisher": fisher_p,
        "p_z_pooled": z_pooled,
        "expected_below_5": expected_low,
        "preferred_p": preferred_p,
        "status": status,
        "significance_agrees": significance_agrees,
        "reason": (
            "Fisher preferred (expected count < 5)." if expected_low else "chi-square on the full table."
        ),
    }


# ---------------------------------------------------------------------------
# 3. REC-06: implied count from frequency x denominator
# ---------------------------------------------------------------------------


def implied_count(frequency: float, denominator: int, decimals: int = 2) -> dict[str, Any]:
    """Infer the integer numerator and the rounding-compatible range."""
    if denominator <= 0:
        return {"status": "not_performed", "reason": "no denominator"}
    product = frequency * denominator
    nearest = round(product)
    candidates = [
        j
        for j in range(0, denominator + 1)
        if round(j / denominator, decimals) == round(frequency, decimals)
    ]
    return {
        "product": round(product, 3),
        "nearest": nearest,
        "candidates": candidates[:8],
        "ambiguous": len(candidates) > 1,
        "status": "consistent" if candidates else "insufficient_information",
        "reason": "" if candidates else "la frecuencia no corresponde a ningún conteo entero con ese denominador",
    }


# ---------------------------------------------------------------------------
# 3b. REC-02 (SE variant): difference of two estimates with reported SEs
# ---------------------------------------------------------------------------


def difference_from_reported_se(
    estimate_a: float,
    se_a: float,
    estimate_b: float,
    se_b: float,
    *,
    published_statistic: float | None = None,
    published_test: str = "z",
    published_p: float | None = None,
) -> dict[str, Any]:
    """Z for the difference of two independent estimates from their reported SEs.

    ``Z = (estimate_a - estimate_b) / sqrt(se_a^2 + se_b^2)`` is the standard
    identity for independent estimates. It makes no assumption about what one
    unit of the estimate is (participants, alleles, samples), so it can audit a
    declared test when the paper states mean +/- SE but no denominator. It
    never replaces the count-based two-proportion test when exact counts are
    available; callers prefer that path when they have it.
    """
    if se_a <= 0 or se_b <= 0:
        return {"status": "not_performed", "reason": "standard errors must be positive"}
    se_difference = math.sqrt(se_a**2 + se_b**2)
    z = (estimate_a - estimate_b) / se_difference
    p_two_sided = 2 * (1 - statistics.NormalDist().cdf(abs(z)))

    status = "consistent"
    reason = ""
    agrees: bool | None = None
    declared = (published_test or "z").strip().lower()
    if published_statistic is not None and declared in {"z", "normal"}:
        tolerance = max(0.01, 0.75 * 10 ** -_decimals(published_statistic))
        targets = [abs(published_statistic)]
        if published_p is not None and 0 < published_p < 1:
            targets.append(abs(statistics.NormalDist().inv_cdf(1 - published_p / 2)))
        agrees = any(abs(abs(z) - target) <= tolerance for target in targets)
        status = "consistent" if agrees else "discrepancy"
        if not agrees:
            reason = (
                "El Z recalculado a partir de las estimaciones y sus errores estándar "
                "declarados no coincide con el Z publicado."
            )
    elif published_p is not None:
        # A different estimator (chi-square, Fisher, adjusted) is not
        # numerically comparable with this Z; only significance is compared.
        agrees = (published_p < 0.05) == (p_two_sided < 0.05)
        status = "consistent" if agrees else "not_comparable"
        if not agrees:
            reason = "La conclusión de significación difiere de la declarada."

    return {
        "estimate_a": estimate_a,
        "se_a": se_a,
        "estimate_b": estimate_b,
        "se_b": se_b,
        "difference": round(estimate_a - estimate_b, 6),
        "se_difference": round(se_difference, 6),
        "z": round(z, 4),
        "p_two_sided": p_two_sided,
        "published_statistic": published_statistic,
        "published_p": published_p,
        "agrees": agrees,
        "status": status,
        "reason": reason,
    }


# ---------------------------------------------------------------------------
# 4. REC-05: unique count per key
# ---------------------------------------------------------------------------


def count_unique(rows: Iterable[dict[str, str]], key: str, exclude_values: Iterable[str] = ()) -> dict[str, Any]:
    """Count distinct entities, excluding header/footer-like rows."""
    excluded = {str(v).strip().lower() for v in exclude_values}
    values = []
    for row in rows:
        value = str(row.get(key, "") or "").strip()
        if not value or value.lower() in excluded:
            continue
        values.append(value)
    counts = Counter(values)
    return {
        "unique": len(counts),
        "rows": len(values),
        "duplicated_keys": [k for k, n in counts.items() if n > 1][:8],
        "status": "consistent",
    }


# ---------------------------------------------------------------------------
# 5. REC-03: summary statistics from listed values
# ---------------------------------------------------------------------------


def summary_stats(values: list[float], published: float | None = None, *, censored: bool = False) -> dict[str, Any]:
    """Mean/median/SD from individual values, with censoring and truncation guards."""
    clean = [v for v in values if v is not None]
    if not clean:
        return {"status": "not_performed", "reason": "no values"}
    result = {
        "n": len(clean),
        "mean": round(statistics.mean(clean), 4),
        "median": round(statistics.median(clean), 4),
        "sd": round(statistics.stdev(clean), 4) if len(clean) > 1 else None,
    }
    if published is None:
        result["status"] = "consistent"
        return result
    if censored:
        result.update(
            status="not_comparable",
            reason="datos censurados: la mediana ingenua no es la mediana Kaplan-Meier",
        )
        return result
    best = min((abs(result["mean"] - published), "mean"), (abs(result["median"] - published), "median"))
    tolerance = max(0.5 * 10 ** -_decimals(published), 1e-9)
    result.update(
        matched=best[1],
        difference=round(best[0], 4),
        status="consistent" if best[0] <= tolerance else "confirmed_discrepancy",
    )
    return result


def _decimals(value: float) -> int:
    text = str(value)
    return len(text.split(".")[1]) if "." in text else 0


# ---------------------------------------------------------------------------
# 6. DEN-01: denominator reconciliation
# ---------------------------------------------------------------------------


def reconcile_denominators(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Classify a set of n values for the same concept.

    ``entries`` items: ``{"n": int, "context": str, "location": str}``.
    Relations tested: equality, sum of parts, subset, pipeline stages.
    """
    values = sorted({int(e["n"]) for e in entries if e.get("n") is not None})
    if len(values) <= 1:
        return {"classification": "consistent", "values": values, "relations": []}
    relations: list[str] = []
    for total in values:
        others = [v for v in values if v != total]
        if others and sum(others) == total:
            relations.append(f"{' + '.join(map(str, others))} = {total} (suma de partes)")
        if others and sum(others) > total and all(v <= total for v in others):
            relations.append(f"subconjunto de {total}: {others}")
    pipeline = all(values[i] >= values[i + 1] for i in range(len(values) - 1))
    explained = bool(relations) or pipeline
    return {
        "classification": "different_populations" if explained else "insufficient_info",
        "values": values,
        "relations": relations,
        "pipeline_stages": pipeline,
        "status": "consistent" if explained else "insufficient_information",
    }


# ---------------------------------------------------------------------------
# 7. DEN-03: exactly k vs at least k
# ---------------------------------------------------------------------------


def exactly_vs_at_least(counts: list[int], k: int, published_pct: float) -> dict[str, Any]:
    total = len(counts)
    if not total:
        return {"status": "not_performed", "reason": "no distribution"}
    exact = 100 * sum(1 for c in counts if c == k) / total
    at_least = 100 * sum(1 for c in counts if c >= k) / total
    matches = [
        name
        for name, value in (("exactly", exact), ("at_least", at_least))
        if abs(value - published_pct) <= 0.5
    ]
    return {
        "exactly": round(exact, 1),
        "at_least": round(at_least, 1),
        "published": published_pct,
        "matches": matches,
        "status": "consistent" if matches else "not_comparable",
        "reason": "" if matches else "la definición publicada no corresponde a exactamente-k ni a al-menos-k",
    }


# ---------------------------------------------------------------------------
# 8. REC-07: median per stratum vs pooled rate
# ---------------------------------------------------------------------------


def median_stratum_vs_global(strata: list[tuple[int, int]]) -> dict[str, Any]:
    """Compare the median of per-stratum rates with the pooled rate."""
    rates = [100 * numerator / denominator for numerator, denominator in strata if denominator]
    if not rates:
        return {"status": "not_performed", "reason": "no strata"}
    pooled = 100 * sum(n for n, _ in strata) / sum(d for _, d in strata)
    return {
        "median_of_strata": round(statistics.median(rates), 4),
        "pooled": round(pooled, 4),
        "strata_rates": [round(r, 2) for r in rates],
        "differ": abs(statistics.median(rates) - pooled) > 0.5,
        "status": "not_comparable",
        "reason": "mediana por estrato y tasa global agrupada son estimadores distintos; el paper debe definir cuál usa",
    }


# ---------------------------------------------------------------------------
# 9. REC-04: classification metrics from per-sample rows
# ---------------------------------------------------------------------------


def classification_metrics(
    rows: list[tuple[str, str]], positive_label: str
) -> dict[str, Any]:
    """Sensitivity, specificity and accuracy overall plus per-class recall."""
    tp = sum(1 for label, pred in rows if label == positive_label and pred == positive_label)
    fn = sum(1 for label, pred in rows if label == positive_label and pred != positive_label)
    fp = sum(1 for label, pred in rows if label != positive_label and pred == positive_label)
    tn = sum(1 for label, pred in rows if label != positive_label and pred != positive_label)
    per_class: dict[str, float] = {}
    for cls in sorted({label for label, _ in rows}):
        subset = [pred for label, pred in rows if label == cls]
        per_class[cls] = round(sum(1 for pred in subset if pred == cls) / len(subset), 4) if subset else 0.0
    return {
        "sensitivity": round(tp / (tp + fn), 4) if tp + fn else None,
        "specificity": round(tn / (tn + fp), 4) if tn + fp else None,
        "accuracy": round((tp + tn) / len(rows), 4) if rows else None,
        "per_class_recall": per_class,
        "median_class_recall": round(statistics.median(list(per_class.values())), 4) if per_class else None,
        "counts": {"tp": tp, "fn": fn, "fp": fp, "tn": tn},
        "status": "consistent",
        "positive_label": positive_label,
    }


# ---------------------------------------------------------------------------
# 10. DTA-01: data object vs text figures
# ---------------------------------------------------------------------------


def compare_object_to_text(object_counts: dict[str, int], text_counts: dict[str, int]) -> dict[str, Any]:
    """Compare category counts from a parsed data object with the paper text.

    A documented filter makes the object a derived subset: report
    ``not_comparable`` instead of an error.
    """
    differences = {
        key: (object_counts.get(key, 0), text_counts.get(key, 0))
        for key in sorted(set(object_counts) | set(text_counts))
        if object_counts.get(key, 0) != text_counts.get(key, 0)
    }
    object_total = sum(object_counts.values())
    text_total = sum(text_counts.values())
    derived = object_total < text_total
    return {
        "differences": differences,
        "object_total": object_total,
        "text_total": text_total,
        "status": "not_comparable" if derived else ("confirmed_discrepancy" if differences else "consistent"),
        "reason": "el objeto tiene menos registros: puede ser un derivado filtrado" if derived else "",
    }


# ---------------------------------------------------------------------------
# 11. DTA-02: label/column order consistency
# ---------------------------------------------------------------------------


def label_order_consistency(derived: list[float], printed_labels: list[str]) -> dict[str, Any]:
    """Correlate a derived value with the printed label order and its reverse.

    A strong positive correlation with the printed order means the file follows
    that order; if a correction says the labels were reversed, the file is the
    pre-correction version. r = ±1 only proves internal consistency.
    """
    if len(derived) != len(printed_labels) or len(derived) < 3:
        return {"status": "not_performed", "reason": "not enough paired values"}
    order = list(range(len(derived)))
    printed_corr = statistics.correlation(derived, order)
    swapped_corr = statistics.correlation(derived, order[::-1])
    follows = "printed" if printed_corr >= swapped_corr else "reversed"
    return {
        "printed_r": round(printed_corr, 4),
        "swapped_r": round(swapped_corr, 4),
        "follows": follows,
        "status": "consistent" if follows == "printed" else "insufficient_information",
        "reason": "r = ±1 solo prueba consistencia interna; cuál etiqueta es verdadera lo dice la corrección.",
    }
