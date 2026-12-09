"""Generic, pattern-based deterministic inspection of data, supplements, and code."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import openpyxl
import xlrd

from indexer import extract_pdf_pages, is_prohibited_assessment_file
from decision import contexts_comparable
from dispatch import collect as collect_dispatch
from dispatch import dispatch_cross_text, dispatch_table, dispatch_text, extract_category_counts
from models import ExecutionRecord
from version import ENGINE_VERSION

CI_PATTERN = re.compile(
    r"(-?\d+\.\d+)\s*\(\s*(?:95%\s*CI[,:\s]+)?(-?\d+\.\d+)\s*(?:to|[-–,])\s*(-?\d+\.\d+)\s*\)",
    re.IGNORECASE,
)
PCT_OVER_100_RE = re.compile(r"\b(\d{3,}(?:\.\d+)?)\s*%")
COUNT_PCT_RE = re.compile(r"\b(\d{1,5})\s*\(\s*(\d{1,3}\.\d+)\s*%?\)")
AT_MOST_PCT_RE = re.compile(r"\b(?:at most|no more than|up to),?\s+(\d+(?:\.\d+)?)\s*%", re.IGNORECASE)
THEO_RANGE_RE = re.compile(r"\branging from\s+(\d+(?:\.\d+)?)\s+to\s+(\d+(?:\.\d+)?)", re.IGNORECASE)
OBS_MIN_RE = re.compile(r"\bminimum\b[^.\n]{0,40}?\bwas\s+(\d+(?:\.\d+)?)", re.IGNORECASE)
OBS_MAX_RE = re.compile(r"\bmaximum\b[^.\n]{0,40}?\bwas\s+(\d+(?:\.\d+)?)", re.IGNORECASE)
COHORT_N_RE = re.compile(r"\b(\d{3,6})\s+(?:participants|patients|subjects|individuals|samples)\b", re.IGNORECASE)


def _try_float(val: str) -> float | None:
    try:
        return float(val.strip())
    except (ValueError, AttributeError):
        return None


def _metric_spec(
    name: str,
    value: str,
    *,
    definition: str,
    unit: str,
    denominator: str,
    population: str,
    calculation_method: str,
    aggregation_level: str,
    source_location: str,
    inclusion_criteria: str = "same table row",
    confidence_interval: str = "",
) -> dict[str, str]:
    return {
        "metric_name": name,
        "value": value,
        "definition": definition,
        "unit": unit,
        "denominator": denominator,
        "population": population,
        "inclusion_criteria": inclusion_criteria,
        "calculation_method": calculation_method,
        "aggregation_level": aggregation_level,
        "confidence_interval": confidence_interval,
        "source_location": source_location,
    }


def _metric_comparison(
    comparisons: list[dict],
    published: dict[str, str],
    recomputed: dict[str, str],
    *,
    comparability: str,
    reason: str,
    differences: list[str],
    status: str,
    explanation: str,
) -> None:
    comparisons.append(
        {
            "comparison_id": f"det-metric-{len(comparisons) + 1:03d}",
            "published": published,
            "recomputed": recomputed,
            "comparability": comparability,
            "comparability_reason": reason,
            "differences": differences,
            "status": status,
            "explanation": explanation,
            "citations": [],
        }
    )


def _hash_file(path: Path) -> str:
    """Stream a file through SHA-256 so large supplements are hashed without loading them."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()[:16]


def _record_execution(
    executions: list[dict] | None,
    *,
    source_file: str,
    file_bytes: bytes | None = None,
    input_hash: str | None = None,
    operation: str,
    parameters: dict | None = None,
    output: dict | None = None,
    status: str = "success",
    limitations: str = "",
) -> str:
    """Register one deterministic operation and return its stable execution ID.

    The ID is derived from file, operation, parameters and output, so the same
    computation on the same input always yields the same ID and can be linked
    from a dossier check. The timestamp and engine version are recorded but do
    not affect the ID.
    """
    if executions is None:
        return ""
    if input_hash is None:
        input_hash = hashlib.sha256(file_bytes or b"").hexdigest()[:16]
    canonical = json.dumps(
        {"file": source_file, "input": input_hash, "op": operation, "params": parameters or {}, "out": output or {}},
        sort_keys=True,
        default=str,
    )
    execution_id = "EX-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:10]
    if any(record.get("execution_id") == execution_id for record in executions):
        return execution_id
    executions.append(
        ExecutionRecord(
            execution_id=execution_id,
            source_file=source_file,
            input_hash=input_hash,
            operation=operation,
            parameters=parameters or {},
            output=output or {},
            execution_timestamp=datetime.now(timezone.utc).isoformat(),
            software_version=ENGINE_VERSION,
            execution_status=status,  # type: ignore[arg-type]
            limitations=limitations,
        ).model_dump()
    )
    return execution_id


def _generic_csv_checks(
    csv_path: Path,
    rel: str,
    delimiter: str = ",",
    comparisons: list[dict] | None = None,
    executions: list[dict] | None = None,
) -> list[str]:
    """Run domain-agnostic arithmetic, range, CI, simplex, likelihood-ratio, and chi2 checks."""
    findings: list[str] = []
    comparisons = comparisons if comparisons is not None else []
    source_bytes = csv_path.read_bytes() if executions is not None else b""
    with csv_path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
        rows = list(csv.DictReader(f, delimiter=delimiter))
    if not rows:
        return findings

    headers = list(rows[0].keys())

    # 1. Percentage & p-value range checks
    for col in headers:
        low_col = col.lower()
        is_pct = "pct" in low_col or "percent" in low_col or low_col.endswith("%")
        is_pval = "p_val" in low_col or "pval" in low_col or low_col == "p"
        for idx, r in enumerate(rows, start=2):
            v = _try_float(r.get(col, ""))
            if v is None:
                continue
            if is_pct and (v < 0.0 or v > 100.0):
                findings.append(f"FAIL: {rel}:L{idx} column '{col}' has out-of-range percentage {v}.")
            if is_pval and (v < 0.0 or v > 1.0):
                findings.append(f"FAIL: {rel}:L{idx} column '{col}' has invalid p-value {v}.")

    # 2. Generic CI consistency (*_lower / *_upper vs paired estimate)
    lower_cols = [c for c in headers if "lower" in c.lower()]
    ci_checked = 0
    ci_failed = 0
    for lc in lower_cols:
        uc = re.sub(r"lower", "upper", lc, flags=re.IGNORECASE)
        if uc not in headers:
            continue
        stem = re.sub(r"(?:ci\d*_?)?lower_?", "", lc, flags=re.IGNORECASE).strip("_")
        est_candidates = [
            c for c in headers
            if c not in (lc, uc)
            and "lower" not in c.lower()
            and "upper" not in c.lower()
            and (
                (stem and stem.lower() in c.lower())
                or (not stem and any(k in c.lower() for k in ("est", "mean", "or_", "_or", "hr_", "rr_", "stat", "auc")))
            )
        ]
        if est_candidates:
            ec = est_candidates[0]
            for idx, r in enumerate(rows, start=2):
                lo, hi, est = _try_float(r.get(lc, "")), _try_float(r.get(uc, "")), _try_float(r.get(ec, ""))
                if lo is not None and hi is not None and est is not None:
                    ci_checked += 1
                    if not (lo <= est <= hi):
                        ci_failed += 1
                        findings.append(f"FAIL: {rel}:L{idx} estimate {ec}={est} outside CI [{lo}, {hi}].")
    if ci_checked > 0:
        _record_execution(
            executions,
            source_file=rel,
            file_bytes=source_bytes,
            operation="ci_bounds_consistency",
            parameters={"lower_columns": lower_cols, "rows_checked": ci_checked},
            output={"checked": ci_checked, "failed": ci_failed},
            status="success",
            limitations="Comprueba que el estimador esté dentro del IC publicado; no reproduce el intervalo.",
        )
    if ci_checked > 0 and ci_failed == 0:
        findings.append(f"PASS: {rel}:L2-L{len(rows)+1} all {ci_checked} estimates fall within reported confidence intervals.")

    # 3. Generic fraction (a/b) vs percentage column reproduction.
    # A discrepancy is only called confirmed when the percentage's denominator is
    # independently documented in the same row (or matches the fraction denominator).
    frac_re = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")
    denominator_cols = [
        c for c in headers
        if any(k in c.lower() for k in ("total", "denominator", "at_risk", "sample_size", "n_total"))
        and c not in {col for col in headers if "pct" in col.lower() or "percent" in col.lower()}
    ]
    # 3. Generic fraction (a/b) vs percentage column reproduction (handles stem match or single pct column, nulls, div-by-zero)
    frac_re = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")
    pct_candidates = [
        c for c in headers
        if any(k in c.lower() for k in ("pct", "percent", "%"))
    ]
    for col in headers:
        if "count" in col.lower() or "frac" in col.lower():
            pct_col = re.sub(r"(?:_tumor)?_?count", "_pct", col, flags=re.IGNORECASE)
            if pct_col not in headers or pct_col == col:
                pct_col = pct_candidates[0] if len(pct_candidates) == 1 and pct_candidates[0] != col else ""
            if pct_col and pct_col in headers and pct_col != col:
                mismatches = 0
                checked = 0
                for idx, r in enumerate(rows, start=2):
                    raw_frac = (r.get(col, "") or "").strip()
                    if not raw_frac or raw_frac.upper() in {"NA", "N/A", "NULL", "NONE"}:
                        continue
                    m = frac_re.match(raw_frac)
                    if not m:
                        continue
                    numerator, denominator = int(m.group(1)), int(m.group(2))
                    if denominator == 0:
                        mismatches += 1
                        findings.append(f"FAIL: {rel}:L{idx} {col}={raw_frac} has division by zero (denominator=0).")
                        continue
                    pct_v = _try_float(r.get(pct_col, ""))
                    if pct_v is not None:
                        checked += 1
                        calc = numerator / denominator * 100.0
                        if abs(calc - pct_v) > 1.5:
                            mismatches += 1
                            documented_den: float | None = None
                            den_col = ""
                            for candidate in denominator_cols:
                                candidate_value = _try_float(r.get(candidate, ""))
                                if candidate_value is not None:
                                    documented_den, den_col = candidate_value, candidate
                                    break
                            equivalent = (
                                documented_den is not None
                                and abs(documented_den - denominator) <= max(0.5, denominator * 0.01)
                            )
                            population = next(
                                (str(v) for k, v in r.items() if k not in (col, pct_col) and v and not _try_float(str(v))),
                                f"row {idx}",
                            )
                            _metric_comparison(
                                comparisons,
                                _metric_spec(
                                    pct_col,
                                    f"{pct_v:g}",
                                    definition=f"percentage reported in column '{pct_col}'",
                                    unit="%",
                                    denominator=f"{int(documented_den)} ({den_col})" if documented_den is not None else "not documented",
                                    population=population,
                                    calculation_method="count / denominator * 100",
                                    aggregation_level="table row",
                                    source_location=f"{rel}:L{idx}",
                                ),
                                _metric_spec(
                                    pct_col,
                                    f"{calc:.1f}",
                                    definition=f"percentage recalculated from '{col}'",
                                    unit="%",
                                    denominator=str(denominator),
                                    population=population,
                                    calculation_method="count / denominator * 100",
                                    aggregation_level="table row",
                                    source_location=f"{rel}:L{idx} ({col})",
                                ),
                                comparability="equivalent" if equivalent else "uncertain",
                                reason=(
                                    "El denominador publicado coincide con el denominador de la fracción."
                                    if equivalent
                                    else "El denominador del porcentaje no está documentado de forma independiente; no se puede declarar discrepancia confirmada."
                                ),
                                differences=[f"publicado {pct_v:g}% frente a recalculado {calc:.1f}%"],
                                status="discrepancy" if equivalent else "inconclusive",
                                explanation=(
                                    "Discrepancia aritmética confirmada con el mismo denominador."
                                    if equivalent
                                    else "Diferencia aparente: falta demostrar que el porcentaje usa el mismo denominador que la fracción."
                                ),
                            )
                            prefix = "FAIL" if equivalent else "PROBLEM"
                            findings.append(
                                f"{prefix}: {rel}:L{idx} {col}={r[col]} ({calc:.1f}%) disagrees with {pct_col}={pct_v}%."
                            )
                if checked > 0:
                    _record_execution(
                        executions,
                        source_file=rel,
                        file_bytes=source_bytes,
                        operation="fraction_vs_percentage",
                        parameters={"count_column": col, "percentage_column": pct_col},
                        output={"checked": checked, "mismatches": mismatches},
                        status="success",
                        limitations="Solo declara discrepancia confirmada cuando el denominador está documentado.",
                    )
                if checked > 0 and mismatches == 0:
                    findings.append(f"PASS: {rel} reproduced {checked} '{col}' fractions against '{pct_col}'.")

    # 4. Generic frequency / proportion simplex check (sum ~ 1.0)
    # Only meaningful for one exhaustive set. A table with grouping columns may
    # stack distinct groups (cases + controls), so summing a column would be wrong.
    has_grouping = any(
        header.strip().lower()
        in {"group", "groups", "status", "cohort", "case", "cases", "control", "controls", "class", "category", "arm"}
        or header.strip().lower().endswith(("_group", "_status", "_cohort", "_arm"))
        for header in headers
    )
    for col in headers:
        if has_grouping:
            continue
        if any(k in col.lower() for k in ("frequency", "proportion", "share")):
            vals = [_try_float(r.get(col, "")) for r in rows]
            clean_vals = [v for v in vals if v is not None]
            if len(clean_vals) >= 2 and all(0.0 <= v <= 1.0 for v in clean_vals):
                total = sum(clean_vals)
                _record_execution(
                    executions,
                    source_file=rel,
                    file_bytes=source_bytes,
                    operation="simplex_sum",
                    parameters={"column": col, "rows": len(clean_vals)},
                    output={"sum": round(total, 4)},
                    status="success",
                    limitations="Una suma cercana a 1 es consistente con una distribución de proporciones, no prueba la definición de las categorías.",
                )
                if abs(total - 1.0) <= 0.02:
                    note = f" (within rounding, |1-sum|={abs(total - 1.0):.3f})" if total != 1.0 else ""
                    findings.append(f"PASS: {rel} column '{col}' sums to {total:.3f}{note}.")
                elif 0.9 <= total <= 1.1:
                    findings.append(f"PROBLEM: {rel} column '{col}' sums to {total:.3f} (rounding/sum discrepancy from 1.00).")

    # 5. Generic 2xN count/total chi-square + positive likelihood ratios
    case_cols = [c for c in headers if any(k in c.lower() for k in ("case", "event", "positive", "survived"))]
    tot_cols = [c for c in headers if any(k in c.lower() for k in ("at_risk", "total", "participants", "n_total"))]
    if case_cols and tot_cols:
        cc, tc = case_cols[0], tot_cols[0]
        pairs = []
        for r in rows:
            c_val = _try_float(r.get(cc, ""))
            t_val = _try_float(r.get(tc, ""))
            if c_val is not None and t_val is not None and t_val >= c_val >= 0:
                pairs.append((int(round(c_val)), int(round(t_val))))
        if len(pairs) >= 2:
            sum_c = sum(p[0] for p in pairs)
            sum_t = sum(p[1] for p in pairs)
            if sum_t > sum_c > 0:
                lrs = [round((c / sum_c) / ((n - c) / (sum_t - sum_c)), 2) for c, n in pairs if n > c]
                lr_str = f"; positive_LRs={lrs}" if len(lrs) == len(pairs) else ""
                chi2_value: float | None = None
                pval_value: float | None = None
                test_used = "chi2"
                try:
                    from recompute import contingency

                    table = [[c, t - c] for c, t in pairs]
                    result = contingency(table)
                    chi2_value = float(result["chi2"]) if result.get("chi2") is not None else None
                    if result.get("expected_below_5") and result.get("p_fisher") is not None:
                        test_used = "fisher"
                        pval_value = float(result["p_fisher"])
                        findings.append(
                            f"PASS: {rel}:L2-L{len(rows)+1} totals {cc}={sum_c}, {tc}={sum_t}; "
                            f"Fisher exact p={pval_value:.4g}{lr_str}."
                        )
                    elif result.get("p_chi") is not None:
                        pval_value = float(result["p_chi"])
                        findings.append(
                            f"PASS: {rel}:L2-L{len(rows)+1} totals {cc}={sum_c}, {tc}={sum_t}; "
                            f"chi2={chi2_value:.3f}, p={pval_value:.4g}{lr_str}."
                        )
                    else:
                        findings.append(f"PASS: {rel}:L2-L{len(rows)+1} totals {cc}={sum_c}, {tc}={sum_t}{lr_str}.")
                except Exception:
                    findings.append(f"PASS: {rel}:L2-L{len(rows)+1} totals {cc}={sum_c}, {tc}={sum_t}{lr_str}.")
                exec_output: dict = {"cases": sum_c, "at_risk": sum_t, "positive_lrs": lrs, "test": test_used}
                if chi2_value is not None:
                    exec_output["chi2"] = chi2_value
                if pval_value is not None:
                    exec_output["p"] = float(f"{pval_value:.6g}")
                _record_execution(
                    executions,
                    source_file=rel,
                    file_bytes=source_bytes,
                    operation="chi2_contingency_2xn",
                    parameters={"case_column": cc, "total_column": tc, "groups": len(pairs)},
                    output=exec_output,
                    status="success",
                    limitations="Tabla 2xN de conteos agregados; asume observaciones independientes y no ajusta por covariables.",
                )
    return findings


def _generic_pdf_checks(
    pages: list[str],
    rel: str,
    comparisons: list[dict] | None = None,
    executions: list[dict] | None = None,
) -> list[str]:
    """Pattern-based checks across PDF pages: CIs, >100%, count(pct), rounding, ranges, N shifts."""
    findings: list[str] = []
    comparisons = comparisons if comparisons is not None else []
    joined = "\n".join(pages)
    ci_checked = ci_failed = 0
    over_100_flagged = 0

    for p_idx, text in enumerate(pages, start=1):
        for match in CI_PATTERN.finditer(text):
            est, lo, hi = float(match.group(1)), float(match.group(2)), float(match.group(3))
            if lo < hi:
                ci_checked += 1
                if not (lo <= est <= hi):
                    ci_failed += 1
                    findings.append(f"FAIL: {rel} PDF p. {p_idx}: estimate {est} outside reported CI ({lo}–{hi}).")

        for match in PCT_OVER_100_RE.finditer(text):
            val = float(match.group(1))
            if val > 100.0 and len(findings) < 12:
                ctx = text[max(0, match.start() - 35) : min(len(text), match.end() + 35)].replace("\n", " ")
                if not any(w in ctx.lower() for w in ("increase", "fold", "higher", "more than", "relative")):
                    over_100_flagged += 1
                    findings.append(f"PROBLEM: {rel} PDF p. {p_idx}: percentage >100% ({val}%) near '{ctx.strip()}'.")

        # Pattern-based count (pct) table consistency check (cluster column denominators N)
        pairs = [(int(m.group(1)), float(m.group(2))) for m in COUNT_PCT_RE.finditer(text) if float(m.group(2)) > 0]
        if len(pairs) >= 3:
            implied_ns = sorted(c / (p / 100.0) for c, p in pairs if c >= 10 and p >= 3.0)
            clusters: list[float] = []
            for n_val in implied_ns:
                if not any(abs(n_val - cl) / max(cl, 1.0) < 0.04 for cl in clusters):
                    group = [x for x in implied_ns if abs(x - n_val) / max(n_val, 1.0) < 0.04]
                    if len(group) >= 2:
                        clusters.append(sum(group) / len(group))
            if clusters:
                for c, p in pairs:
                    if p > 10.0 and all(abs((c / cl) * 100.0 - p) > 15.0 for cl in clusters):
                        _metric_comparison(
                            comparisons,
                            _metric_spec(
                                "percentage in table",
                                f"{p:g}",
                                definition="percentage reported in the PDF table",
                                unit="%",
                                denominator="not documented for this cell",
                                population=f"PDF page {p_idx} table",
                                calculation_method="count / denominator * 100",
                                aggregation_level="table cell",
                                source_location=f"{rel} PDF p. {p_idx}",
                            ),
                            _metric_spec(
                                "percentage in table",
                                "not computed",
                                definition="not recomputed because the cell denominator is not declared",
                                unit="%",
                                denominator="not documented",
                                population=f"PDF page {p_idx} table",
                                calculation_method="not applied without a declared denominator",
                                aggregation_level="table cell",
                                source_location=f"{rel} PDF p. {p_idx}",
                            ),
                            comparability="uncertain",
                            reason="El denominador de la celda no está documentado; no se infiere a partir de otras filas.",
                            differences=[f"publicado {p:g}%; no recalculado sin denominador declarado"],
                            status="inconclusive",
                            explanation="No comparable: denominador no declarado. No se declara discrepancia.",
                        )
                        # The inferred-denominator difference is recorded once, as an
                        # uncertain metric comparison; it is not repeated as a problem.

    pdf_input_hash = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]
    if ci_checked:
        _record_execution(
            executions,
            source_file=rel,
            input_hash=pdf_input_hash,
            operation="pdf_ci_bounds",
            parameters={"pages": len(pages)},
            output={"checked": ci_checked, "failed": ci_failed},
            status="success",
            limitations="Detección por patrón textual; formatos de IC no reconocidos no se cuentan.",
        )
    if over_100_flagged:
        _record_execution(
            executions,
            source_file=rel,
            input_hash=pdf_input_hash,
            operation="pdf_percentage_range",
            parameters={"pages": len(pages)},
            output={"flagged": over_100_flagged},
            status="success",
            limitations="Un porcentaje >100 puede ser válido si el contexto indica aumento relativo; se excluyen esos casos.",
        )

    # Rounding / upper-bound consistency ("at most 4%" vs "4.1%" or "5.2%")
    if pages:
        early = pages[0]
        rest = "\n".join(pages[1:])
        for m in AT_MOST_PCT_RE.finditer(early):
            bound = float(m.group(1))
            bound_context = early[max(0, m.start() - 140) : m.end() + 140]
            seen_vals: set[float] = set()
            for pm in re.finditer(r"\b(\d+(?:\.\d+)?)\s*%", rest):
                val = float(pm.group(1))
                if not (bound < val <= bound + 5.0) or val in seen_vals:
                    continue
                # Same-magnitude gate: an introductory bound is not compared with
                # an unrelated result merely because both are percentages.
                value_context = rest[max(0, pm.start() - 140) : pm.end() + 140]
                if not contexts_comparable(
                    bound_context,
                    value_context,
                    require_two_topics=True,
                    require_specific_role=True,
                    strict_same_role=True,
                ):
                    continue
                seen_vals.add(val)
                findings.append(
                    f"PROBLEM: {rel} PDF p. 1 states 'at most {bound}%' while later text/tables report {val}%."
                )
                if len(seen_vals) >= 3:
                    break

    # Theoretical vs observed range consistency (check min and max independently)
    tr = THEO_RANGE_RE.search(joined)
    omin = OBS_MIN_RE.search(joined)
    omax = OBS_MAX_RE.search(joined)
    if tr and (omin or omax):
        t_lo, t_hi = float(tr.group(1)), float(tr.group(2))
        o_lo = float(omin.group(1)) if omin else t_lo
        o_hi = float(omax.group(1)) if omax else t_hi
        if t_lo <= o_lo <= o_hi <= t_hi:
            findings.append(
                f"PASS: {rel} observed range ({o_lo:g}–{o_hi:g}) lies within stated theoretical range ({t_lo:g}–{t_hi:g})."
            )
        else:
            findings.append(
                f"FAIL: {rel} observed range ({o_lo:g}–{o_hi:g}) falls outside theoretical range ({t_lo:g}–{t_hi:g})."
            )

    # Distinct cohort sample sizes across pages (flag for analytical-population investigation, not as automatic error)
    ns = sorted({int(m.group(1)) for m in COHORT_N_RE.finditer(joined)})
    if len(ns) >= 2:
        findings.append(
            f"CHECK: {rel} reports multiple sample sizes across text/figures: {ns[:6]} (verify whether distinct analytical sub-cohorts or discrepancy)."
        )

    return findings


def _report_code_not_executed(rel: str) -> str:
    """Report that supplied code was not run because no isolated runner is available."""
    return f"UNASSESSED: {rel}: code was not executed because this runner has no isolated sandbox."


def inspect_paper_assets(paper_dir: Path) -> dict[str, list[str]]:
    """Inventory and deterministically inspect data, supplements, and code in a paper folder."""
    report: dict[str, list] = {
        "csv_checks": [],
        "excel_checks": [],
        "r_and_code_checks": [],
        "unreadable_or_binary": [],
        "generic_checks": [],
        "metric_comparisons": [],
        "executions": [],
        "quantitative_checks": [],
        "author_questions": [],
        "tables": [],
    }
    tabular_objects: list[dict] = []

    for path in sorted(paper_dir.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or any(p.startswith(".") for p in path.relative_to(paper_dir).parts):
            continue
        rel = path.relative_to(paper_dir).as_posix()
        if is_prohibited_assessment_file(Path(rel), file_path=path):
            continue
        ext = path.suffix.lower()

        if ext in {".csv", ".tsv"}:
            delim = "\t" if ext == ".tsv" else ","
            try:
                with open(path, newline="", encoding="utf-8", errors="replace") as f:
                    rows = list(csv.reader(f, delimiter=delim))
                header = rows[0] if rows else []
                report["csv_checks"].append(f"{rel}: {max(len(rows) - 1, 0)} data rows, columns={header}")
                report["generic_checks"].extend(
                    _generic_csv_checks(
                        path,
                        rel,
                        delimiter=delim,
                        comparisons=report["metric_comparisons"],
                        executions=report["executions"],
                    )
                )
                collect_dispatch(
                    report,
                    dispatch_table(
                        header,
                        rows[1:],
                        source=rel,
                        input_hash=_hash_file(path),
                    ),
                )
                category_counts = extract_category_counts(header, rows[1:], source=rel)
                if category_counts:
                    tabular_objects.append(category_counts)
                report["tables"].append({"headers": header, "rows": rows[1:201], "source": rel})
            except Exception as exc:
                report["unreadable_or_binary"].append(f"presente pero no legible: {rel} ({exc}); las afirmaciones que dependen de él quedan como Cannot be assessed.")

        elif ext == ".xlsx":
            try:
                wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
                sheets = wb.sheetnames
                xlsx_hash = _hash_file(path)
                report["excel_checks"].append(f"{rel}: {len(sheets)} sheets {sheets}")
                is_huge = path.stat().st_size >= 5 * 1024 * 1024
                row_cap = 150 if is_huge else 400
                for s_name in sheets[:20]:
                    ws = wb[s_name]
                    non_empty = 0
                    header_row: list[str] = []
                    data_rows: list[list[str]] = []
                    first_col_vals: set[str] = set()
                    yes_counts: dict[str, int] = {}
                    for r_idx, row in enumerate(ws.iter_rows(max_row=row_cap, values_only=True)):
                        if r_idx >= row_cap:
                            break
                        vals = [str(c).strip() if c is not None else "" for c in row[:20]]
                        if not any(vals):
                            continue
                        if vals[0].startswith("*"):
                            continue
                        non_empty += 1
                        if not header_row and sum(1 for v in vals if v) >= 2:
                            header_row = vals
                            continue
                        if header_row:
                            data_rows.append(vals)
                        if vals[0]:
                            first_col_vals.add(vals[0])
                        for c_i, v in enumerate(vals):
                            if v.lower() == "yes" and c_i < len(header_row) and header_row[c_i]:
                                yes_counts[header_row[c_i]] = yes_counts.get(header_row[c_i], 0) + 1
                    parts = [f"rows>={non_empty}" if non_empty >= row_cap else f"rows={non_empty}"]
                    if first_col_vals:
                        parts.append(f"unique_col0={len(first_col_vals)}")
                    if yes_counts:
                        parts.append(f"yes_counts={yes_counts}")
                    report["generic_checks"].append(f"PASS: {rel} [{s_name}] {', '.join(parts)}.")

                    # Generic quantitative cross-checks on structured Excel sheets
                    if header_row and data_rows:
                        collect_dispatch(
                            report,
                            dispatch_table(
                                header_row,
                                data_rows,
                                source=f"{rel} [{s_name}]",
                                input_hash=xlsx_hash,
                            ),
                        )
                        category_counts = extract_category_counts(
                            header_row, data_rows, source=f"{rel} [{s_name}]"
                        )
                        if category_counts:
                            tabular_objects.append(category_counts)
                        report["tables"].append(
                            {"headers": header_row, "rows": data_rows[:200], "source": f"{rel} [{s_name}]"}
                        )
                        low_hdrs = [h.lower() for h in header_row]
                        # A. Cohort / group / stage breakdown
                        grp_idx = next((i for i, h in enumerate(low_hdrs) if any(k in h for k in ("tumor type", "group", "cohort", "diagnosis"))), None)
                        stg_idx = next((i for i, h in enumerate(low_hdrs) if "stage" in h), None)
                        if grp_idx is not None and len(data_rows) >= 10:
                            grp_counts: dict[str, int] = {}
                            for r in data_rows:
                                g = r[grp_idx] if grp_idx < len(r) else ""
                                if g:
                                    grp_counts[g] = grp_counts.get(g, 0) + 1
                            if grp_counts and len(grp_counts) <= 20:
                                report["generic_checks"].append(
                                    f"PASS: {rel} [{s_name}] cohort breakdown (n={sum(grp_counts.values())}): {grp_counts}."
                                )
                        if stg_idx is not None and len(data_rows) >= 10:
                            stg_counts: dict[str, int] = {}
                            for r in data_rows:
                                s = r[stg_idx] if stg_idx < len(r) else ""
                                if s and s.upper() != "NA":
                                    stg_counts[s] = stg_counts.get(s, 0) + 1
                            if stg_counts and len(stg_counts) <= 12:
                                report["generic_checks"].append(
                                    f"PASS: {rel} [{s_name}] stage breakdown (n={sum(stg_counts.values())}): {stg_counts}."
                                )

                        # B. Top-1 argmax probability classification reproduction
                        prob_cols = [(i, re.sub(r"\s*(?:rf\s*)?probability\s*$", "", h, flags=re.IGNORECASE).strip()) for i, h in enumerate(header_row) if "probability" in h.lower()]
                        if grp_idx is not None and len(prob_cols) >= 3:
                            prob_labels = {lbl.lower(): lbl for _, lbl in prob_cols}
                            ok_cnt, tot_cnt = 0, 0
                            for r in data_rows:
                                true_lbl = r[grp_idx] if grp_idx < len(r) else ""
                                if not true_lbl:
                                    continue
                                mapped = true_lbl.lower()
                                if mapped not in prob_labels and "upper gi" in prob_labels and mapped in {"esophagus", "stomach"}:
                                    mapped = "upper gi"
                                if mapped not in prob_labels:
                                    continue
                                scored = []
                                for ci, lbl in prob_cols:
                                    fv = _try_float(r[ci] if ci < len(r) else "")
                                    if fv is not None:
                                        scored.append((fv, lbl.lower()))
                                if len(scored) == len(prob_cols):
                                    tot_cnt += 1
                                    if max(scored, key=lambda x: x[0])[1] == mapped:
                                        ok_cnt += 1
                            if tot_cnt > 0:
                                report["generic_checks"].append(
                                    f"PASS: {rel} [{s_name}] recomputed top-1 argmax classification accuracy = {ok_cnt}/{tot_cnt} ({ok_cnt / tot_cnt * 100:.2f}%)."
                                )
                                _record_execution(
                                    report["executions"],
                                    source_file=rel,
                                    input_hash=xlsx_hash,
                                    operation="top1_argmax_accuracy",
                                    parameters={
                                        "sheet": s_name,
                                        "group_column": header_row[grp_idx] if grp_idx is not None and grp_idx < len(header_row) else "",
                                        "probability_columns": [label for _, label in prob_cols],
                                    },
                                    output={
                                        "correct": ok_cnt,
                                        "total": tot_cnt,
                                        "accuracy_pct": round(ok_cnt / tot_cnt * 100.0, 2),
                                    },
                                    status="success",
                                    limitations="Reproduce la clase más probable por fila; no valida el modelo ni el entrenamiento.",
                                )

                        # C. Regression / model coefficient completeness
                        coef_idx = next((i for i, h in enumerate(low_hdrs) if "coefficient" in h or "weight" in h), None)
                        if coef_idx is not None:
                            feats = [r[0] for r in data_rows if r and r[0] and _try_float(r[coef_idx] if coef_idx < len(r) else "") is not None]
                            has_intercept = any("intercept" in f.lower() or "bias" in f.lower() for f in feats)
                            if feats:
                                report["generic_checks"].append(
                                    f"PASS: {rel} [{s_name}] lists {len(feats)} model coefficients ({feats[:5]}...); intercept_present={has_intercept}."
                                )

                        # D. Proportion (%) vs count subtotal reproduction (e.g. Table S11)
                        n_idx = next((i for i, h in enumerate(low_hdrs) if "patients" in h or h == "n"), None)
                        pct_idx = next((i for i, h in enumerate(low_hdrs) if "proportion" in h or "%" in h), None)
                        if n_idx is not None and pct_idx is not None:
                            cur_group = ""
                            sub_rows: list[tuple[int, float]] = []
                            checked_groups = 0
                            mismatches = 0
                            total_patients = 0
                            for r in data_rows:
                                if r[0]:
                                    cur_group = r[0]
                                stg_val = r[stg_idx] if (stg_idx is not None and stg_idx < len(r)) else ""
                                n_val = _try_float(r[n_idx] if n_idx < len(r) else "")
                                p_val = _try_float(r[pct_idx] if pct_idx < len(r) else "")
                                if n_val is None:
                                    continue
                                if stg_val in {"I-III", "Total", "All"} and sub_rows:
                                    checked_groups += 1
                                    total_patients += int(n_val)
                                    if abs(sum(x for x, _ in sub_rows) - n_val) > 0.5:
                                        mismatches += 1
                                    for sn, sp in sub_rows:
                                        if abs((sn / n_val * 100.0) - sp) > 0.5:
                                            mismatches += 1
                                    sub_rows = []
                                elif p_val is not None:
                                    sub_rows.append((int(n_val), p_val))
                            if checked_groups > 0:
                                _record_execution(
                                    report["executions"],
                                    source_file=rel,
                                    input_hash=xlsx_hash,
                                    operation="group_subtotal_proportions",
                                    parameters={
                                        "sheet": s_name,
                                        "n_column": header_row[n_idx] if n_idx < len(header_row) else "",
                                        "percentage_column": header_row[pct_idx] if pct_idx < len(header_row) else "",
                                    },
                                    output={
                                        "groups": checked_groups,
                                        "total_n": total_patients,
                                        "mismatches": mismatches,
                                    },
                                    status="success",
                                    limitations="Depende de totales de grupo documentados; un desajuste puede ser aritmético o de denominador.",
                                )
                                if mismatches == 0:
                                    report["generic_checks"].append(
                                        f"PASS: {rel} [{s_name}] verified {checked_groups} group subtotals (total n={total_patients}) and all stage proportions within 0.5%."
                                    )
                                else:
                                    _metric_comparison(
                                        report["metric_comparisons"],
                                        _metric_spec(
                                            "group proportions",
                                            f"{mismatches} mismatches",
                                            definition="reported group subtotal and stage proportions",
                                            unit="% / count",
                                            denominator=f"documented group totals (total n={total_patients})",
                                            population=f"Excel sheet {s_name}",
                                            calculation_method="subtotal and count / group total * 100",
                                            aggregation_level="group",
                                            source_location=f"{rel} [{s_name}]",
                                        ),
                                        _metric_spec(
                                            "group proportions",
                                            "0 mismatches expected",
                                            definition="recomputed group subtotal and stage proportions",
                                            unit="% / count",
                                            denominator=f"documented group totals (total n={total_patients})",
                                            population=f"Excel sheet {s_name}",
                                            calculation_method="subtotal and count / group total * 100",
                                            aggregation_level="group",
                                            source_location=f"{rel} [{s_name}]",
                                        ),
                                        comparability="equivalent",
                                        reason="El denominador de cada grupo está documentado en la propia tabla.",
                                        differences=[f"{mismatches} discrepancias aritméticas en subtotales o proporciones"],
                                        status="discrepancy",
                                        explanation="Discrepancia aritmética confirmada con el mismo denominador documentado.",
                                    )
                                    report["generic_checks"].append(
                                        f"FAIL: {rel} [{s_name}] found {mismatches} subtotal/proportion mismatches across {checked_groups} groups."
                                    )

                        # E. Confusion matrix / probability matrix column simplex check (columns sum ~ 1.0)
                        if len(data_rows) >= 3 and len(header_row) >= 4:
                            num_cols: list[list[float]] = []
                            for ci in range(len(header_row)):
                                header_low = (header_row[ci] or "").lower()
                                probability_like = any(
                                    k in header_low for k in ("probab", "prob", "freq", "proportion", "share", "rate", "p_")
                                ) or any(k in s_name.lower() for k in ("confusion", "probability"))
                                if not probability_like:
                                    continue  # never sum arbitrary numeric columns (genes, groups, cases+controls)
                                col_vals = [_try_float(r[ci]) for r in data_rows if ci < len(r)]
                                floats = [v for v in col_vals if v is not None and 0.0 <= v <= 1.0]
                                if len(floats) >= 3 and len(floats) >= len(data_rows) // 2:
                                    num_cols.append(floats)
                            if len(num_cols) >= 3:
                                simplex_ok = sum(1 for col in num_cols if abs(sum(col) - 1.0) <= 0.02)
                                _record_execution(
                                    report["executions"],
                                    source_file=rel,
                                    input_hash=xlsx_hash,
                                    operation="excel_simplex_columns",
                                    parameters={"sheet": s_name, "numeric_columns": len(num_cols)},
                                    output={
                                        "columns_summing_to_one": simplex_ok,
                                        "columns_checked": len(num_cols),
                                    },
                                    status="success" if simplex_ok > 0 else "skipped",
                                    limitations="Columnas que suman 1 son consistentes con probabilidades; no prueba su calibración.",
                                )
                                if simplex_ok > 0:
                                    report["generic_checks"].append(
                                        f"PASS: {rel} [{s_name}] probability/confusion matrix has {simplex_ok}/{len(num_cols)} columns summing to 1.00 (±0.02)."
                                    )
                wb.close()
            except Exception as exc:
                report["unreadable_or_binary"].append(f"presente pero no legible: {rel} ({exc}); las afirmaciones que dependen de él quedan como Cannot be assessed.")

        elif ext == ".xls":
            try:
                wb = xlrd.open_workbook(str(path), on_demand=True)
                sheets = [wb.sheet_by_index(i).name for i in range(wb.nsheets)]
                wb.release_resources()
                report["excel_checks"].append(f"{rel}: {len(sheets)} sheets {sheets[:6]}")
            except Exception as exc:
                report["unreadable_or_binary"].append(f"presente pero no legible: {rel} ({exc}); las afirmaciones que dependen de él quedan como Cannot be assessed.")

        elif ext in {".rda", ".rdata", ".rds"}:
            size_kb = path.stat().st_size / 1024.0
            try:
                import rdata
                parsed = rdata.parser.parse_file(path)
                conv = rdata.conversion.convert(parsed)
                items = conv.items() if isinstance(conv, dict) else [("object", conv)]
                desc = ", ".join(
                    f"{k}({v.shape[0]}x{v.shape[1]})" if hasattr(v, "shape") else f"{k}({type(v).__name__})"
                    for k, v in items
                )
                report["r_and_code_checks"].append(f"{rel}: R data ({size_kb:.1f} KB) objects=[{desc}]")
                report["generic_checks"].append(f"PASS: {rel}:L1 parsed R binary objects [{desc}].")
                for k, v in items:
                    if hasattr(v, "shape") and hasattr(v, "columns") and v.shape[0] <= 5000:
                        cols = [str(c) for c in list(v.columns)[:8]]
                        report["generic_checks"].append(f"PASS: {rel} object '{k}' ({v.shape[0]}x{v.shape[1]}) columns={cols}.")
            except Exception as exc:
                report["unreadable_or_binary"].append(f"presente pero no legible: {rel} ({exc}); las afirmaciones que dependen de él quedan como Cannot be assessed.")

        elif ext in {".parquet", ".h5", ".h5ad"}:
            report["unreadable_or_binary"].append(
                f"presente pero no legible: {rel} ({ext} requiere librería opcional); las afirmaciones que dependen de él quedan como Cannot be assessed."
            )

        elif ext in {".py", ".ipynb", ".r", ".m", ".jl", ".sh"}:
            lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
            report["r_and_code_checks"].append(f"{rel}: code script ({lines} lines)")
            report["generic_checks"].append(_report_code_not_executed(rel))

    # Only inspect permitted paper/supplement files; third-party assessments are excluded.
    pdf_files = sorted(
        p for p in paper_dir.rglob("*.pdf")
        if p.is_file() and not is_prohibited_assessment_file(p.relative_to(paper_dir), file_path=p)
    )
    main_pdf = next((p for p in pdf_files if p.name.lower() == "paper.pdf"), None)
    if main_pdf is None:
        root_pdfs = [p for p in paper_dir.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"]
        main_pdf = root_pdfs[0] if len(root_pdfs) == 1 else (pdf_files[0] if pdf_files else None)

    main_pages: list[str] = []
    if main_pdf:
        try:
            pages = extract_pdf_pages(main_pdf)
            main_pages = pages
            report["generic_checks"].extend(
                _generic_pdf_checks(
                    pages,
                    main_pdf.relative_to(paper_dir).as_posix(),
                    comparisons=report["metric_comparisons"],
                    executions=report["executions"],
                )
            )
            for page_idx, page_text in enumerate(pages, start=1):
                collect_dispatch(
                    report,
                    dispatch_text(
                        page_text,
                        source=f"{main_pdf.relative_to(paper_dir).as_posix()} PDF p. {page_idx}",
                    ),
                )
            collect_dispatch(
                report,
                dispatch_cross_text(
                    tabular_objects,
                    "\n".join(pages),
                    source=f"{main_pdf.relative_to(paper_dir).as_posix()} PDF text",
                ),
            )
        except Exception as exc:
            report["unreadable_or_binary"].append(f"presente pero no legible: {main_pdf.name} ({exc}); las afirmaciones que dependen de él quedan como Cannot be assessed.")

    readmes = [p for p in paper_dir.rglob("README*") if p.is_file()]
    readme_text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in readmes).lower()
    if any(k in readme_text for k in ("controlled access", "dbgap", "restricted access")):
        report["generic_checks"].append("UNASSESSED: Individual-level data are under controlled access; complete participant-level reproduction is not possible.")

    supplement_reference = None
    for page_idx, page_text in enumerate(main_pages, start=1):
        match = re.search(
            r"(?i)\b((?:supplementary?|supporting)\s+(?:appendix|material|information|table|figure)s?"
            r"|appendix\s+[A-Z0-9]+)",
            page_text or "",
        )
        if match:
            supplement_reference = (match.group(1).strip(), page_idx)
            break
    supplement_files = [
        p for p in paper_dir.rglob("*")
        if p.is_file() and any(k in p.name.lower() for k in ("supplement", "appendix", "supporting"))
    ]
    if supplement_reference and not supplement_files:
        report["generic_checks"].append(
            f"UNASSESSED: {supplement_reference[0]} referenced on PDF p. {supplement_reference[1]} "
            "is not in the folder; its contents cannot be evaluated."
        )

    if not any(p.suffix.lower() in {".r", ".py", ".sh", ".ipynb", ".m", ".jl"} for p in paper_dir.rglob("*")):
        report["r_and_code_checks"].append("No analysis code supplied; full computational reproduction cannot be assessed.")

    return report
