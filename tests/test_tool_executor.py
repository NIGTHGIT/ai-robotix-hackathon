"""Executor tests: validation, evidence, dependencies, dedupe, budget and provenance."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from models import EvidenceChunk
from tools.contract import ToolRequest, ToolResult, ToolSpec
from tools.executor import ToolBudget, ToolContext, execute
from tools.registry import clear_registry, register


@pytest.fixture(autouse=True)
def _empty_registry():
    clear_registry()
    yield
    clear_registry()


def _double(request: ToolRequest, context: object) -> ToolResult:
    value = int(request.parameters["value"])  # type: ignore[arg-type]
    return ToolResult(tool_id="st.double", status="ok", outcome="consistent", outputs={"doubled": value * 2})


def _needs_chunk(request: ToolRequest, context: object) -> ToolResult:
    return ToolResult(tool_id="ev.chunk", status="ok", outputs={"seen": list(request.evidence_ids)})


def _boom(request: ToolRequest, context: object) -> ToolResult:
    raise RuntimeError("tool exploded")


def _chunk() -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id="p::paper::p1::c0",
        paper_id="p",
        source_file="paper.pdf",
        source_type="pdf",
        page=1,
        section="Results",
        text="Literal evidence text.",
    )


def _register_double() -> None:
    register(
        ToolSpec(
            tool_id="st.double",
            name="Double",
            description="Doubles a value.",
            category="statistical",
            input_schema={
                "type": "object",
                "required": ["value"],
                "properties": {"value": {"type": "integer"}},
            },
        ),
        _double,
    )


def test_successful_execution_creates_provenance_record():
    _register_double()
    context = ToolContext(paper_id="p")
    result = execute(ToolRequest(tool_id="st.double", parameters={"value": 4}), context)
    assert result.status == "ok"
    assert result.outputs["doubled"] == 8
    assert result.execution_id
    assert len(context.execution_records) == 1
    record = context.execution_records[0]
    assert record.operation == "tool:st.double"
    assert record.parameters == {"value": 4}
    assert record.output == {"doubled": 8}


def test_invalid_parameters_never_execute():
    _register_double()
    context = ToolContext()
    result = execute(ToolRequest(tool_id="st.double", parameters={"value": "x"}), context)
    assert result.status == "invalid_parameters"
    assert context.execution_records == []


def test_missing_evidence_is_reported_not_executed():
    register(
        ToolSpec(
            tool_id="ev.chunk",
            name="Chunk tool",
            description="Needs a chunk.",
            category="evidence",
            required_evidence=["chunk_id"],
        ),
        _needs_chunk,
    )
    context = ToolContext()
    result = execute(ToolRequest(tool_id="ev.chunk"), context)
    assert result.status == "missing_evidence"

    context = ToolContext(chunks_by_id={"p::paper::p1::c0": _chunk()})
    result = execute(ToolRequest(tool_id="ev.chunk", evidence_ids=["p::paper::p1::c0"]), context)
    assert result.status == "ok"


def test_failed_dependency_blocks_execution():
    register(
        ToolSpec(
            tool_id="st.dependent",
            name="Dependent",
            description="Depends on another tool.",
            dependencies=["st.double"],
        ),
        _double,
    )
    context = ToolContext()
    result = execute(ToolRequest(tool_id="st.dependent", parameters={"value": 1}), context)
    assert result.status == "dependency_failed"


def test_identical_request_is_deduplicated():
    _register_double()
    context = ToolContext()
    request = ToolRequest(tool_id="st.double", parameters={"value": 5})
    first = execute(request, context)
    second = execute(request, context)
    assert first.model_dump() == second.model_dump()
    assert len(context.execution_records) == 1


def test_tool_exception_is_recorded_as_error():
    register(
        ToolSpec(tool_id="st.boom", name="Boom", description="Fails."),
        _boom,
    )
    result = execute(ToolRequest(tool_id="st.boom"), ToolContext())
    assert result.status == "error"
    assert "tool exploded" in result.limitations[0]


def test_budget_blocks_ai_tools_when_exceeded():
    register(
        ToolSpec(
            tool_id="ai.expensive",
            name="Expensive",
            description="Needs AI.",
            needs_ai=True,
        ),
        _double,
    )
    context = ToolContext(budget=ToolBudget(limit_usd=0.01, spent_usd=0.02))
    result = execute(ToolRequest(tool_id="ai.expensive", parameters={"value": 1}), context)
    assert result.status == "budget_exceeded"


def test_builtin_adapters_register_and_execute():
    from tools.builtin import register_all

    ids = register_all()
    assert "st.contingency" in ids
    context = ToolContext()
    result = execute(
        ToolRequest(tool_id="st.contingency", parameters={"table": [[5, 1], [1, 7]]}),
        context,
    )
    assert result.status == "ok"
    assert result.outputs["expected_below_5"] is True
    assert result.execution_id
