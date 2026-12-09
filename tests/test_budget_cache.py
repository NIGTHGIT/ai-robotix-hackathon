"""Offline tests for the LLM response cache and the per-run cost cap."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pytest

from reviewer import (
    CriticPassOutput,
    RunBudgetExceeded,
    _llm_cache_key,
    _llm_cache_read,
    _llm_cache_write,
    _openai_chat_json,
    charge_run_budget,
    classify_api_error,
    configure_run_budget,
    run_budget_spent,
)


@pytest.fixture(autouse=True)
def _reset_budget():
    configure_run_budget(None)
    yield
    configure_run_budget(None)


def test_run_budget_aborts_without_retry_and_keeps_telemetry():
    configure_run_budget(0.01)
    charge_run_budget(0.005)
    assert run_budget_spent() == pytest.approx(0.005)
    telemetry = {"retries": 0}
    with pytest.raises(RunBudgetExceeded) as exc:
        charge_run_budget(0.006, telemetry=telemetry, input_tokens=10, output_tokens=5)
    assert "MAX_RUN_COST_USD" in str(exc.value)
    assert exc.value.paper_telemetry["input_tokens"] == 10
    cause, transient = classify_api_error(exc.value)
    assert (cause, transient) == ("budget_exceeded", False)


def test_run_budget_without_limit_never_aborts():
    configure_run_budget(None)
    charge_run_budget(100.0)
    assert run_budget_spent() == pytest.approx(100.0)


def test_llm_cache_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PAPERAUDIT_LLM_CACHE", "1")
    monkeypatch.setenv("PAPERAUDIT_LLM_CACHE_DIR", str(tmp_path))
    key = _llm_cache_key("gpt-test", "prompt", CriticPassOutput, {"temperature": 0.0})
    assert _llm_cache_read(key) is None
    _llm_cache_write(key, '{"overstated_or_biased_issues": [], "extra_questions_for_authors": []}', {"model": "gpt-test"})
    cached = _llm_cache_read(key)
    assert cached is not None and cached["model"] == "gpt-test"


def test_openai_call_uses_cache_without_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PAPERAUDIT_LLM_CACHE", "1")
    monkeypatch.setenv("PAPERAUDIT_LLM_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    params = {"temperature": 0.0, "top_p": 1.0, "seed": 42, "max_tokens": 16384, "response_format": "json_object"}
    key = _llm_cache_key("gpt-test", "prompt", CriticPassOutput, params)
    _llm_cache_write(key, '{"overstated_or_biased_issues": [], "extra_questions_for_authors": []}', {"model": "gpt-test"})
    telemetry: dict[str, object] = {}
    result, in_tok, out_tok = _openai_chat_json("prompt", CriticPassOutput, "gpt-test", telemetry, 100)
    assert isinstance(result, CriticPassOutput)
    assert (in_tok, out_tok) == (0, 0)
    assert telemetry["llm_cache_hit"] == 1
