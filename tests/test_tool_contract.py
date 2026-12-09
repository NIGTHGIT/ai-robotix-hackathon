"""Contract tests for the extensible audit-tool layer."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tools.contract import ToolRequest, ToolResult, ToolSpec


def _spec(**overrides: object) -> ToolSpec:
    data = {
        "tool_id": "st.example",
        "name": "Example",
        "description": "Example tool.",
    }
    data.update(overrides)
    return ToolSpec(**data)


def test_tool_spec_defaults_are_conservative():
    spec = _spec()
    assert spec.category == "data"
    assert spec.deterministic is True
    assert spec.needs_ai is False
    assert spec.risk == "low"
    assert spec.cost == "trivial"
    assert spec.version == "1.0.0"


def test_tool_id_must_be_namespaced_lowercase():
    with pytest.raises(Exception):
        _spec(tool_id="Contingency")
    with pytest.raises(Exception):
        _spec(tool_id="st")
    with pytest.raises(Exception):
        _spec(tool_id="st.Contingency")


def test_invalid_category_and_risk_are_rejected():
    with pytest.raises(Exception):
        _spec(category="magic")
    with pytest.raises(Exception):
        _spec(risk="critical")


def test_request_and_result_defaults():
    request = ToolRequest(tool_id="st.example")
    assert request.parameters == {}
    assert request.claim_ids == []
    result = ToolResult(tool_id="st.example")
    assert result.status == "ok"
    assert result.execution_id is None
    assert result.ok is True
