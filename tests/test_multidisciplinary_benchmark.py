"""Multidisciplinary selection benchmark for the deterministic planner.

Each case is a synthetic table with a different methodology signature. The
planner must select the appropriate audit tool from the columns alone (never
from a paper name), an unrelated tool must stay out, and the orchestrator must
execute every selected step successfully and reproducibly.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from orchestrator import run_plan
from planner import build_deterministic_plan, validate_plan
from tools.builtin import register_all
from tools.executor import ToolContext
from tools.registry import clear_registry

CASES = {
    "medicine": (
        ["patient_id", "events", "at_risk"],
        [["P1", "10", "100"], ["P2", "20", "100"], ["P3", "90", "200"]],
        "st.median_stratum",
        "st.classification_metrics",
    ),
    "genetics": (
        ["variant", "allele_frequency", "chromosomes"],
        [["rs1", "0.52", "166"], ["rs2", "0.16", "182"], ["rs3", "0.10", "182"], ["rs4", "0.44", "166"], ["rs5", "0.04", "166"]],
        "st.implied_count",
        "st.classification_metrics",
    ),
    "machine_learning": (
        ["sample_id", "label", "prediction"],
        [["S1", "cancer", "cancer"], ["S2", "cancer", "cancer"], ["S3", "cancer", "healthy"],
         ["S4", "healthy", "healthy"], ["S5", "healthy", "cancer"], ["S6", "healthy", "healthy"]],
        "st.classification_metrics",
        "st.median_stratum",
    ),
    "economics": (
        ["stratum", "cases", "total"],
        [["low", "10", "100"], ["mid", "20", "100"], ["high", "90", "200"]],
        "st.median_stratum",
        "st.classification_metrics",
    ),
    "social_science": (
        ["group", "n_a", "n_b", "total"],
        [["g1", "10", "15", "40"], ["g2", "5", "7", "12"]],
        "da.denominators",
        "st.classification_metrics",
    ),
    "physics": (
        ["sample_id", "value", "mean"],
        [["S1", "45", "50"], ["S2", "50", "50"], ["S3", "55", "50"], ["S4", "48", "50"], ["S5", "52", "50"], ["S6", "51", "50"]],
        "st.summary_stats",
        "st.classification_metrics",
    ),
    "engineering": (
        ["part_id", "count"],
        [["A", "1"], ["B", "2"], ["C", "3"], ["D", "4"], ["E", "5"], ["F", "6"]],
        "da.unique_count",
        "st.classification_metrics",
    ),
}


@pytest.fixture(autouse=True)
def _registry():
    clear_registry()
    register_all()
    yield
    clear_registry()


@pytest.mark.parametrize("discipline", sorted(CASES))
def test_planner_selects_tool_by_methodology_and_executes(discipline: str):
    headers, rows, expected, unrelated = CASES[discipline]
    plan = build_deterministic_plan(
        discipline,
        tables=[(headers, rows, f"data/{discipline}.csv")],
        evidence_ids=[],
    )
    selected = [step.tool_id for step in plan.steps]
    assert expected in selected, f"{discipline}: expected {expected}, got {selected}"
    assert unrelated not in selected, f"{discipline}: unrelated {unrelated} was selected"
    assert validate_plan(plan, ToolContext()) == []

    context = ToolContext()
    execution = run_plan(plan, context)
    assert execution.stop_reason == "completed"
    assert execution.failed == 0
    assert execution.executed == len(plan.steps)
    assert all(result.status == "ok" for result in execution.results)

    # Reproducibility: the same plan yields the same tool order and outputs.
    second = run_plan(plan, ToolContext())
    assert [r.tool_id for r in second.results] == [r.tool_id for r in execution.results]
    assert [r.outputs for r in second.results] == [r.outputs for r in execution.results]


def test_unknown_methodology_stays_minimal():
    plan = build_deterministic_plan(
        "unclassified",
        tables=[(["notes"], [["alpha"], ["beta"]], "data/notes.csv")],
    )
    assert [step.tool_id for step in plan.steps] == ["da.table_shape"]
