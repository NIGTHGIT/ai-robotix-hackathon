"""Registry and parameter-validation tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tools.contract import ToolRequest, ToolResult, ToolSpec
from tools.registry import (
    clear_registry,
    discover,
    get,
    register,
    validate_request,
    validate_value,
)


def _factory(request, context):  # pragma: no cover - not executed here
    return ToolResult(tool_id=request.tool_id)


@pytest.fixture(autouse=True)
def _empty_registry():
    clear_registry()
    yield
    clear_registry()


def _spec(tool_id: str = "st.example", **overrides: object) -> ToolSpec:
    data = {
        "tool_id": tool_id,
        "name": "Example",
        "description": "Example.",
        "input_schema": {
            "type": "object",
            "required": ["value"],
            "properties": {
                "value": {"type": "integer", "minimum": 0},
                "mode": {"type": "string", "enum": ["a", "b"]},
                "rows": {"type": "array", "items": {"type": "object"}},
            },
        },
    }
    data.update(overrides)
    return ToolSpec(**data)


def test_register_get_and_discover():
    register(_spec("st.one", category="statistical"), _factory)
    register(_spec("da.two", category="data", deterministic=False), _factory)
    assert get("st.one") is not None
    assert get("missing") is None
    assert [s.tool_id for s in discover(category="statistical")] == ["st.one"]
    assert [s.tool_id for s in discover(deterministic=False)] == ["da.two"]
    assert len(discover()) == 2


def test_duplicate_tool_id_is_a_programming_error():
    register(_spec(), _factory)
    with pytest.raises(ValueError):
        register(_spec(), _factory)


def test_unknown_tool_is_rejected_before_execution():
    errors = validate_request(ToolRequest(tool_id="st.unknown"))
    assert errors and "unknown tool_id" in errors[0]


def test_parameter_schema_validation():
    register(_spec(), _factory)
    assert validate_request(ToolRequest(tool_id="st.example", parameters={"value": 3})) == []
    assert validate_request(ToolRequest(tool_id="st.example", parameters={}))
    assert validate_request(ToolRequest(tool_id="st.example", parameters={"value": "3"}))
    assert validate_request(ToolRequest(tool_id="st.example", parameters={"value": -1}))
    assert validate_request(ToolRequest(tool_id="st.example", parameters={"value": 1, "mode": "c"}))


def test_nested_array_validation():
    schema = {
        "type": "array",
        "items": {"type": "array", "items": {"type": "integer", "minimum": 0}},
    }
    assert validate_value([[1, 2], [3]], schema) == []
    errors = validate_value([[1, "x"]], schema)
    assert errors and "expected integer" in errors[0]
