"""Uniform contract for every PaperAudit audit tool.

A tool declares what it does, what it needs, what it returns, how much it costs
and how risky it is. The LLM may propose a tool, but only a spec registered here
can be executed, and only after its parameters and evidence are validated.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

ToolCategory = Literal[
    "evidence",
    "statistical",
    "data",
    "methodology",
    "reproducibility",
    "reference",
    "domain",
]
ToolCost = Literal["trivial", "low", "medium", "high"]
ToolRisk = Literal["low", "medium", "high"]
ToolStatus = Literal[
    "ok",
    "not_applicable",
    "invalid_parameters",
    "missing_evidence",
    "dependency_failed",
    "error",
    "budget_exceeded",
]

_TOOL_ID_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")


class ToolSpec(BaseModel):
    """Declarative description of one audit capability."""

    tool_id: str = Field(description="Unique namespaced id, e.g. 'st.contingency'.")
    name: str
    description: str
    category: ToolCategory = "data"
    version: str = "1.0.0"
    input_schema: dict[str, object] = Field(default_factory=dict)
    output_schema: dict[str, object] = Field(default_factory=dict)
    required_evidence: list[str] = Field(
        default_factory=list,
        description="Evidence tokens the request must provide ('chunk_id', 'rows', 'values').",
    )
    applicability: str = ""
    limitations: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    deterministic: bool = True
    cost: ToolCost = "trivial"
    needs_ai: bool = False
    risk: ToolRisk = "low"
    validation: str = ""

    @field_validator("tool_id")
    @classmethod
    def _valid_tool_id(cls, value: str) -> str:
        if not _TOOL_ID_RE.match(value or ""):
            raise ValueError("tool_id must look like '<namespace>.<name>' in lower case")
        return value


class ToolRequest(BaseModel):
    """One validated invocation proposed by the planner or the orchestrator."""

    tool_id: str
    parameters: dict[str, object] = Field(default_factory=dict)
    claim_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class ToolResult(BaseModel):
    """Normalized outcome of one tool invocation."""

    tool_id: str
    tool_version: str = ""
    status: ToolStatus = "ok"
    outcome: str = Field(default="", description="Canonical QUANTITATIVE_OUTCOMES value when applicable.")
    outputs: dict[str, object] = Field(default_factory=dict)
    execution_id: str | None = None
    limitations: list[str] = Field(default_factory=list)
    elapsed_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "ok"
