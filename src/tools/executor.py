"""Controlled execution of registered audit tools with provenance.

The executor is the only place that runs a tool. It validates the request,
checks evidence and dependencies, deduplicates identical work, enforces the
budget and records an ``ExecutionRecord`` for every successful execution.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from models import EvidenceChunk, ExecutionRecord
from tools.contract import ToolRequest, ToolResult
from tools.registry import get, validate_request
from version import ENGINE_VERSION


class ToolBudget(BaseModel):
    """Per-run USD budget shared by the orchestrated tools."""

    limit_usd: float | None = None
    spent_usd: float = 0.0

    def exceeded(self) -> bool:
        return self.limit_usd is not None and self.spent_usd > self.limit_usd

    def charge(self, amount: float) -> bool:
        self.spent_usd = round(self.spent_usd + max(0.0, float(amount)), 6)
        return not self.exceeded()

    def remaining(self) -> float | None:
        if self.limit_usd is None:
            return None
        return round(max(0.0, self.limit_usd - self.spent_usd), 6)


class ToolContext(BaseModel):
    """Everything a tool may read, plus the ledger it writes to."""

    paper_id: str = ""
    chunks_by_id: dict[str, EvidenceChunk] = Field(default_factory=dict)
    assets: dict[str, object] = Field(default_factory=dict)
    budget: ToolBudget = Field(default_factory=ToolBudget)
    execution_records: list[ExecutionRecord] = Field(default_factory=list)
    completed: dict[str, ToolResult] = Field(default_factory=dict)
    result_cache: dict[str, ToolResult] = Field(default_factory=dict)


def _evidence_fingerprint(request: ToolRequest, context: ToolContext) -> str:
    digest = hashlib.sha256()
    for evidence_id in sorted(request.evidence_ids):
        digest.update(evidence_id.encode("utf-8"))
        chunk = context.chunks_by_id.get(evidence_id)
        if chunk is not None:
            digest.update((chunk.text or "").encode("utf-8"))
    return digest.hexdigest()[:16]


def _cache_key(request: ToolRequest, version: str, fingerprint: str) -> str:
    payload = json.dumps(
        {"tool": request.tool_id, "version": version, "params": request.parameters, "evidence": fingerprint},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _missing_evidence(request: ToolRequest, context: ToolContext, required: list[str]) -> list[str]:
    missing: list[str] = []
    for token in required:
        if token == "chunk_id":
            if not any(evidence_id in context.chunks_by_id for evidence_id in request.evidence_ids):
                missing.append("chunk_id")
        elif token in {"rows", "values", "table", "entries", "counts", "headers"}:
            if not request.parameters.get(token):
                missing.append(token)
        elif token not in request.parameters and token not in request.evidence_ids:
            missing.append(token)
    return missing


def _execution_record(
    request: ToolRequest,
    result: ToolResult,
    context: ToolContext,
    input_hash: str,
) -> ExecutionRecord:
    source = next(
        (context.chunks_by_id[eid].source_file for eid in request.evidence_ids if eid in context.chunks_by_id),
        f"tool:{request.tool_id}",
    )
    canonical = json.dumps(
        {
            "file": source,
            "input": input_hash,
            "op": f"tool:{request.tool_id}",
            "params": request.parameters,
            "out": result.outputs,
        },
        sort_keys=True,
        default=str,
    )
    execution_id = "EX-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:10]
    return ExecutionRecord(
        execution_id=execution_id,
        source_file=source,
        input_hash=input_hash,
        operation=f"tool:{request.tool_id}",
        parameters=dict(request.parameters),
        output=dict(result.outputs),
        execution_timestamp=datetime.now(timezone.utc).isoformat(),
        software_version=ENGINE_VERSION,
        execution_status="success",
        limitations="; ".join(result.limitations),
    )


def execute(request: ToolRequest, context: ToolContext) -> ToolResult:
    """Validate and run one tool, returning a normalized result.

    Errors are recorded, never turned into scientific findings.
    """
    started = time.perf_counter()
    entry = get(request.tool_id)
    if entry is None:
        return ToolResult(
            tool_id=request.tool_id,
            status="invalid_parameters",
            limitations=[f"unknown tool_id: {request.tool_id}"],
        )
    spec = entry.spec
    errors = validate_request(request)
    if errors:
        return ToolResult(tool_id=spec.tool_id, tool_version=spec.version, status="invalid_parameters", limitations=errors)

    missing = _missing_evidence(request, context, spec.required_evidence)
    if missing:
        return ToolResult(
            tool_id=spec.tool_id,
            tool_version=spec.version,
            status="missing_evidence",
            limitations=[f"missing evidence: {', '.join(missing)}"],
        )

    failed_dependencies = [
        dependency
        for dependency in spec.dependencies
        if dependency not in context.completed or context.completed[dependency].status != "ok"
    ]
    if failed_dependencies:
        return ToolResult(
            tool_id=spec.tool_id,
            tool_version=spec.version,
            status="dependency_failed",
            limitations=[f"failed dependencies: {', '.join(failed_dependencies)}"],
        )

    if spec.needs_ai and context.budget.exceeded():
        return ToolResult(
            tool_id=spec.tool_id,
            tool_version=spec.version,
            status="budget_exceeded",
            limitations=["MAX_RUN_COST_USD already exceeded"],
        )

    fingerprint = _evidence_fingerprint(request, context)
    key = _cache_key(request, spec.version, fingerprint)
    cached = context.result_cache.get(key)
    if cached is not None:
        return cached.model_copy(deep=True)

    try:
        result = entry.factory(request, context)
    except Exception as exc:  # a tool failure never aborts the audit
        result = ToolResult(
            tool_id=spec.tool_id,
            tool_version=spec.version,
            status="error",
            limitations=[f"{type(exc).__name__}: {exc}"],
        )
    result.tool_id = spec.tool_id
    result.tool_version = spec.version

    cost = float(result.outputs.get("cost_usd", 0.0) or 0.0)
    if cost:
        context.budget.charge(cost)

    if result.status == "ok":
        record = _execution_record(request, result, context, fingerprint)
        context.execution_records.append(record)
        result.execution_id = record.execution_id

    result.elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
    context.result_cache[key] = result.model_copy(deep=True)
    context.completed[spec.tool_id] = result
    return result
