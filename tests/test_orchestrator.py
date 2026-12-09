"""Orchestrator tests: ordering, dependencies, dedupe, budget and bounded replanning."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from orchestrator import run_plan, topological_order
from planner import AuditPlan, PlanStep
from tools.contract import ToolResult, ToolSpec
from tools.executor import ToolBudget, ToolContext
from tools.registry import clear_registry, register


def _ok(request, context):
    return ToolResult(tool_id=request.tool_id, status="ok", outputs={"ran": request.tool_id})


def _fail(request, context):
    raise RuntimeError("boom")


def _discrepancy(request, context):
    return ToolResult(tool_id=request.tool_id, status="ok", outcome="confirmed_discrepancy", outputs={})


@pytest.fixture(autouse=True)
def _registry():
    clear_registry()
    for tool_id in ("st.a", "st.b"):
        register(ToolSpec(tool_id=tool_id, name=tool_id, description="ok", category="statistical"), _ok)
    register(ToolSpec(tool_id="st.fail", name="fail", description="fails", category="statistical"), _fail)
    register(ToolSpec(tool_id="st.disc", name="disc", description="discrepancy", category="statistical"), _discrepancy)
    yield
    clear_registry()


def _plan(*steps: PlanStep, max_replans: int = 1) -> AuditPlan:
    return AuditPlan(paper_id="p", steps=list(steps), max_replans=max_replans)


def test_topological_order_respects_dependencies():
    plan = _plan(
        PlanStep(step_id="P02", tool_id="st.b", depends_on=["P01"]),
        PlanStep(step_id="P01", tool_id="st.a"),
    )
    order, error = topological_order(plan)
    assert error == ""
    assert [step.step_id for step in order] == ["P01", "P02"]


def test_execution_runs_in_dependency_order():
    context = ToolContext()
    plan = _plan(
        PlanStep(step_id="P02", tool_id="st.b", depends_on=["P01"]),
        PlanStep(step_id="P01", tool_id="st.a"),
    )
    execution = run_plan(plan, context)
    assert execution.executed == 2
    assert [record.operation for record in context.execution_records] == ["tool:st.a", "tool:st.b"]


def test_failed_dependency_skips_dependent_step():
    context = ToolContext()
    plan = _plan(
        PlanStep(step_id="P01", tool_id="st.fail"),
        PlanStep(step_id="P02", tool_id="st.b", depends_on=["P01"]),
    )
    execution = run_plan(plan, context)
    assert execution.failed == 1
    assert execution.skipped == 1
    assert execution.results[1].status == "dependency_failed"


def test_duplicate_steps_are_executed_once():
    context = ToolContext()
    plan = _plan(
        PlanStep(step_id="P01", tool_id="st.a"),
        PlanStep(step_id="P02", tool_id="st.a"),
    )
    execution = run_plan(plan, context)
    assert execution.executed == 1
    assert execution.skipped == 1


def test_replanning_is_bounded_to_max_rounds():
    context = ToolContext()
    calls: list[int] = []

    def replanner(plan: AuditPlan, execution) -> list[PlanStep]:
        calls.append(1)
        return [PlanStep(step_id=f"R{len(calls):02d}", tool_id="st.disc", parameters={"round": len(calls)})]

    plan = _plan(PlanStep(step_id="P01", tool_id="st.disc"), max_replans=1)
    execution = run_plan(plan, context, replanner=replanner)
    assert execution.replan_rounds == 1
    assert len(calls) == 1
    assert execution.executed == 2


def test_budget_stop_leaves_no_execution():
    context = ToolContext(budget=ToolBudget(limit_usd=0.01, spent_usd=0.02))
    execution = run_plan(_plan(PlanStep(step_id="P01", tool_id="st.a")), context)
    assert execution.stop_reason == "budget_exceeded"
    assert execution.results == []


def test_invalid_plan_is_not_executed():
    execution = run_plan(_plan(PlanStep(step_id="P01", tool_id="st.unknown")), ToolContext())
    assert execution.stop_reason.startswith("invalid_plan")
    assert execution.results == []


def test_builtin_tools_run_through_the_orchestrator():
    clear_registry()
    from tools.builtin import register_all

    register_all()
    plan = _plan(
        PlanStep(
            step_id="P01",
            tool_id="da.table_shape",
            parameters={"headers": ["label", "prediction"], "rows": [["a", "a"], ["b", "a"]]},
        )
    )
    context = ToolContext()
    execution = run_plan(plan, context)
    assert execution.executed == 1
    assert execution.results[0].outputs["shape"] == "per_sample"
    assert len(context.execution_records) == 1
