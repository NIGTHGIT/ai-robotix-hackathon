"""Audit planning: structured plan, deterministic baseline and code validation.

The LLM may propose a plan, but this module is the authority that decides
whether it can run: every tool must exist in the registry, parameters and
evidence must be valid, dependencies must be acyclic and the estimated cost
must fit the budget.
"""

from __future__ import annotations

import hashlib
import json
import re

from pydantic import BaseModel, Field

from tools.contract import ToolRequest
from tools.executor import ToolContext, missing_evidence
from tools.registry import get, validate_request

# Rough USD estimate per declared cost class. Deterministic tools are free;
# AI tools use the existing per-token pricing at execution time.
_COST_USD = {"trivial": 0.0, "low": 0.0002, "medium": 0.002, "high": 0.02}


class PlanStep(BaseModel):
    """One tool invocation inside a plan."""

    step_id: str
    tool_id: str
    parameters: dict[str, object] = Field(default_factory=dict)
    claim_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    justification: str = ""
    expected_outcome: str = ""


class AuditPlan(BaseModel):
    """Validated audit plan for one paper."""

    plan_id: str = ""
    paper_id: str = ""
    discipline: str = "unclassified"
    study_type: str = "unclassified"
    claims_to_check: list[str] = Field(default_factory=list)
    steps: list[PlanStep] = Field(default_factory=list)
    not_applicable: list[dict[str, str]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    estimated_cost_usd: float = 0.0
    max_steps: int = 20
    max_replans: int = 1


def _stable_plan_id(paper_id: str, steps: list[PlanStep]) -> str:
    payload = f"{paper_id}|" + "|".join(f"{s.tool_id}:{sorted(s.parameters.items())}" for s in steps)
    return "PLAN-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]


def estimate_plan_cost(plan: AuditPlan) -> float:
    """Estimate USD from each tool's declared cost class."""
    total = 0.0
    for step in plan.steps:
        entry = get(step.tool_id)
        if entry is not None:
            total += _COST_USD.get(entry.spec.cost, 0.0)
    return round(total, 6)


_FREQ_N_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%?\s*\(\s*[nN]\s*=\s*(\d+)\s*\)")
_POSITIVE_HINTS = ("positive", "case", "cancer", "disease", "malignant", "abnormal", "yes", "true")
_COUNT_WORDS = ("count", "total", "pct", "percent", "%", "freq", "proportion", "share")


def _to_float(value: object) -> float | None:
    try:
        return float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def _numeric_column(rows: list[list[str]], index: int) -> list[float]:
    values: list[float] = []
    for row in rows:
        if index < len(row):
            value = _to_float(row[index])
            if value is not None:
                values.append(value)
    return values


def _positive_label(labels: list[str]) -> str:
    unique = sorted(set(labels))
    for label in unique:
        if any(hint in label.lower() for hint in _POSITIVE_HINTS):
            return label
    counts = {label: labels.count(label) for label in unique}
    return min(counts, key=counts.get) if counts else ""


def _table_step_specs(headers: list[str], rows: list[list[str]]) -> list[tuple[str, dict[str, object], str, str]]:
    """Methodology-driven tool selection from the table's own columns.

    These are selection heuristics only: the arithmetic stays in recompute.
    """
    specs: list[tuple[str, dict[str, object], str, str]] = []

    def add(tool_id: str, parameters: dict[str, object], why: str, expected: str = "") -> None:
        specs.append((tool_id, parameters, why, expected))

    add("da.table_shape", {"headers": headers, "rows": rows}, "clasificar la forma de la tabla", "shape")
    low = [header.lower() for header in headers]

    # Classification / machine-learning tables.
    label_idx = next((i for i, h in enumerate(low) if any(k in h for k in ("label", "truth", "actual", "observed", "class", "diagnosis", "gold"))), None)
    pred_idx = next((i for i, h in enumerate(low) if i != label_idx and any(k in h for k in ("pred", "called", "classified"))), None)
    if label_idx is not None and pred_idx is not None:
        pairs = [
            [row[label_idx].strip(), row[pred_idx].strip()]
            for row in rows
            if label_idx < len(row) and pred_idx < len(row) and row[label_idx].strip() and row[pred_idx].strip()
        ][:500]
        if len(pairs) >= 5:
            add(
                "st.classification_metrics",
                {"rows": pairs, "positive_label": _positive_label([pair[0] for pair in pairs])},
                "filas por muestra con etiqueta y predicción",
                "sensitivity/specificity",
            )

    # Individual values with an optional published summary.
    summary_idx = next((i for i, h in enumerate(low) if any(k in h for k in ("mean", "median", "average", "sd", "std"))), None)
    value_idx = next(
        (
            i
            for i, h in enumerate(low)
            if i != summary_idx and len(_numeric_column(rows, i)) >= 5 and not any(k in h for k in _COUNT_WORDS)
        ),
        None,
    )
    if value_idx is not None:
        parameters: dict[str, object] = {"values": _numeric_column(rows, value_idx)}
        if summary_idx is not None:
            published = _numeric_column(rows, summary_idx)
            if published:
                parameters["published"] = published[0]
        add("st.summary_stats", parameters, "valores individuales con resumen publicado opcional", "mean/median/SD")

    # Frequency with a declared denominator.
    freq_idx = next((i for i, h in enumerate(low) if any(k in h for k in ("frequency", "proportion", "share", "rate"))), None)
    den_idx = next(
        (
            i
            for i, h in enumerate(low)
            if i != freq_idx
            and (h in {"n", "people", "total", "chromosomes", "denominator", "participants"} or "chromosome" in h or h.endswith("_n"))
        ),
        None,
    )
    if freq_idx is not None and den_idx is not None:
        for row in rows[:2]:
            frequency = _to_float(row[freq_idx]) if freq_idx < len(row) else None
            denominator = _to_float(row[den_idx]) if den_idx < len(row) else None
            if frequency is not None and denominator and 0 <= frequency <= 1:
                add(
                    "st.implied_count",
                    {"frequency": frequency, "denominator": int(denominator)},
                    "frecuencia con denominador declarado",
                    "implied count",
                )

    # Stratified rates.
    event_idx = next((i for i, h in enumerate(low) if any(k in h for k in ("event", "case", "affected", "positive", "death"))), None)
    risk_idx = next(
        (i for i, h in enumerate(low) if i != event_idx and any(k in h for k in ("at_risk", "denominator", "total", "participants"))),
        None,
    )
    if event_idx is not None and risk_idx is not None:
        strata: list[list[int]] = []
        for row in rows:
            numerator = _to_float(row[event_idx]) if event_idx < len(row) else None
            denominator = _to_float(row[risk_idx]) if risk_idx < len(row) else None
            if numerator is not None and denominator and 0 <= numerator <= denominator:
                strata.append([int(numerator), int(denominator)])
        if len(strata) >= 3:
            add("st.median_stratum", {"strata": strata}, "tasas por estrato frente a tasa agrupada", "median vs pooled")

    # Entity uniqueness.
    key_idx = next(
        (
            i
            for i, h in enumerate(low)
            if any(k in h for k in ("sample", "patient", "subject", "gene", "variant", "id")) and "chromosome" not in h
        ),
        None,
    )
    if key_idx is not None and len(rows) >= 5:
        dict_rows = [
            {headers[i]: (row[i] if i < len(row) else "") for i in range(len(headers))}
            for row in rows[:500]
        ]
        add("da.unique_count", {"rows": dict_rows, "key": headers[key_idx]}, "clave de entidad para contar únicos", "unique entities")

    # Parts versus total/union.
    total_idx = next((i for i, h in enumerate(low) if any(k in h for k in ("total", "union", "combined", "overall"))), None)
    part_idxs = [
        i
        for i, h in enumerate(low)
        if i != total_idx and (h == "n" or "count" in h or h.startswith("n_") or h.endswith("_n"))
    ]
    if total_idx is not None and len(part_idxs) >= 2:
        entries: list[dict[str, object]] = []
        for row in rows[:20]:
            total = _to_float(row[total_idx]) if total_idx < len(row) else None
            parts = [_to_float(row[i]) if i < len(row) else None for i in part_idxs]
            if total is None or any(part is None for part in parts):
                continue
            entries.extend({"n": int(part), "context": headers[i], "location": ""} for part, i in zip(parts, part_idxs))
            entries.append({"n": int(total), "context": "total/union", "location": ""})
        if entries:
            add("da.denominators", {"entries": entries}, "partes frente a total: suma, subconjunto o población distinta", "relation")

    # Exactly-k versus at-least-k.
    pct_idx = next(
        (
            i
            for i, h in enumerate(low)
            if any(k in h for k in ("exactly", "at_least", "at least", "al menos", "exactamente"))
            and any(k in h for k in ("pct", "percent", "%"))
        ),
        None,
    )
    count_idx = next((i for i, h in enumerate(low) if i != pct_idx and ("count" in h or h == "n")), None)
    if pct_idx is not None and count_idx is not None:
        counts = [int(value) for value in _numeric_column(rows, count_idx)]
        published = _numeric_column(rows, pct_idx)
        digits = re.search(r"\d+", headers[pct_idx])
        if len(counts) >= 5 and published:
            add(
                "st.exactly_vs_at_least",
                {
                    "counts": counts,
                    "k": int(digits.group(0)) if digits else max(counts),
                    "published_pct": published[0],
                },
                "definición exactly/at-least del porcentaje",
                "matches",
            )
    return specs


def build_deterministic_plan(
    paper_id: str,
    *,
    tables: list[tuple[list[str], list[list[str]], str]] | None = None,
    text: str = "",
    claims: list[str] | None = None,
    evidence_ids: list[str] | None = None,
) -> AuditPlan:
    """Offline baseline plan built only from what is already available.

    It selects tools by methodology signature (columns and declared figures),
    not by paper name or discipline label. The LLM planner can extend it later,
    but never bypass :func:`validate_plan`.
    """
    steps: list[PlanStep] = []
    not_applicable: list[dict[str, str]] = []
    evidence = list(evidence_ids or [])
    seen: set[tuple[str, str]] = set()

    def add_step(tool_id: str, parameters: dict[str, object], why: str, expected: str = "") -> None:
        if len(steps) >= 20:
            return
        signature = (tool_id, json.dumps(parameters, sort_keys=True, default=str))
        if signature in seen:
            return
        seen.add(signature)
        steps.append(
            PlanStep(
                step_id=f"P{len(steps) + 1:02d}",
                tool_id=tool_id,
                parameters=parameters,
                evidence_ids=evidence,
                justification=why,
                expected_outcome=expected,
            )
        )

    for headers, rows, source in tables or []:
        for tool_id, parameters, why, expected in _table_step_specs(headers, rows):
            add_step(tool_id, parameters, f"{source}: {why}", expected)

    for match in _FREQ_N_RE.finditer(text or ""):
        frequency = float(match.group(1).replace(",", "."))
        if frequency > 1.0:
            frequency /= 100.0
        add_step(
            "st.implied_count",
            {"frequency": frequency, "denominator": int(match.group(2))},
            "Frecuencia con denominador declarado en el texto: inferir el conteo entero y su rango de redondeo.",
            "consistent | insufficient_information",
        )

    if not steps:
        not_applicable.append(
            {"tool_id": "*", "reason": "No hay tabla ni frecuencia con denominador declarado que justifique una herramienta."}
        )
    plan = AuditPlan(
        paper_id=paper_id,
        claims_to_check=list(claims or []),
        steps=steps,
        not_applicable=not_applicable,
        limitations=["Plan offline: solo propone herramientas cuyos parámetros puede demostrar."],
    )
    plan.estimated_cost_usd = estimate_plan_cost(plan)
    plan.plan_id = _stable_plan_id(paper_id, steps)
    return plan



def plan_from_proposal(raw: dict[str, object], *, paper_id: str) -> AuditPlan:
    """Sanitize an LLM proposal: unknown tools are recorded, never executed."""
    steps: list[PlanStep] = []
    not_applicable: list[dict[str, str]] = []
    for index, item in enumerate(raw.get("steps") or []):  # type: ignore[union-attr]
        if not isinstance(item, dict):
            continue
        tool_id = str(item.get("tool_id") or "")
        if get(tool_id) is None:
            not_applicable.append({"tool_id": tool_id or "(empty)", "reason": "Herramienta no registrada; no se ejecuta."})
            continue
        steps.append(
            PlanStep(
                step_id=str(item.get("step_id") or f"P{len(steps) + 1:02d}"),
                tool_id=tool_id,
                parameters=dict(item.get("parameters") or {}),
                claim_ids=[str(x) for x in item.get("claim_ids") or []],
                evidence_ids=[str(x) for x in item.get("evidence_ids") or []],
                depends_on=[str(x) for x in item.get("depends_on") or []],
                justification=str(item.get("justification") or ""),
                expected_outcome=str(item.get("expected_outcome") or ""),
            )
        )
    plan = AuditPlan(
        paper_id=paper_id,
        discipline=str(raw.get("discipline") or "unclassified"),
        study_type=str(raw.get("study_type") or "unclassified"),
        claims_to_check=[str(x) for x in raw.get("claims_to_check") or []],
        steps=steps,
        not_applicable=not_applicable,
        limitations=[str(x) for x in raw.get("limitations") or []],
        max_steps=int(raw.get("max_steps") or 20),
        max_replans=int(raw.get("max_replans") or 1),
    )
    plan.estimated_cost_usd = estimate_plan_cost(plan)
    plan.plan_id = _stable_plan_id(paper_id, steps)
    return plan


def _cycles(plan: AuditPlan) -> list[str]:
    """Return step ids involved in a dependency cycle (Kahn)."""
    step_ids = {step.step_id for step in plan.steps}
    pending = {step.step_id: {dep for dep in step.depends_on if dep in step_ids} for step in plan.steps}
    resolved: set[str] = set()
    while True:
        ready = {step_id for step_id, deps in pending.items() if deps <= resolved}
        if not ready:
            break
        resolved |= ready
        for step_id in ready:
            pending.pop(step_id, None)
    return sorted(pending)


def validate_plan(plan: AuditPlan, context: ToolContext | None = None) -> list[str]:
    """Code-level gate: return every reason the plan cannot run."""
    errors: list[str] = []
    if len(plan.steps) > plan.max_steps:
        errors.append(f"plan has {len(plan.steps)} steps > max_steps {plan.max_steps}")
    step_ids = [step.step_id for step in plan.steps]
    if len(step_ids) != len(set(step_ids)):
        errors.append("duplicate step_id in plan")
    known_steps = set(step_ids)
    for step in plan.steps:
        entry = get(step.tool_id)
        if entry is None:
            errors.append(f"{step.step_id}: unknown tool_id {step.tool_id}")
            continue
        request = ToolRequest(
            tool_id=step.tool_id,
            parameters=step.parameters,
            claim_ids=step.claim_ids,
            evidence_ids=step.evidence_ids,
        )
        errors.extend(f"{step.step_id}: {error}" for error in validate_request(request))
        if context is not None:
            errors.extend(
                f"{step.step_id}: missing evidence {token}"
                for token in missing_evidence(request, context, entry.spec.required_evidence)
            )
        for dependency in step.depends_on:
            if dependency not in known_steps:
                errors.append(f"{step.step_id}: dependency {dependency} does not exist")
            if dependency == step.step_id:
                errors.append(f"{step.step_id}: depends on itself")
    errors.extend(f"dependency cycle: {step_id}" for step_id in _cycles(plan))
    if context is not None:
        remaining = context.budget.remaining()
        if remaining is not None and estimate_plan_cost(plan) > remaining:
            errors.append(
                f"estimated cost ${estimate_plan_cost(plan):.6f} exceeds remaining budget ${remaining:.6f}"
            )
    return errors
