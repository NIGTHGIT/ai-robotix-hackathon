"""Audit planning: structured plan, deterministic baseline and code validation.

The LLM may propose a plan, but this module is the authority that decides
whether it can run: every tool must exist in the registry, parameters and
evidence must be valid, dependencies must be acyclic and the estimated cost
must fit the budget.
"""

from __future__ import annotations

import hashlib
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


def build_deterministic_plan(
    paper_id: str,
    *,
    tables: list[tuple[list[str], list[list[str]], str]] | None = None,
    text: str = "",
    claims: list[str] | None = None,
    evidence_ids: list[str] | None = None,
) -> AuditPlan:
    """Offline baseline plan built only from what is already available.

    This is intentionally small: it proposes tools whose parameters can be
    proven from the supplied table/text. The LLM planner can extend it later,
    but never bypass :func:`validate_plan`.
    """
    steps: list[PlanStep] = []
    not_applicable: list[dict[str, str]] = []
    evidence = list(evidence_ids or [])
    for headers, rows, source in tables or []:
        steps.append(
            PlanStep(
                step_id=f"P{len(steps) + 1:02d}",
                tool_id="da.table_shape",
                parameters={"headers": headers, "rows": rows},
                evidence_ids=evidence,
                justification=f"Tabla suministrada ({source}): clasificar su forma antes de aplicar reglas estadísticas.",
                expected_outcome="per_sample | frequencies | group_counts | individual_values | unknown",
            )
        )
    for match in _FREQ_N_RE.finditer(text or ""):
        frequency = float(match.group(1).replace(",", "."))
        if frequency > 1.0:
            frequency /= 100.0
        steps.append(
            PlanStep(
                step_id=f"P{len(steps) + 1:02d}",
                tool_id="st.implied_count",
                parameters={"frequency": frequency, "denominator": int(match.group(2))},
                evidence_ids=evidence,
                justification="Frecuencia con denominador declarado en el texto: inferir el conteo entero y su rango de redondeo.",
                expected_outcome="consistent | insufficient_information",
            )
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
