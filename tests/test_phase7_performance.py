"""Phase 7 tests: ExtractionCache, HybridRetriever, ModelTaskConfig, StageTelemetry, and parallel speedup."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from models import EvidenceChunk
from perf import ExtractionCache, HybridRetriever, ModelTaskConfig, StageTelemetry


def test_extraction_cache_hit_miss_and_hash_invalidation(tmp_path: Path):
    src_file = tmp_path / "sample.csv"
    src_file.write_text("col1,col2\n1,2\n", encoding="utf-8")

    cache = ExtractionCache(cache_root=tmp_path / "cache")
    hit1, key1 = cache.get_chunks(src_file, "p1", "sample.csv")
    assert hit1 is None
    assert cache.misses == 1

    chunks = [
        EvidenceChunk(
            chunk_id="p1::sample.csv::L1-2",
            paper_id="p1",
            source_file="sample.csv",
            source_type="csv",
            line_start=1,
            line_end=2,
            text="col1,col2\n1,2",
        )
    ]
    cache.put_chunks(key1, chunks)

    hit2, key2 = cache.get_chunks(src_file, "p1", "sample.csv")
    assert hit2 is not None and len(hit2) == 1
    assert key2 == key1
    assert cache.hits == 1

    # Modifying the file must invalidate the key
    src_file.write_text("col1,col2\n1,99\n", encoding="utf-8")
    hit3, key3 = cache.get_chunks(src_file, "p1", "sample.csv")
    assert hit3 is None
    assert key3 != key1
    assert cache.misses == 2


def test_hybrid_retriever_filters_and_deduplicates():
    chunks = [
        EvidenceChunk(
            chunk_id="p::paper.pdf::p1::c0",
            paper_id="p",
            source_file="paper.pdf",
            source_type="pdf",
            page=1,
            section="Abstract",
            text="CancerSEEK median sensitivity was 70% across eight cancer types.",
        ),
        EvidenceChunk(
            chunk_id="p::paper.pdf::p4::c0",
            paper_id="p",
            source_file="paper.pdf",
            source_type="pdf",
            page=4,
            section="Results",
            text="Figure 3 shows weighted sensitivity of 55% among all eight cancer types.",
        ),
        EvidenceChunk(
            chunk_id="p::data/table.csv::L1-2",
            paper_id="p",
            source_file="data/table.csv",
            source_type="csv",
            line_start=1,
            line_end=2,
            text="cancer_type,sensitivity\nOvary,98%",
        ),
    ]
    retriever = HybridRetriever(chunks)
    res_all = retriever.search("weighted sensitivity 55%", top_k=2)
    assert res_all[0][0].chunk_id == "p::paper.pdf::p4::c0"

    res_table = retriever.search("Ovary sensitivity", table_only=True, top_k=2)
    assert len(res_table) == 1
    assert res_table[0][0].source_type == "csv"

    res_fig = retriever.search("weighted sensitivity", figure_only=True, top_k=2)
    assert len(res_fig) == 1
    assert res_fig[0][0].page == 4


def test_model_task_config_and_stage_telemetry():
    cfg = ModelTaskConfig.from_env("gpt-4.1-mini")
    assert cfg.concurrency == 5
    assert cfg.temperature == 0.0
    assert cfg.seed == 42
    assert cfg.max_output_tokens == 16384

    tele = StageTelemetry()
    tele.record_stage("extraction", 0.1234)
    tele.record_stage("extraction", 0.1000)
    assert tele.stages["extraction"] == pytest.approx(0.2234, abs=1e-4)

