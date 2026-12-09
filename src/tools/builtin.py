"""Built-in tool adapters over the existing deterministic engines.

No technique is re-implemented here: every factory calls ``recompute`` (or a
future engine) and normalizes the result into ``ToolResult``.
"""

from __future__ import annotations

from typing import Any

from recompute import (
    classification_metrics,
    classify_table_shape,
    contingency,
    count_unique,
    exactly_vs_at_least,
    implied_count,
    median_stratum_vs_global,
    reconcile_denominators,
    summary_stats,
)
from tools.contract import ToolRequest, ToolResult, ToolSpec
from tools.registry import get, register

_ARRAY = {"type": "array"}
_OBJECT_ARRAY = {"type": "array", "items": {"type": "object"}}


def _ok(tool_id: str, result: dict[str, Any], limitations: list[str] | None = None) -> ToolResult:
    return ToolResult(
        tool_id=tool_id,
        status="ok",
        outcome=str(result.get("status", "") or ""),
        outputs=result,
        limitations=limitations or [],
    )


# ---------------------------------------------------------------------------
# Factories
# ---------------------------------------------------------------------------


def _contingency(request: ToolRequest, _context: object) -> ToolResult:
    params = request.parameters
    try:
        table = [[int(cell) for cell in row] for row in (params.get("table") or [])]
    except (TypeError, ValueError):
        return ToolResult(tool_id="st.contingency", status="invalid_parameters", limitations=["table must be integer rows"])
    result = contingency(
        table,
        published_p=params.get("published_p"),  # type: ignore[arg-type]
        published_test=str(params.get("published_test") or ""),
    )
    return _ok("st.contingency", result, ["Assumes independent observations; does not adjust for covariates."])


def _implied_count(request: ToolRequest, _context: object) -> ToolResult:
    params = request.parameters
    result = implied_count(
        float(params["frequency"]),  # type: ignore[arg-type]
        int(params["denominator"]),  # type: ignore[arg-type]
        int(params.get("decimals", 2)),  # type: ignore[arg-type]
    )
    return _ok("st.implied_count", result)


def _summary_stats(request: ToolRequest, _context: object) -> ToolResult:
    params = request.parameters
    values = [float(value) for value in (params.get("values") or [])]
    published = params.get("published")
    result = summary_stats(
        values,
        published=float(published) if published is not None else None,  # type: ignore[arg-type]
        censored=bool(params.get("censored", False)),
    )
    return _ok("st.summary_stats", result, ["With censored data the naive median is not Kaplan-Meier."])


def _classification_metrics(request: ToolRequest, _context: object) -> ToolResult:
    params = request.parameters
    rows = [(str(row[0]), str(row[1])) for row in (params.get("rows") or []) if len(row) >= 2]  # type: ignore[index]
    result = classification_metrics(rows, str(params["positive_label"]))  # type: ignore[arg-type]
    return _ok("st.classification_metrics", result, ["Describes the supplied rows, not the model that produced them."])


def _exactly_vs_at_least(request: ToolRequest, _context: object) -> ToolResult:
    params = request.parameters
    result = exactly_vs_at_least(
        [int(value) for value in (params.get("counts") or [])],
        int(params["k"]),  # type: ignore[arg-type]
        float(params["published_pct"]),  # type: ignore[arg-type]
    )
    return _ok("st.exactly_vs_at_least", result)


def _median_stratum(request: ToolRequest, _context: object) -> ToolResult:
    params = request.parameters
    strata = [(int(row[0]), int(row[1])) for row in (params.get("strata") or []) if len(row) >= 2]  # type: ignore[index]
    result = median_stratum_vs_global(strata)
    return _ok("st.median_stratum", result, ["Median of stratum rates and pooled rate are different estimators."])


def _unique_count(request: ToolRequest, _context: object) -> ToolResult:
    params = request.parameters
    rows = [row for row in (params.get("rows") or []) if isinstance(row, dict)]
    result = count_unique(rows, str(params["key"]))  # type: ignore[arg-type]
    return _ok("da.unique_count", result)


def _denominators(request: ToolRequest, _context: object) -> ToolResult:
    params = request.parameters
    entries = [entry for entry in (params.get("entries") or []) if isinstance(entry, dict)]
    result = reconcile_denominators(entries)  # type: ignore[arg-type]
    return _ok("da.denominators", result)


def _table_shape(request: ToolRequest, _context: object) -> ToolResult:
    params = request.parameters
    headers = [str(header) for header in (params.get("headers") or [])]
    rows = [[str(cell) for cell in row] for row in (params.get("rows") or [])]  # type: ignore[union-attr]
    shape = classify_table_shape(headers, rows)
    return ToolResult(tool_id="da.table_shape", status="ok", outcome="consistent", outputs={"shape": shape})


# ---------------------------------------------------------------------------
# Specs and registration
# ---------------------------------------------------------------------------

_SPECS: list[tuple[ToolSpec, Any]] = [
    (
        ToolSpec(
            tool_id="st.contingency",
            name="Contingency test",
            description="Chi-square, Fisher (2x2) and pooled two-proportion Z over an integer count table.",
            category="statistical",
            input_schema={
                "type": "object",
                "required": ["table"],
                "properties": {
                    "table": {"type": "array", "items": {"type": "array", "items": {"type": "integer", "minimum": 0}}},
                    "published_p": {"type": "number", "minimum": 0, "maximum": 1},
                    "published_test": {"type": "string"},
                },
            },
            applicability="2x2 or 2xN table of non-negative integer counts.",
            limitations=["Assumes independent observations; does not adjust for covariates."],
            deterministic=True,
            cost="low",
            validation="Compare with scipy chi2_contingency / fisher_exact on the same table.",
        ),
        _contingency,
    ),
    (
        ToolSpec(
            tool_id="st.implied_count",
            name="Implied count",
            description="Integer numerator and rounding-compatible range from a frequency and its denominator.",
            category="statistical",
            input_schema={
                "type": "object",
                "required": ["frequency", "denominator"],
                "properties": {
                    "frequency": {"type": "number", "minimum": 0, "maximum": 1},
                    "denominator": {"type": "integer", "minimum": 1},
                    "decimals": {"type": "integer", "minimum": 0, "maximum": 6},
                },
            },
            applicability="A frequency/proportion with a documented denominator.",
            deterministic=True,
            cost="trivial",
            validation="Check that every candidate reproduces the published rounding.",
        ),
        _implied_count,
    ),
    (
        ToolSpec(
            tool_id="st.summary_stats",
            name="Summary statistics",
            description="Mean, median and SD from listed values, with an optional published value and censoring guard.",
            category="statistical",
            input_schema={
                "type": "object",
                "required": ["values"],
                "properties": {
                    "values": {"type": "array", "items": {"type": "number"}},
                    "published": {"type": "number"},
                    "censored": {"type": "boolean"},
                },
            },
            applicability="At least one individual numeric value.",
            limitations=["Censored data: the naive median is not Kaplan-Meier."],
            deterministic=True,
            cost="trivial",
            validation="Recompute mean/median/SD independently and compare with rounding tolerance.",
        ),
        _summary_stats,
    ),
    (
        ToolSpec(
            tool_id="st.classification_metrics",
            name="Classification metrics",
            description="Sensitivity, specificity, accuracy and per-class recall from label/prediction rows.",
            category="statistical",
            input_schema={
                "type": "object",
                "required": ["rows", "positive_label"],
                "properties": {
                    "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                    "positive_label": {"type": "string"},
                },
            },
            applicability="One row per sample with a true label and a predicted label.",
            limitations=["Describes the supplied table, not the model's training or calibration."],
            deterministic=True,
            cost="trivial",
            validation="Recompute tp/fn/fp/tn from the rows.",
        ),
        _classification_metrics,
    ),
    (
        ToolSpec(
            tool_id="st.exactly_vs_at_least",
            name="Exactly-k vs at-least-k",
            description="Compare a published percentage with the exactly-k and at-least-k definitions.",
            category="statistical",
            input_schema={
                "type": "object",
                "required": ["counts", "k", "published_pct"],
                "properties": {
                    "counts": {"type": "array", "items": {"type": "integer", "minimum": 0}},
                    "k": {"type": "integer", "minimum": 0},
                    "published_pct": {"type": "number", "minimum": 0, "maximum": 100},
                },
            },
            applicability="A count distribution and a percentage whose definition is exactly/at least k.",
            deterministic=True,
            cost="trivial",
            validation="Both definitions are computed; a non-match is not_comparable, not an error.",
        ),
        _exactly_vs_at_least,
    ),
    (
        ToolSpec(
            tool_id="st.median_stratum",
            name="Median stratum vs pooled rate",
            description="Median of per-stratum rates compared with the pooled rate.",
            category="statistical",
            input_schema={
                "type": "object",
                "required": ["strata"],
                "properties": {
                    "strata": {"type": "array", "items": {"type": "array", "items": {"type": "integer", "minimum": 0}}},
                },
            },
            applicability="At least 3 strata with numerator and denominator.",
            limitations=["The two estimators differ by construction; the paper must define which one it reports."],
            deterministic=True,
            cost="trivial",
            validation="Compare with 100*sum(n)/sum(d) and the median of per-stratum rates.",
        ),
        _median_stratum,
    ),
    (
        ToolSpec(
            tool_id="da.unique_count",
            name="Unique entity count",
            description="Distinct non-empty values of a key column, excluding header/NA-like rows.",
            category="data",
            input_schema={
                "type": "object",
                "required": ["rows", "key"],
                "properties": {
                    "rows": _OBJECT_ARRAY,
                    "key": {"type": "string"},
                },
            },
            applicability="A table with an entity-like key column.",
            deterministic=True,
            cost="trivial",
            validation="Count distinct values independently and list duplicated keys.",
        ),
        _unique_count,
    ),
    (
        ToolSpec(
            tool_id="da.denominators",
            name="Denominator reconciliation",
            description="Classify several n values for the same concept (equal, sum of parts, subset, pipeline).",
            category="data",
            input_schema={
                "type": "object",
                "required": ["entries"],
                "properties": {"entries": _OBJECT_ARRAY},
            },
            applicability="Two or more sample sizes that may describe the same or nested populations.",
            deterministic=True,
            cost="trivial",
            validation="A relation must be arithmetically demonstrated; otherwise insufficient_information.",
        ),
        _denominators,
    ),
    (
        ToolSpec(
            tool_id="da.table_shape",
            name="Table shape classifier",
            description="Classify a table as per_sample, frequencies, group_counts, individual_values or unknown.",
            category="data",
            input_schema={
                "type": "object",
                "required": ["headers", "rows"],
                "properties": {
                    "headers": {"type": "array", "items": {"type": "string"}},
                    "rows": {"type": "array", "items": {"type": "array"}},
                },
            },
            applicability="Any tabular header/row set.",
            deterministic=True,
            cost="trivial",
            validation="Shape drives which dispatch rules are allowed; an unknown shape runs no table rule.",
        ),
        _table_shape,
    ),
]


def register_all() -> list[str]:
    """Register every built-in adapter once; returns the registered ids."""
    registered: list[str] = []
    for spec, factory in _SPECS:
        if get(spec.tool_id) is not None:
            registered.append(spec.tool_id)
            continue
        register(spec, factory)
        registered.append(spec.tool_id)
    return registered
