"""Fast LLM mode bounds retries and removes the optional critic request."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import reviewer
from models import DataCodeCheck, EvidenceChunk, ReportingGaps, ReviewDossier


def test_fast_mode_caps_openai_timeout_attempts_at_two(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("PAPERAUDIT_MAX_RETRIES", "5")
    monkeypatch.setattr(reviewer.time, "sleep", lambda _seconds: None)
    calls = 0

    def timeout(_request, timeout):
        nonlocal calls
        calls += 1
        assert timeout == 90
        raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(reviewer.urllib.request, "urlopen", timeout)
    telemetry: dict[str, object] = {"retries": 0, "retry_wait_seconds": 0.0, "rate_limit_429_count": 0}

    with pytest.raises(TimeoutError, match="timed out"):
        reviewer._openai_chat_json("prompt", ReviewDossier, "gpt-4.1-mini", telemetry, 1000, fast_mode=True)

    assert calls == 2
    assert telemetry["api_attempts"] == 2
    assert telemetry["retries"] == 1


def test_fast_mode_skips_the_optional_critic_request(monkeypatch: pytest.MonkeyPatch) -> None:
    result = ReviewDossier(
        paper_id="paper-x",
        summary="A concise summary.",
        main_claims=[],
        evidence_check=[],
        data_and_code_check=DataCodeCheck(),
        reporting_gaps=ReportingGaps(),
        questions_for_authors=[],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="Not enough evidence for a full assessment.",
    )
    calls: list[type] = []

    def fake_chat(_prompt, schema_cls, _model, telemetry, _estimate, fast_mode=False):
        calls.append(schema_cls)
        telemetry["api_attempts"] = 1
        return result, 100, 25

    monkeypatch.setattr(reviewer, "_openai_chat_json", fake_chat)
    chunk = EvidenceChunk(
        chunk_id="paper-x::paper.pdf::p1::c0",
        paper_id="paper-x",
        source_file="paper.pdf",
        source_type="pdf",
        page=1,
        text="The study reports a result.",
    )

    dossier, usage = reviewer.review_paper_openai_with_usage(
        "paper-x",
        [chunk],
        {
            "csv_checks": [],
            "excel_checks": [],
            "r_and_code_checks": [],
            "unreadable_or_binary": [],
            "generic_checks": [],
        },
        fast_mode=True,
    )

    assert dossier.paper_id == "paper-x"
    assert calls == [ReviewDossier]
    assert usage["api_attempts"] == 1


def test_fast_budget_keeps_the_current_valid_response_and_marks_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    from reviewer import charge_run_budget, configure_run_budget, run_budget_spent

    configure_run_budget(0.01)
    telemetry: dict[str, object] = {}
    try:
        charge_run_budget(0.02, telemetry=telemetry, keep_current_response=True)
        assert telemetry["budget_exceeded"] is True
        assert run_budget_spent() == 0.02
    finally:
        configure_run_budget(None)


def test_fast_skip_keeps_deterministic_checks_and_labels_review_unassessed() -> None:
    from main import _llm_skipped_dossier

    chunk = EvidenceChunk(
        chunk_id="paper-x::paper.pdf::p1::c0",
        paper_id="paper-x",
        source_file="paper.pdf",
        source_type="pdf",
        page=1,
        text="The study reports a result.",
    )
    assets = {
        "csv_checks": [],
        "excel_checks": [],
        "r_and_code_checks": [],
        "unreadable_or_binary": [],
        "generic_checks": [],
    }

    dossier = _llm_skipped_dossier("paper-x", [chunk], assets, "the run budget was reached")

    assert dossier.audit_status == "contingency"
    assert dossier.evidence_check[0].verdict == "Cannot be assessed"
    assert any("budget was reached" in note for note in dossier.reporting_gaps.missing_information)
