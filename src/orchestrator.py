"""Bounded execution of an AuditPlan over the registered tools.

The orchestrator owns ordering, dependency handling, step deduplication,
budget stops and at most ``max_replans`` extra rounds. It never invents tools:
every step comes from the validated plan or from a validated replan.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Callable

from pydantic import BaseModel, Field

from planner import AuditPlan, PlanStep, validate_plan
from tools.contract import ToolRequest, ToolResult
from tools.executor import ToolContext, execute
from tools.registry import get

Replanner = Callable[[AuditPlan, "PlanExecution"], list[PlanStep]]


class PlanExecution(BaseModel):
    """Observable result of running one plan."""

    plan_id: str = ""
    paper_id: str = ""
    results: list[ToolResult] = Field(default_factory=list)
    executed: int = 0
    failed: int = 0
    skipped: int = 0
    not_applicable: int = 0
    replan_rounds: int = 0
    stop_reason: str = ""
    cost_usd: float = 0.0
    elapsed_seconds: float = 0.0


def topological_order(plan: AuditPlan) -> tuple[list[PlanStep], str]:
    """Stable dependency order, or ([], 'dependency cycle')."""
    steps = {step.step_id: step for step in plan.steps}
    indegree = {
        step.step_id: len([dep for dep in step.depends_on if dep in steps])
        for step in plan.steps
    }
    ready = sorted(step_id for step_id, degree in indegree.items() if degree == 0)
    order: list[PlanStep] = []
    while ready:
        step_id = ready.pop(0)
        order.append(steps[step_id])
        for other in plan.steps:
            if step_id in other.depends_on:
                indegree[other.step_id] -= 1
                if indegree[other.step_id] == 0:
                    ready.append(other.step_id)
                    ready.sort()
    if len(order) != len(steps):
        return [], "dependency cycle"
    return order, ""


def _step_key(step: PlanStep) -> str:
    payload = json.dumps(
        {"tool": step.tool_id, "params": step.parameters, "evidence": sorted(step.evidence_ids)},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _run_step(step: PlanStep, context: ToolContext, results: dict[str, ToolResult]) -> ToolResult:
    failed_dependencies = [
        dependency
        for dependency in step.depends_on
        if dependency not in results or results[dependency].status != "ok"
    ]
    if failed_dependencies:
        return ToolResult(
            tool_id=step.tool_id,
            status="dependency_failed",
            limitations=[f"failed dependencies: {', '.join(failed_dependencies)}"],
        )
    return execute(
        ToolRequest(
            tool_id=step.tool_id,
            parameters=step.parameters,
            claim_ids=step.claim_ids,
            evidence_ids=step.evidence_ids,
        ),
        context,
    )


def run_plan(
    plan: AuditPlan,
    context: ToolContext,
    *,
    replanner: Replanner | None = None,
    max_total_steps: int | None = None,
) -> PlanExecution:
    """Execute a validated plan, stopping on limits or budget exhaustion."""
    started = time.perf_counter()
    spent_before = context.budget.spent_usd
    execution = PlanExecution(plan_id=plan.plan_id, paper_id=plan.paper_id)

    errors = validate_plan(plan, context)
    if errors:
        execution.stop_reason = "invalid_plan: " + "; ".join(errors[:3])
        execution.elapsed_seconds = round(time.perf_counter() - started, 3)
        return execution

    order, cycle_error = topological_order(plan)
    if cycle_error:
        execution.stop_reason = cycle_error
        execution.elapsed_seconds = round(time.perf_counter() - started, 3)
        return execution

    limit = max_total_steps or plan.max_steps
    results: dict[str, ToolResult] = {}
    seen_steps: set[str] = set()

    def run_one(step: PlanStep) -> bool:
        """Execute one step; return False when the run must stop."""
        key = _step_key(step)
        if key in seen_steps:
            execution.skipped += 1
            return True
        if len(seen_steps) >= limit:
            execution.stop_reason = "max_steps"
            return False
        if context.budget.exceeded():
            execution.stop_reason = "budget_exceeded"
            return False
        seen_steps.add(key)
        result = _run_step(step, context, results)
        results[step.step_id] = result
        execution.results.append(result)
        if result.status == "ok":
            execution.executed += 1
        elif result.status == "dependency_failed":
            execution.skipped += 1
        else:
            execution.failed += 1
        if result.status == "budget_exceeded":
            execution.stop_reason = "budget_exceeded"
            return False
        return True

    for step in order:
        if not run_one(step):
            break
        last = execution.results[-1] if execution.results else None
        if (
            last is not None
            and last.outcome == "confirmed_discrepancy"
            and replanner is not None
            and execution.replan_rounds < plan.max_replans
        ):
            extra = replanner(plan, execution)
            execution.replan_rounds += 1
            known = {step.step_id for step in plan.steps}
            for extra_step in extra:
                if extra_step.step_id in known or get(extra_step.tool_id) is None:
                    continue
                known.add(extra_step.step_id)
                plan.steps.append(extra_step)
                if not run_one(extra_step):
                    break

    if not execution.stop_reason:
        execution.stop_reason = "completed"
    execution.cost_usd = round(context.budget.spent_usd - spent_before, 6)
    execution.elapsed_seconds = round(time.perf_counter() - started, 3)
    return execution
