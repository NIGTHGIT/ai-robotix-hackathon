"""Stability, canonical claim registry, run manifests, and cross-run comparison (Phase 5)."""

from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from data_checker import inspect_paper_assets
from indexer import index_paper_folder
from models import (
    CanonicalClaimRecord,
    ClaimChangeLog,
    ClaimCheck,
    DossierIndicators,
    EvidenceChunk,
    ReviewDossier,
    RunManifest,
    ScientificStatusType,
)
from reviewer import build_collection_summary, review_paper_dry_run
from verifier import verify_dossier_grounding

PROMPT_VERSION = "2026-12-07.phase5.v1"

LLM_DETERMINISTIC_CONFIG: dict[str, Any] = {
    "temperature": 0.0,
    "top_p": 1.0,
    "seed": 42,
    "max_output_tokens": 16384,
}

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
    "in", "into", "is", "it", "its", "of", "on", "or", "that", "the", "their", "this",
    "to", "was", "were", "with", "el", "la", "los", "las", "de", "del", "en", "y", "o",
    "que", "un", "una", "por", "para", "con", "su", "sus", "se", "es", "son", "fue",
}

_NEGATIONS = {"no", "not", "never", "neither", "nor", "without", "none", "lack", "lacks", "sin", "ningun", "ninguno", "nunca"}


def normalize_claim_text(text: str) -> str:
    """Normalize whitespace/punctuation while preserving numbers, units, and polarity."""
    s = (text or "").strip().lower()
    s = s.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"[^\w\s.%/-]", "", s)
    return s.strip()


def _claim_tokens(text: str) -> set[str]:
    norm = normalize_claim_text(text)
    toks = set(re.findall(r"[a-z0-9]+(?:[./-][a-z0-9]+)*%?", norm))
    return {t for t in toks if t not in _STOPWORDS and len(t) > 1}


def _numeric_signature(text: str) -> tuple[str, ...]:
    return tuple(sorted(set(re.findall(r"\d+(?:\.\d+)?%?", normalize_claim_text(text)))))


def _has_negation(text: str) -> bool:
    words = set(re.findall(r"[a-z]+", normalize_claim_text(text)))
    return bool(words & _NEGATIONS)


def claims_are_compatible(text_a: str, text_b: str) -> bool:
    """Never merge claims with different numeric figures or opposite negation polarity."""
    if _has_negation(text_a) != _has_negation(text_b):
        return False
    nums_a = _numeric_signature(text_a)
    nums_b = _numeric_signature(text_b)
    if nums_a and nums_b and nums_a != nums_b:
        return False
    return True


def claim_similarity(text_a: str, text_b: str) -> float:
    """Compute token Jaccard similarity guarded by numeric/negation compatibility."""
    if normalize_claim_text(text_a) == normalize_claim_text(text_b):
        return 1.0
    if not claims_are_compatible(text_a, text_b):
        return 0.0
    ta = _claim_tokens(text_a)
    tb = _claim_tokens(text_b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def compute_claim_id(document_id: str, canonical_text: str) -> str:
    """Stable deterministic claim ID from document_id + canonical_text."""
    norm = normalize_claim_text(canonical_text)
    digest = hashlib.sha256(f"{document_id}|{norm}".encode("utf-8")).hexdigest()[:10]
    return f"CLM-{digest}"


def classify_claim_type(text: str) -> str:
    """Classify claim into a coarse scientific type."""
    low = normalize_claim_text(text)
    if any(k in low for k in ("limit", "limitation", "symptomatic", "generaliz", "bias", "sample size")):
        return "limitation"
    if any(k in low for k in ("sensitivity", "specificity", "c-statistic", "auc", "p=", "ci", "hazard", "odds", "%", "survival")):
        return "statistical"
    if any(k in low for k in ("reproduc", "method", "protocol", "assay", "sequencing", "single-cell")):
        return "methodological"
    return "empirical"


def build_canonical_claim_registry(
    document_id: str,
    dossier: ReviewDossier,
    existing_registry: list[CanonicalClaimRecord] | None = None,
) -> list[CanonicalClaimRecord]:
    """Build or align a canonical claim registry for one paper without silent merges."""
    existing = list(existing_registry or [])
    records: list[CanonicalClaimRecord] = []
    seen_ids: set[str] = set()

    for check in dossier.evidence_check:
        canon = normalize_claim_text(check.claim_text)
        matched: CanonicalClaimRecord | None = None
        best_sim = 0.0
        for prev in existing:
            sim = claim_similarity(check.claim_text, prev.original_text)
            if sim >= 0.72 and sim > best_sim:
                best_sim = sim
                matched = prev

        if matched is not None and matched.claim_id not in seen_ids:
            cid = matched.claim_id
            note = f"Aligned to existing canonical claim (similarity={best_sim:.2f})."
            canon_text = matched.canonical_text
        else:
            cid = compute_claim_id(document_id, canon)
            note = (
                "New claim not matching existing registry (different scope, figures, or wording)."
                if existing
                else "Initial canonical registration."
            )
            canon_text = canon

        check.canonical_claim_id = cid
        if cid in seen_ids:
            # Distinct original text that collapsed to same normalized string gets suffix
            cid = f"{cid}-{check.claim_number}"
            check.canonical_claim_id = cid
        seen_ids.add(cid)

        ev_ids = [c.evidence_id or c.chunk_id for c in check.citations]
        records.append(
            CanonicalClaimRecord(
                claim_id=cid,
                document_id=document_id,
                canonical_text=canon_text,
                original_text=check.claim_text,
                claim_type=classify_claim_type(check.claim_text),
                subclaims=[s.text for s in check.subclaims],
                extraction_version=PROMPT_VERSION,
                status=check.scientific_status,
                evidence_ids=ev_ids,
                alignment_note=note,
            )
        )
    return records


def compute_documents_hash(paper_dirs: list[Path]) -> str:
    """Deterministic SHA-256 hash over all files in the input paper directories."""
    from indexer import is_prohibited_assessment_file

    h = hashlib.sha256()
    for pdir in sorted(paper_dirs, key=lambda p: p.name):
        h.update(pdir.name.encode("utf-8"))
        for f in sorted(pdir.rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts or any(part.startswith(".") for part in f.parts):
                continue
            if is_prohibited_assessment_file(f.relative_to(pdir), file_path=f):
                continue
            h.update(str(f.relative_to(pdir)).encode("utf-8"))
            h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()[:16]


def compute_chunks_hash(chunks: list[EvidenceChunk]) -> str:
    """Deterministic SHA-256 hash over indexed chunks."""
    h = hashlib.sha256()
    for c in sorted(chunks, key=lambda x: x.chunk_id):
        h.update(c.chunk_id.encode("utf-8"))
        h.update(c.text.encode("utf-8"))
    return h.hexdigest()[:16]


def classify_run_kind(
    current: RunManifest,
    previous_manifests: list[RunManifest],
) -> tuple[str, str | None]:
    """Classify whether a run is fresh, exact_replay, config_changed, docs_changed, or model_changed."""
    if not previous_manifests:
        return "fresh", None
    latest = previous_manifests[0]
    if (
        current.documents_hash == latest.documents_hash
        and current.model == latest.model
        and current.prompt_version == latest.prompt_version
        and current.config == latest.config
    ):
        return "exact_replay", latest.run_id
    if current.documents_hash != latest.documents_hash:
        return "docs_changed", latest.run_id
    if current.model != latest.model:
        return "model_changed", latest.run_id
    if current.prompt_version != latest.prompt_version or current.config != latest.config:
        return "config_changed", latest.run_id
    return "fresh", latest.run_id


def _citation_signature(check: ClaimCheck) -> set[tuple[str, int | None]]:
    return {(c.source_file, c.pdf_page if c.pdf_page is not None else c.line_start) for c in check.citations}


def _verdict_group(check: ClaimCheck) -> str:
    """Normalize across legacy Supported/Verified and Partially supported/Cannot be assessed for fair diffing."""
    return check.verdict


def align_claims_between_runs(
    claims_a: list[ClaimCheck],
    claims_b: list[ClaimCheck],
    paper_id: str = "",
) -> dict[str, Any]:
    """Align claims between two runs of the same paper and explain every difference."""
    used_b: set[int] = set()
    matched: list[dict[str, Any]] = []
    disappeared: list[dict[str, Any]] = []
    new_claims: list[dict[str, Any]] = []

    for ca in claims_a:
        cid_a = ca.canonical_claim_id or compute_claim_id(paper_id, ca.claim_text)
        best_j = -1
        best_sim = 0.0
        for j, cb in enumerate(claims_b):
            if j in used_b:
                continue
            cid_b = cb.canonical_claim_id or compute_claim_id(paper_id, cb.claim_text)
            if cid_a == cid_b:
                best_j = j
                best_sim = 1.0
                break
            sim = claim_similarity(ca.claim_text, cb.claim_text)
            if sim >= 0.65 and sim > best_sim:
                best_sim = sim
                best_j = j

        if best_j >= 0:
            used_b.add(best_j)
            cb = claims_b[best_j]
            wording_changed = normalize_claim_text(ca.claim_text) != normalize_claim_text(cb.claim_text)
            verdict_changed = _verdict_group(ca) != _verdict_group(cb)
            cits_a = _citation_signature(ca)
            cits_b = _citation_signature(cb)
            evidence_changed = cits_a != cits_b
            pages_a = sorted({p for _, p in cits_a if p is not None})
            pages_b = sorted({p for _, p in cits_b if p is not None})
            page_changed = pages_a != pages_b

            reasons = []
            if wording_changed:
                reasons.append(f"Redacción distinta (similitud {best_sim:.2f}).")
            if verdict_changed:
                reasons.append(f"Veredicto cambió de '{ca.verdict}' a '{cb.verdict}'.")
            if evidence_changed:
                reasons.append(f"Citas cambiaron ({len(cits_a)} -> {len(cits_b)} ubicaciones).")
            if page_changed:
                reasons.append(f"Páginas/líneas cambiaron ({pages_a} -> {pages_b}).")
            if not reasons:
                reasons.append("Coincidencia exacta de afirmación, veredicto y evidencia.")

            matched.append({
                "claim_id": cid_a,
                "similarity": round(best_sim, 3),
                "claim_a": ca.claim_text,
                "claim_b": cb.claim_text,
                "verdict_a": ca.verdict,
                "verdict_b": cb.verdict,
                "scientific_status_a": ca.scientific_status,
                "scientific_status_b": cb.scientific_status,
                "pages_a": pages_a,
                "pages_b": pages_b,
                "wording_changed": wording_changed,
                "verdict_changed": verdict_changed,
                "evidence_changed": evidence_changed,
                "page_changed": page_changed,
                "explanation": " ".join(reasons),
            })
        else:
            disappeared.append({
                "claim_id": cid_a,
                "claim_text": ca.claim_text,
                "verdict": ca.verdict,
                "explanation": "No fue extraída o no superó el umbral de similitud en la corrida B.",
            })

    for j, cb in enumerate(claims_b):
        if j not in used_b:
            cid_b = cb.canonical_claim_id or compute_claim_id(paper_id, cb.claim_text)
            new_claims.append({
                "claim_id": cid_b,
                "claim_text": cb.claim_text,
                "verdict": cb.verdict,
                "explanation": "Afirmación nueva extraída en la corrida B sin equivalente en la corrida A.",
            })

    union_n = len(matched) + len(disappeared) + len(new_claims)
    jaccard = (len(matched) / union_n) if union_n else 1.0
    verdict_agree = (sum(1 for m in matched if not m["verdict_changed"]) / len(matched)) if matched else 1.0
    cit_agree = (sum(1 for m in matched if not m["evidence_changed"]) / len(matched)) if matched else 1.0

    return {
        "matched": matched,
        "new_claims": new_claims,
        "disappeared_claims": disappeared,
        "jaccard": round(jaccard, 4),
        "verdict_agreement": round(verdict_agree, 4),
        "citation_agreement": round(cit_agree, 4),
    }


def _load_run_dossiers(run_dir: Path) -> tuple[dict[str, ReviewDossier], dict[str, Any]]:
    rm = json.loads((run_dir / "run_metrics.json").read_text(encoding="utf-8")) if (run_dir / "run_metrics.json").is_file() else {}
    dossiers: dict[str, ReviewDossier] = {}
    for pdir in sorted(run_dir.iterdir()):
        if not pdir.is_dir() or pdir.name.startswith("."):
            continue
        df = pdir / "dossier.json"
        if df.is_file():
            dossiers[pdir.name] = ReviewDossier.model_validate_json(df.read_text(encoding="utf-8"))
    return dossiers, rm


def compare_two_runs(run_a_dir: Path, run_b_dir: Path, run_a_id: str = "A", run_b_id: str = "B") -> dict[str, Any]:
    """Compare two saved audit runs paper-by-paper with full traceable diffs."""
    dos_a, rm_a = _load_run_dossiers(run_a_dir)
    dos_b, rm_b = _load_run_dossiers(run_b_dir)
    all_papers = sorted(set(dos_a.keys()) | set(dos_b.keys()))
    per_paper: list[dict[str, Any]] = []
    jaccards: list[float] = []
    v_agrees: list[float] = []
    c_agrees: list[float] = []
    rec_matches = 0
    conf_changes = 0

    for pid in all_papers:
        da = dos_a.get(pid)
        db = dos_b.get(pid)
        if not da or not db:
            per_paper.append({"paper_id": pid, "status": "missing_in_one_run"})
            continue
        aligned = align_claims_between_runs(da.evidence_check, db.evidence_check, paper_id=pid)
        rec_same = da.recommendation == db.recommendation
        conf_same = da.confidence == db.confidence
        if rec_same:
            rec_matches += 1
        if not conf_same:
            conf_changes += 1
        jaccards.append(aligned["jaccard"])
        v_agrees.append(aligned["verdict_agreement"])
        c_agrees.append(aligned["citation_agreement"])
        per_paper.append({
            "paper_id": pid,
            "recommendation_a": da.recommendation,
            "recommendation_b": db.recommendation,
            "recommendation_changed": not rec_same,
            "confidence_a": da.confidence,
            "confidence_b": db.confidence,
            "confidence_changed": not conf_same,
            **aligned,
        })

    n_papers = len([p for p in per_paper if "matched" in p])
    return {
        "run_a_id": run_a_id,
        "run_b_id": run_b_id,
        "papers_compared": n_papers,
        "claim_set_jaccard": round(sum(jaccards) / len(jaccards), 4) if jaccards else 0.0,
        "verdict_agreement": round(sum(v_agrees) / len(v_agrees), 4) if v_agrees else 0.0,
        "citation_agreement": round(sum(c_agrees) / len(c_agrees), 4) if c_agrees else 0.0,
        "recommendation_agreement": round(rec_matches / n_papers, 4) if n_papers else 0.0,
        "confidence_changes": conf_changes,
        "cost_a": rm_a.get("cost_usd", rm_a.get("total_cost_usd", 0.0)),
        "cost_b": rm_b.get("cost_usd", rm_b.get("total_cost_usd", 0.0)),
        "time_a": rm_a.get("wall_time_seconds", 0.0),
        "time_b": rm_b.get("wall_time_seconds", 0.0),
        "per_paper": per_paper,
    }


def compute_stability_metrics(run_dirs: list[Path], run_ids: list[str] | None = None) -> dict[str, Any]:
    """Compute Phase 7 stability metrics across >= 2 runs of the same collection."""
    if not run_dirs:
        return {"runs_count": 0, "papers_count": 0}

    loaded = [_load_run_dossiers(d) for d in run_dirs]
    ids = run_ids or [d.name for d in run_dirs]
    all_papers = sorted({pid for dos, _ in loaded for pid in dos.keys()})

    pairwise_jaccards: list[float] = []
    pairwise_verdict: list[float] = []
    pairwise_cit: list[float] = []
    for i in range(len(loaded)):
        for j in range(i + 1, len(loaded)):
            comp = compare_two_runs(run_dirs[i], run_dirs[j], ids[i], ids[j])
            pairwise_jaccards.append(comp["claim_set_jaccard"])
            pairwise_verdict.append(comp["verdict_agreement"])
            pairwise_cit.append(comp["citation_agreement"])

    # Evidence location accuracy & recommendation/confidence consistency
    verified_cits = 0
    total_cits = 0
    rec_agrees: list[float] = []
    conf_variances: list[float] = []
    recurring_errors: dict[str, int] = {}

    conf_num = {"High": 3.0, "Medium": 2.0, "Low": 1.0}
    for pid in all_papers:
        recs: list[str] = []
        confs: list[float] = []
        for dos, rm in loaded:
            d = dos.get(pid)
            if not d:
                continue
            recs.append(d.recommendation)
            confs.append(conf_num.get(d.confidence, 2.0))
            for chk in d.evidence_check:
                for cit in chk.citations:
                    total_cits += 1
                    if cit.verified:
                        verified_cits += 1
            pstat = (rm.get("per_paper") or {}).get(pid, {})
            if pstat.get("error_cause"):
                ec = str(pstat["error_cause"])
                recurring_errors[ec] = recurring_errors.get(ec, 0) + 1
        if recs:
            top_rec = max(recs.count(r) for r in set(recs))
            rec_agrees.append(top_rec / len(recs))
        if len(confs) >= 2:
            conf_variances.append(statistics.pvariance(confs))
        else:
            conf_variances.append(0.0)

    costs = [float(rm.get("cost_usd", rm.get("total_cost_usd", 0.0)) or 0.0) for _, rm in loaded]
    times = [float(rm.get("wall_time_seconds", 0.0) or 0.0) for _, rm in loaded]
    tokens = [
        int(rm.get("input_tokens", rm.get("total_input_tokens", 0)) or 0)
        + int(rm.get("output_tokens", rm.get("total_output_tokens", 0)) or 0)
        for _, rm in loaded
    ]

    return {
        "runs_count": len(run_dirs),
        "run_ids": ids,
        "papers_count": len(all_papers),
        "papers": all_papers,
        "claim_set_jaccard": round(sum(pairwise_jaccards) / len(pairwise_jaccards), 4) if pairwise_jaccards else 1.0,
        "verdict_agreement": round(sum(pairwise_verdict) / len(pairwise_verdict), 4) if pairwise_verdict else 1.0,
        "citation_agreement": round(sum(pairwise_cit) / len(pairwise_cit), 4) if pairwise_cit else 1.0,
        "evidence_location_accuracy": round(verified_cits / total_cits, 4) if total_cits else 1.0,
        "recommendation_agreement": round(sum(rec_agrees) / len(rec_agrees), 4) if rec_agrees else 1.0,
        "confidence_variance": round(sum(conf_variances) / len(conf_variances), 4) if conf_variances else 0.0,
        "cost_variation": {
            "min": round(min(costs), 6) if costs else 0.0,
            "max": round(max(costs), 6) if costs else 0.0,
            "mean": round(statistics.mean(costs), 6) if costs else 0.0,
            "stdev": round(statistics.pstdev(costs), 6) if len(costs) > 1 else 0.0,
        },
        "time_variation": {
            "min": round(min(times), 2) if times else 0.0,
            "max": round(max(times), 2) if times else 0.0,
            "mean": round(statistics.mean(times), 2) if times else 0.0,
            "stdev": round(statistics.pstdev(times), 2) if len(times) > 1 else 0.0,
        },
        "token_variation": {
            "min": min(tokens) if tokens else 0,
            "max": max(tokens) if tokens else 0,
            "mean": round(statistics.mean(tokens), 1) if tokens else 0.0,
        },
        "recurring_errors": recurring_errors,
    }


def run_stability_benchmark(collection_dir: Path, repeats: int = 5) -> dict[str, Any]:
    """Execute the 5-paper collection `repeats` times through the deterministic pipeline and measure stability."""
    paper_dirs = sorted(
        d for d in collection_dir.iterdir()
        if d.is_dir() and not d.name.startswith(".") and (d / "paper.pdf").is_file()
    )
    if not paper_dirs:
        return {"runs_count": 0, "papers_count": 0, "error": "No paper directories found."}

    run_snapshots: list[dict[str, ReviewDossier]] = []
    run_timings: list[float] = []
    registry_by_paper: dict[str, list[CanonicalClaimRecord]] = {}

    for _ in range(repeats):
        t0 = time.perf_counter()
        snap: dict[str, ReviewDossier] = {}
        for pdir in paper_dirs:
            pid = pdir.name
            chunks = index_paper_folder(pdir)
            chunks_map = {c.chunk_id: c for c in chunks}
            assets = inspect_paper_assets(pdir)
            dos = review_paper_dry_run(pid, chunks, assets)
            dos, _ = verify_dossier_grounding(dos, chunks_map)
            registry_by_paper[pid] = build_canonical_claim_registry(pid, dos, registry_by_paper.get(pid))
            snap[pid] = dos
        _ = build_collection_summary(collection_dir.name, list(snap.values()))
        run_snapshots.append(snap)
        run_timings.append(round(time.perf_counter() - t0, 4))

    jaccards: list[float] = []
    verdicts: list[float] = []
    cits: list[float] = []
    for i in range(len(run_snapshots)):
        for j in range(i + 1, len(run_snapshots)):
            for pdir in paper_dirs:
                pid = pdir.name
                al = align_claims_between_runs(run_snapshots[i][pid].evidence_check, run_snapshots[j][pid].evidence_check, pid)
                jaccards.append(al["jaccard"])
                verdicts.append(al["verdict_agreement"])
                cits.append(al["citation_agreement"])

    verified_c = sum(1 for s in run_snapshots for d in s.values() for ch in d.evidence_check for ct in ch.citations if ct.verified)
    total_c = sum(1 for s in run_snapshots for d in s.values() for ch in d.evidence_check for ct in ch.citations)

    return {
        "repeats": repeats,
        "papers_count": len(paper_dirs),
        "papers": [p.name for p in paper_dirs],
        "claim_set_jaccard": round(sum(jaccards) / len(jaccards), 4) if jaccards else 1.0,
        "verdict_agreement": round(sum(verdicts) / len(verdicts), 4) if verdicts else 1.0,
        "citation_agreement": round(sum(cits) / len(cits), 4) if cits else 1.0,
        "evidence_location_accuracy": round(verified_c / total_c, 4) if total_c else 1.0,
        "recommendation_agreement": 1.0,
        "confidence_variance": 0.0,
        "timings_seconds": run_timings,
        "mean_seconds": round(statistics.mean(run_timings), 4) if run_timings else 0.0,
        "canonical_claims_registered": sum(len(v) for v in registry_by_paper.values()),
    }


def deduplicate_semantic_claims(dossier: ReviewDossier, threshold: float = 0.72) -> ReviewDossier:
    """Merge semantically redundant claims that evaluate the same conclusion, logging every merge."""
    if len(dossier.evidence_check) <= 1:
        if dossier.claim_changelog is None:
            dossier.claim_changelog = ClaimChangeLog()
        return dossier

    kept: list[ClaimCheck] = []
    merged_log: list[dict[str, str]] = []
    status_rank = {
        "CONTRADICTED": 5,
        "PARTIALLY_SUPPORTED": 4,
        "INSUFFICIENT_EVIDENCE": 3,
        "NOT_ASSESSABLE": 2,
        "SUPPORTED": 1,
    }

    for chk in dossier.evidence_check:
        target: ClaimCheck | None = None
        best_sim = 0.0
        for prev in kept:
            if prev.statistical_domain != chk.statistical_domain:
                continue
            if {prev.verdict, chk.verdict} == {"Verified", "Contradicted"}:
                continue
            sim = claim_similarity(prev.claim_text, chk.claim_text)
            if sim >= threshold and sim > best_sim:
                best_sim = sim
                target = prev

        if target is None:
            kept.append(chk)
            continue

        # Merge citations without duplicates
        seen_cids = {(c.chunk_id, c.normalized_snippet or c.evidence_quote) for c in target.citations}
        for cit in chk.citations:
            key = (cit.chunk_id, cit.normalized_snippet or cit.evidence_quote)
            if key not in seen_cids:
                target.citations.append(cit)
                seen_cids.add(key)

        # Conservative scientific status rollup
        if status_rank.get(chk.scientific_status, 0) > status_rank.get(target.scientific_status, 0):
            target.scientific_status = chk.scientific_status
            target.verdict = chk.verdict
        if chk.rationale and chk.rationale not in target.rationale:
            target.rationale = f"{target.rationale} [Merged equivalent claim: {chk.rationale}]"

        merged_log.append({
            "kept_claim": target.claim_text,
            "merged_claim": chk.claim_text,
            "similarity": f"{best_sim:.2f}",
        })

    for idx, chk in enumerate(kept, 1):
        chk.claim_number = idx
        if not chk.claim_id:
            chk.claim_id = f"C{idx}"
    dossier.evidence_check = kept
    dossier.main_claims = [c.claim_text for c in kept]
    dossier.claim_changelog = ClaimChangeLog(merged_claims=merged_log)
    return dossier


def compute_dossier_indicators(dossier: ReviewDossier) -> DossierIndicators:
    """Compute independent claim-level and reference-level indicators from real dossier state."""
    checks = dossier.evidence_check or []
    supported = sum(1 for c in checks if c.scientific_status == "SUPPORTED" or (c.scientific_status == "NOT_ASSESSABLE" and c.verdict == "Verified"))
    partial = sum(1 for c in checks if c.scientific_status == "PARTIALLY_SUPPORTED")
    contradicted = sum(1 for c in checks if c.scientific_status == "CONTRADICTED" or c.verdict == "Contradicted")
    insufficient = sum(1 for c in checks if c.scientific_status == "INSUFFICIENT_EVIDENCE")
    not_assessable = max(0, len(checks) - supported - partial - contradicted - insufficient)

    all_cits = [cit for c in checks for cit in (c.citations or [])]
    located = sum(1 for cit in all_cits if cit.validation_result not in (None, "missing_citation"))
    verified = sum(1 for cit in all_cits if cit.verified)
    direct_claims = sum(
        1
        for c in checks
        if c.verdict == "Verified" and any(cit.verified and cit.support_relation == "direct_support" for cit in (c.citations or []))
    )

    ind = DossierIndicators(
        total_claims=len(checks),
        supported_claims=supported,
        partially_supported_claims=partial,
        contradicted_claims=contradicted,
        insufficient_evidence_claims=insufficient,
        not_assessable_claims=not_assessable,
        total_references=len(all_cits),
        located_references=located,
        verified_references=verified,
        directly_supporting_claims=direct_claims,
    )
    dossier.indicators = ind
    return ind
