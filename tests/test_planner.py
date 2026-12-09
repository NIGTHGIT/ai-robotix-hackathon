"""Planner tests: deterministic baseline, proposal sanitizing and code validation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from planner import (
    AuditPlan,
    PlanStep,
    build_deterministic_plan,
    estimate_plan_cost,
    plan_from_proposal,
    validate_plan,
)
from tools.contract import ToolResult, ToolSpec
from tools.executor import ToolBudget, ToolContext
from tools.registry import clear_registry, register


def _noop(request, context):
    return ToolResult(tool_id=request.tool_id)


@pytest.fixture(autouse=True)
def _registry():
    clear_registry()
    register(ToolSpec(tool_id="da.table_shape", name="Shape", description="Shape.", category="data"), _noop)
    register(ToolSpec(tool_id="st.implied_count", name="Implied", description="Count.", category="statistical"), _noop)
    register(ToolSpec(tool_id="ev.chunk", name="Chunk", description="Chunk.", category="evidence", required_evidence=["chunk_id"]), _noop)
    register(ToolSpec(tool_id="ai.costly", name="Costly", description="AI.", needs_ai=True, cost="high"), _noop)
    yield
    clear_registry()


def _plan(*steps: PlanStep, max_steps: int = 20) -> AuditPlan:
    return AuditPlan(paper_id="p", steps=list(steps), max_steps=max_steps)


def test_deterministic_plan_selects_tools_from_tables_and_text():
    plan = build_deterministic_plan(
        "p",
        tables=[(["gene", "n"], [["TP53", "2"]], "data/t.csv")],
        text="frequency 0.50 (n=60) in cases",
    )
    assert [step.tool_id for step in plan.steps] == ["da.table_shape", "st.implied_count"]
    assert plan.steps[1].parameters == {"frequency": 0.5, "denominator": 60}
    assert validate_plan(plan, ToolContext()) == []


def test_deterministic_plan_records_not_applicable_when_nothing_matches():
    plan = build_deterministic_plan("p")
    assert plan.steps == []
    assert plan.not_applicable


def test_validate_plan_rejects_unknown_tool():
    errors = validate_plan(_plan(PlanStep(step_id="P01", tool_id="st.missing")))
    assert any("unknown tool_id" in error for error in errors)


def test_validate_plan_rejects_cycle():
    plan = _plan(
        PlanStep(step_id="P01", tool_id="da.table_shape", depends_on=["P02"]),
        PlanStep(step_id="P02", tool_id="da.table_shape", depends_on=["P01"]),
    )
    errors = validate_plan(plan)
    assert any("cycle" in error for error in errors)


def test_validate_plan_rejects_missing_evidence():
    plan = _plan(PlanStep(step_id="P01", tool_id="ev.chunk"))
    errors = validate_plan(plan, ToolContext())
    assert any("missing evidence" in error for error in errors)


def test_validate_plan_rejects_over_budget_and_step_limit():
    costly = _plan(PlanStep(step_id="P01", tool_id="ai.costly"))
    context = ToolContext(budget=ToolBudget(limit_usd=0.001))
    assert any("exceeds remaining budget" in error for error in validate_plan(costly, context))
    assert any("max_steps" in error for error in validate_plan(_plan(
        PlanStep(step_id="P01", tool_id="da.table_shape"),
        PlanStep(step_id="P02", tool_id="da.table_shape"),
        max_steps=1,
    )))


def test_proposal_is_sanitized_and_unknown_tools_are_recorded():
    plan = plan_from_proposal(
        {
            "discipline": "genetics",
            "steps": [
                {"tool_id": "da.table_shape", "parameters": {"headers": [], "rows": []}},
                {"tool_id": "st.invented", "parameters": {}},
            ],
        },
        paper_id="p",
    )
    assert [step.tool_id for step in plan.steps] == ["da.table_shape"]
    assert plan.not_applicable[0]["tool_id"] == "st.invented"
    assert plan.discipline == "genetics"


def test_cost_estimate_uses_declared_cost_class():
    plan = _plan(PlanStep(step_id="P01", tool_id="da.table_shape"), PlanStep(step_id="P02", tool_id="ai.costly"))
    assert estimate_plan_cost(plan) == pytest.approx(0.02)
