"""Integration tests for the agent layer wired into the pipeline (flag-controlled)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from main import run_pipeline
from models import ReviewDossier
from validate_outputs import validate_dossier


def _make_paper(root: Path, *, pdf_text: str, with_table: bool = True) -> Path:
    import fitz

    paper = root / "paper_agent"
    paper.mkdir(parents=True)
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), pdf_text)
    doc.save(paper / "paper.pdf")
    doc.close()
    if with_table:
        (paper / "data").mkdir()
        (paper / "data" / "clinic.csv").write_text(
            "sample_id,gene\nS1,TP53\nS2,TP53\nS3,EGFR\nS4,EGFR\nS5,ALK\n",
            encoding="utf-8",
        )
    return paper


def _dossier(out: Path) -> dict:
    return json.loads((out / "paper_agent" / "dossier.json").read_text(encoding="utf-8"))


def test_agent_plan_is_off_by_default(tmp_path: Path):
    collection = tmp_path / "collection"
    _make_paper(collection, pdf_text="Frequency was 0.50 (n=60) in cases.")
    meta = run_pipeline(collection, tmp_path / "out", dry_run=True)
    dossier = _dossier(tmp_path / "out")
    assert dossier["audit_plan"] is None
    assert dossier["tool_executions"] == []
    assert meta["papers_count"] == 1


def test_agent_plan_on_attaches_plan_results_and_execution_records(tmp_path: Path):
    collection = tmp_path / "collection"
    _make_paper(collection, pdf_text="Frequency was 0.50 (n=60) in cases.")
    run_pipeline(collection, tmp_path / "out", dry_run=True, agent_plan=True)
    dossier = _dossier(tmp_path / "out")
    assert dossier["audit_plan"] is not None
    tool_ids = [step["tool_id"] for step in dossier["audit_plan"]["steps"]]
    assert "da.table_shape" in tool_ids
    assert "st.implied_count" in tool_ids
    assert dossier["tool_executions"]
    assert all(item["status"] == "ok" for item in dossier["tool_executions"])
    assert all(item["execution_id"] for item in dossier["tool_executions"])
    operations = {record["operation"] for record in dossier["data_and_code_check"]["execution_records"]}
    assert "tool:st.implied_count" in operations


def test_agent_plan_records_not_applicable_when_nothing_matches(tmp_path: Path):
    collection = tmp_path / "collection"
    _make_paper(collection, pdf_text="This paper reports its main results.", with_table=False)
    run_pipeline(collection, tmp_path / "out", dry_run=True, agent_plan=True)
    dossier = _dossier(tmp_path / "out")
    assert dossier["audit_plan"]["steps"] == []
    assert dossier["tools_not_applicable"]
    assert dossier["tool_executions"] == []


def test_validator_rejects_plan_without_execution_or_reason(tmp_path: Path):
    paper = tmp_path / "paper"
    paper.mkdir()
    dossier = ReviewDossier(
        paper_id="p",
        summary="s",
        main_claims=["c"],
        evidence_check=[],
        data_and_code_check={"verified": [], "failed": [], "could_not_run": []},
        reporting_gaps={},
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="r",
        audit_plan={"plan_id": "PLAN-1", "steps": [{"step_id": "P01", "tool_id": "da.table_shape"}]},
    )
    problems = validate_dossier(dossier, paper)
    assert any("audit_plan has steps" in problem for problem in problems)
