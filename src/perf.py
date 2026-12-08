"""Performance, smart extraction cache, hybrid retrieval, and centralized model config (Phase 7)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from models import EvidenceChunk

EXTRACTION_CACHE_VERSION = "2026-12-08.phase10.v1"


@dataclass(frozen=True)
class ModelTaskConfig:
    """Centralized configuration for model routing, budgets, concurrency, and retries."""

    primary_model: str = "gpt-4.1-mini"
    extraction_model: str = "gpt-4.1-mini"
    critic_model: str = "gpt-4.1-mini"
    recovery_model: str = "gpt-4.1-mini"
    temperature: float = 0.0
    top_p: float = 1.0
    seed: int = 42
    max_output_tokens: int = 16384
    concurrency: int = 5
    timeout_seconds: int = 90
    max_retries: int = 5
    rpm_limit: int = 40
    tpm_limit: int = 500000
    max_cost_per_paper_usd: float = 0.25

    @classmethod
    def from_env(cls, primary_model: str | None = None) -> "ModelTaskConfig":
        model = primary_model or os.environ.get("PAPERAUDIT_MODEL") or "gpt-4.1-mini"
        is_openai = model.startswith(("gpt-", "o1-", "o3-", "o4-"))
        default_conc = 5 if is_openai else 3
        return cls(
            primary_model=model,
            extraction_model=os.environ.get("PAPERAUDIT_EXTRACTION_MODEL") or model,
            critic_model=os.environ.get("GEMINI_CRITIC_MODEL") or model,
            recovery_model=os.environ.get("PAPERAUDIT_RECOVERY_MODEL") or model,
            concurrency=max(1, int(os.environ.get("PAPERAUDIT_CONCURRENCY", str(default_conc)))),
            max_retries=max(0, int(os.environ.get("PAPERAUDIT_MAX_RETRIES", "5"))),
            rpm_limit=int(os.environ.get("PAPERAUDIT_RPM", "40") or "0"),
            tpm_limit=int(os.environ.get("PAPERAUDIT_TPM", "500000") or "0"),
            max_cost_per_paper_usd=float(os.environ.get("PAPERAUDIT_MAX_COST_PER_PAPER", "0.25")),
        )


def file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file without loading huge files all at once."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


class ExtractionCache:
    """Persistent per-file extraction cache keyed by (file_sha256, extractor_version)."""

    def __init__(self, cache_root: Path | None = None) -> None:
        self.root = cache_root or (Path(__file__).resolve().parent.parent / "outputs" / ".cache" / "extract")
        self.hits = 0
        self.misses = 0

    def _entry_path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get_chunks(self, path: Path, paper_id: str, rel_path: str) -> tuple[list[EvidenceChunk] | None, str]:
        fhash = file_sha256(path)
        key = hashlib.sha256(f"{EXTRACTION_CACHE_VERSION}|{paper_id}|{rel_path}|{fhash}".encode("utf-8")).hexdigest()[:24]
        ep = self._entry_path(key)
        if ep.is_file():
            try:
                raw = json.loads(ep.read_text(encoding="utf-8"))
                chunks = [EvidenceChunk.model_validate(item) for item in raw.get("chunks", [])]
                self.hits += 1
                return chunks, key
            except Exception:
                ep.unlink(missing_ok=True)
        self.misses += 1
        return None, key

    def put_chunks(self, key: str, chunks: list[EvidenceChunk]) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            payload = {"version": EXTRACTION_CACHE_VERSION, "chunks": [c.model_dump() for c in chunks]}
            self._entry_path(key).write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass


def _hashed_embedding(text: str, dims: int = 128) -> list[float]:
    """Deterministic lightweight dense projection over word + 3-char n-grams (zero external dependencies)."""
    vec = [0.0] * dims
    low = (text or "").lower()
    words = re.findall(r"[a-z0-9.%/-]{2,}", low)
    for w in words:
        h = int(hashlib.md5(w.encode("utf-8")).hexdigest()[:8], 16)
        idx = h % dims
        sign = 1.0 if (h >> 8) & 1 else -1.0
        vec[idx] += sign
        if len(w) >= 4:
            for i in range(len(w) - 2):
                tri = w[i : i + 3]
                ht = int(hashlib.md5(tri.encode("utf-8")).hexdigest()[:8], 16)
                vec[ht % dims] += 0.35 * (1.0 if (ht >> 8) & 1 else -1.0)
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


class HybridRetriever:
    """Hybrid BM25 + deterministic embedding retriever with metadata filters and deduplication."""

    def __init__(self, chunks: list[EvidenceChunk]) -> None:
        self.chunks = list(chunks)
        self._embeddings: dict[str, list[float]] = {c.chunk_id: _hashed_embedding(c.text) for c in self.chunks}
        self._tokens: dict[str, set[str]] = {
            c.chunk_id: set(re.findall(r"[a-z0-9.%/-]{2,}", c.text.lower())) for c in self.chunks
        }
        self._avg_len = (sum(len(v) for v in self._tokens.values()) / max(len(self.chunks), 1)) or 1.0

    def search(
        self,
        query: str,
        *,
        top_k: int = 8,
        source_types: set[str] | None = None,
        page: int | None = None,
        section_contains: str | None = None,
        table_only: bool = False,
        figure_only: bool = False,
    ) -> list[tuple[EvidenceChunk, float]]:
        q_toks = set(re.findall(r"[a-z0-9.%/-]{2,}", (query or "").lower()))
        q_emb = _hashed_embedding(query)
        scored: list[tuple[EvidenceChunk, float]] = []

        for c in self.chunks:
            if source_types and c.source_type not in source_types:
                continue
            if page is not None and c.page != page:
                continue
            if section_contains and section_contains.lower() not in c.section.lower():
                continue
            if table_only and not (c.source_type in {"csv", "excel"} or "table" in c.text.lower()):
                continue
            if figure_only and not ("fig" in c.text.lower() or "figure" in c.source_file.lower()):
                continue

            c_toks = self._tokens.get(c.chunk_id, set())
            if q_toks and c_toks:
                overlap = len(q_toks & c_toks)
                bm25_like = overlap / (overlap + 1.2 * (0.25 + 0.75 * (len(c_toks) / self._avg_len)))
            else:
                bm25_like = 0.0
            cos = max(0.0, _cosine(q_emb, self._embeddings[c.chunk_id]))
            hybrid = round(0.65 * bm25_like + 0.35 * cos, 4)
            scored.append((c, hybrid))

        scored.sort(key=lambda item: (-item[1], item[0].chunk_id))
        # Deduplicate near-identical text chunks
        seen_hashes: set[str] = set()
        out: list[tuple[EvidenceChunk, float]] = []
        for c, sc in scored:
            th = hashlib.sha256(c.text[:400].strip().lower().encode("utf-8")).hexdigest()[:12]
            if th in seen_hashes:
                continue
            seen_hashes.add(th)
            out.append((c, sc))
            if len(out) >= top_k:
                break
        return out


@dataclass
class StageTelemetry:
    """Per-stage timing and resource telemetry for one run or paper."""

    started_at: float = field(default_factory=time.perf_counter)
    stages: dict[str, float] = field(default_factory=dict)
    llm_calls: int = 0
    provider_wait_seconds: float = 0.0
    documents_processed: int = 0
    claims_count: int = 0
    evidences_retrieved: int = 0
    cache_hits: int = 0
    cache_misses: int = 0

    def record_stage(self, name: str, seconds: float) -> None:
        self.stages[name] = round(self.stages.get(name, 0.0) + max(0.0, seconds), 4)

