"""Glue between the extensible agent layer and the PaperAudit pipeline.

Keeps ``main.py`` thin: builds a deterministic baseline plan from what the
inspection already found, runs it with provenance and attaches the result to
the dossier. Enabled only by the caller's flag; it never changes the default
pipeline behavior.
"""

from __future__ import annotations

import os

from models import ReviewDossier
from orchestrator import run_plan
from planner import build_deterministic_plan
from tools.builtin import register_all
from tools.executor import ToolBudget, ToolContext


def run_agent_plan(
    paper_id: str,
    dossier: ReviewDossier,
    chunks: list,
    assets: dict,
) -> None:
    """Plan, execute and attach the agent results to ``dossier``.

    Execution records are appended to ``assets`` so ``finalize_dossier`` can
    ingest them (it deliberately trusts only engine-produced records).
    """
    register_all()
    tables = [
        (item.get("headers") or [], item.get("rows") or [], str(item.get("source") or ""))
        for item in assets.get("tables", [])
        if isinstance(item, dict)
    ]
    text = "\n".join(chunk.text or "" for chunk in chunks if getattr(chunk, "source_type", "") == "pdf")
    plan = build_deterministic_plan(
        paper_id,
        tables=tables,
        text=text,
        claims=[check.claim_text for check in dossier.evidence_check],
        evidence_ids=[chunk.chunk_id for chunk in chunks],
    )
    context = ToolContext(
        paper_id=paper_id,
        chunks_by_id={chunk.chunk_id: chunk for chunk in chunks},
        assets=assets,
        budget=ToolBudget(limit_usd=float(os.environ.get("MAX_RUN_COST_USD", "0.10") or 0.10)),
    )
    execution = run_plan(plan, context)
    assets.setdefault("executions", []).extend(record.model_dump() for record in context.execution_records)
    dossier.audit_plan = plan.model_dump()
    dossier.tool_executions = [result.model_dump() for result in execution.results]
    dossier.tools_not_applicable = plan.not_applicable
