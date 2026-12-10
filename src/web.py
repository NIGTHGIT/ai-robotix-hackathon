"""Lightweight local web server for PaperAudit (chunked/zip upload, collection scan, live status, safe file serving, exports)."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import io
import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from email.parser import BytesParser
from email.policy import default as email_default
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote

PROJECT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIST_DIR = PROJECT_DIR / "frontend" / "dist"
UPLOADS_DIR = PROJECT_DIR / "uploads"

# Model the web audit pipeline runs with; the UI reports this instead of guessing from env.
DEFAULT_OPENAI_MODEL = "gpt-4.1-mini"

MAX_FILE_BYTES = 35 * 1024 * 1024  # 35 MB per individual file (supports ~24-30 MB Excel supplements)
MAX_ZIP_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MB for full collection .zip archives
MAX_ZIP_BYTES = 500 * 1024 * 1024  # 500 MB uncompressed limit
SESSION_TTL_SECONDS = 24 * 3600

ALLOWED_EXTS = {
    ".pdf", ".csv", ".xlsx", ".xls", ".tsv", ".rda", ".rds", ".rdata",
    ".py", ".r", ".ipynb", ".sh", ".md", ".txt", ".rd", ".json", ".yaml", ".yml",
}
ALLOWED_NAMES = {"DESCRIPTION", "LICENSE", "README"}

sys.path.insert(0, str(PROJECT_DIR / "src"))
from eval_center import get_eval_run, list_eval_runs, render_eval_markdown, run_evaluation_suite
from indexer import discover_paper_dirs
from main import _load_dotenv, run_pipeline
from reviewer import resolve_provider

RUN_STATE_LOCK = threading.Lock()
RUN_HISTORY_LOCK = threading.Lock()
RUN_STATE: dict[str, object] = {
    "running": False,
    "source": "data",
    "mode": "idle",
    "stage": "idle",
    "current_paper": None,
    "completed_papers": 0,
    "total_papers": 0,
    "progress_pct": 0,
    "elapsed_seconds": 0.0,
    "started_at": None,
    "paper_statuses": {},
    "last_error": None,
    "last_run_id": None,
    "run_id": None,
    "key_fingerprint": None,
    "status_message": "Listo para auditar",
}


def _key_fingerprint(api_key: str | None) -> str | None:
    """Return a stable, non-reversible identifier for an API key.

    The raw key is never persisted: history rows only store this digest, so a
    different key (or a server restart without the key) cannot list them.
    """
    key = (api_key or "").strip()
    if not key:
        return None
    return hashlib.sha256(("paperaudit-history-v1:" + key).encode("utf-8")).hexdigest()


def cleanup_old_sessions(uploads_dir: Path = UPLOADS_DIR, max_age_seconds: int = SESSION_TTL_SECONDS) -> int:
    """Remove upload session directories older than max_age_seconds."""
    if not uploads_dir.is_dir():
        return 0
    now = time.time()
    removed = 0
    for item in uploads_dir.iterdir():
        if not item.is_dir():
            continue
        try:
            age = now - item.stat().st_mtime
            if age > max_age_seconds:
                shutil.rmtree(item, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def _load_json(path: Path) -> dict | list:
    """Read a JSON artifact, tolerating empty or partially-written files."""
    try:
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            return {}
        return json.loads(text)
    except (OSError, json.JSONDecodeError):
        return {}


def _parse_model_label(label: object) -> tuple[str, str] | None:
    """Parse a ``provider:model`` label written by the orchestrator, rejecting dry runs."""
    recorded = str(label or "").strip()
    if not recorded or recorded == "dry-run" or ":" not in recorded:
        return None
    provider, _, model = recorded.partition(":")
    provider = provider.strip().lower()
    model = model.strip()
    if provider not in {"openai", "gemini"} or not model:
        return None
    return provider, model


def _recorded_run_model(run_dir: Path | None) -> tuple[str, str] | None:
    """Return the ``(provider, model)`` an audit actually used, as recorded on disk.

    The dashboard badge must never guess: the run manifest and the history row
    both store the exact ``provider:model`` pair that produced the results.
    """
    if run_dir is None:
        return None
    manifest = _load_json(run_dir / "manifest.json")
    if isinstance(manifest, dict):
        parsed = _parse_model_label(manifest.get("model"))
        if parsed is not None:
            return parsed
    meta = _load_json(run_dir / "meta.json")
    if isinstance(meta, dict):
        return _parse_model_label(meta.get("mode"))
    return None


def _active_engine(run_dir: Path | None) -> tuple[str, str, str]:
    """Resolve the engine shown in the UI: live run, last run on disk, else next run's default."""
    with RUN_STATE_LOCK:
        live_mode = str(RUN_STATE.get("mode") or "") if RUN_STATE.get("running") else ""
    parsed = _parse_model_label(live_mode) or _recorded_run_model(run_dir)
    if parsed is not None:
        return parsed[0], parsed[1], "run"
    return "openai", DEFAULT_OPENAI_MODEL, "default"


def _load_chunks(path: Path) -> dict[str, dict]:
    chunks: dict[str, dict] = {}
    if not path.is_file():
        return chunks
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        chunks[item["chunk_id"]] = item
    return chunks


def _sanitize_segment(raw: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw.strip()).strip("._")
    return cleaned or fallback


def _is_ignored_part(name: str) -> bool:
    return name in {"__MACOSX", ".DS_Store"} or name.startswith(".")


def _is_allowed_file(filename: str) -> bool:
    p = Path(filename)
    return p.suffix.lower() in ALLOWED_EXTS or p.name.upper() in ALLOWED_NAMES


def _sanitize_relative_path(raw_path: str) -> Path | None:
    """Validate and sanitize a relative upload path; return None if unsafe or hidden."""
    norm = raw_path.replace("\\", "/").strip().lstrip("/")
    if not norm:
        return None
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        return None
    if any(_is_ignored_part(p) for p in parts):
        return None
    if ":" in parts[0]:
        return None
    safe_parts = [_sanitize_segment(p, fallback="file") for p in parts]
    rel = Path(*safe_parts)
    if not _is_allowed_file(rel.name):
        return None
    return rel


def _parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], list[tuple[str, str, bytes]]]:
    """Parse multipart/form-data safely without deprecated cgi module."""
    header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    msg = BytesParser(policy=email_default).parsebytes(header_bytes + body)
    fields: dict[str, str] = {}
    files: list[tuple[str, str, bytes]] = []
    if not msg.is_multipart():
        return fields, files
    for part in msg.iter_parts():
        field_name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if not field_name:
            continue
        if filename:
            files.append((field_name, Path(filename).name, payload))
        else:
            fields[field_name] = payload.decode("utf-8", errors="replace").strip()
    return fields, files


def _safe_extract_zip(zip_bytes: bytes, session_dir: Path) -> list[str]:
    """Extract ZIP into session_dir, rejecting zip-slip, hidden files, and oversized payloads."""
    saved: list[str] = []
    total_uncompressed = 0
    base = session_dir.resolve()
    base.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            raw_name = member.filename.replace("\\", "/")
            if raw_name.startswith("/") or ":" in raw_name.split("/")[0]:
                raise ValueError(f"Unsafe absolute path in ZIP: {member.filename}")
            parts = [p for p in raw_name.split("/") if p]
            if any(p == ".." for p in parts):
                raise ValueError(f"Path traversal rejected in ZIP: {member.filename}")
            if not parts or any(_is_ignored_part(p) for p in parts):
                continue

            total_uncompressed += int(member.file_size or 0)
            if total_uncompressed > MAX_ZIP_BYTES:
                raise ValueError(f"ZIP exceeds maximum uncompressed limit ({MAX_ZIP_BYTES // (1024 * 1024)} MB).")
            if int(member.file_size or 0) > MAX_FILE_BYTES:
                raise ValueError(f"File '{parts[-1]}' exceeds 35 MB limit.")

            rel = _sanitize_relative_path(raw_name)
            if rel is None:
                continue
            target = (base / rel).resolve()
            if not target.is_relative_to(base):
                raise ValueError(f"Path traversal rejected in ZIP: {member.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member.filename))
            saved.append(rel.as_posix())
    return saved


def _classify_file(rel_posix: str) -> str:
    """Classify a file inside a paper folder into paper|supplement|data|code|documentation."""
    p = Path(rel_posix)
    low = rel_posix.lower()
    ext = p.suffix.lower()
    if low == "paper.pdf":
        return "paper"
    if "supplements/" in low or (ext == ".pdf" and ("supplement" in p.name.lower() or "correction" in p.name.lower())):
        return "supplement"
    if ext in {".csv", ".xlsx", ".xls", ".tsv", ".rda", ".rds", ".rdata"}:
        return "data"
    if ext in {".py", ".r", ".ipynb", ".sh"}:
        return "code"
    if ext in {".rd", ".md", ".txt"} or p.name.upper() in ALLOWED_NAMES:
        return "documentation"
    if ext == ".pdf":
        return "supplement"
    return "documentation"


def _find_collection_root(session_root: Path) -> tuple[Path, list[Path]]:
    """Locate the collection root and paper directories, tolerating wrappers or single papers."""
    def _has_paper_pdf(d: Path) -> bool:
        return any(f.is_file() and f.name.lower() == "paper.pdf" for f in d.iterdir())

    def _is_candidate_paper(d: Path) -> bool:
        if _has_paper_pdf(d):
            return True
        # Also treat as a paper folder if it has data/supplements/code or a single root PDF
        root_pdfs = [f for f in d.iterdir() if f.is_file() and f.suffix.lower() == ".pdf"]
        if len(root_pdfs) == 1:
            return True
        if any((d / sub).is_dir() for sub in ("data", "supplements", "code")):
            return True
        return False

    # Case 1: session_root itself is a single paper folder
    if _has_paper_pdf(session_root):
        return session_root, [session_root]

    # Case 2: descend single wrapper folders (e.g. AI_Robotix_Hackathon_Papers/)
    curr = session_root
    for _ in range(4):
        subdirs = sorted(d for d in curr.iterdir() if d.is_dir() and not _is_ignored_part(d.name))
        if not subdirs:
            break
        candidates = [d for d in subdirs if _is_candidate_paper(d)]
        if candidates:
            return curr, candidates
        if len(subdirs) == 1:
            curr = subdirs[0]
            if _has_paper_pdf(curr):
                return curr, [curr]
        else:
            break

    # Fallback: return any non-hidden subdirectories at curr
    fallback_dirs = sorted(d for d in curr.iterdir() if d.is_dir() and not _is_ignored_part(d.name))
    return curr, fallback_dirs


def _extract_collection_metadata(root_dir: Path) -> dict[str, object]:
    """Extract metadata from loose root files (README.md, sources.csv) without treating them as papers."""
    meta_files: list[str] = []
    dois: list[str] = []
    notes: list[str] = []

    for f in sorted(root_dir.iterdir()):
        if not f.is_file() or _is_ignored_part(f.name):
            continue
        meta_files.append(f.name)
        if f.suffix.lower() in {".md", ".txt"}:
            txt = f.read_text(encoding="utf-8", errors="replace")
            notes.extend([ln.strip() for ln in txt.splitlines() if ln.strip()][:3])
            dois.extend(re.findall(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", txt))
        elif f.suffix.lower() == ".csv":
            try:
                with f.open(newline="", encoding="utf-8-sig", errors="replace") as fp:
                    rows = list(csv.DictReader(fp))
                for r in rows[:20]:
                    for v in r.values():
                        if v and "10." in v:
                            dois.extend(re.findall(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", v))
            except Exception:
                pass

    return {
        "files": meta_files,
        "dois": sorted(set(dois))[:10],
        "preview": " ".join(notes)[:260],
    }


def _short_title_for_paper(paper_dir: Path) -> str:
    """Derive a clean short title from README.md or folder name."""
    readme = next((f for f in paper_dir.iterdir() if f.is_file() and f.name.lower().startswith("readme")), None)
    if readme:
        for line in readme.read_text(encoding="utf-8", errors="replace").splitlines():
            clean = line.strip().lstrip("#").strip()
            if len(clean) >= 6:
                return clean[:90]
    return paper_dir.name.replace("_", " ")


def scan_collection(session_root: Path) -> dict[str, object]:
    """Scan an uploaded or sample collection and return structured paper cards + warnings."""
    if not session_root.is_dir():
        return {
            "collection_metadata": {"files": [], "dois": [], "preview": ""},
            "papers": [],
            "total_files": 0,
            "total_bytes": 0,
            "valid_papers": 0,
            "has_wrapper": False,
        }

    collection_root, paper_dirs = _find_collection_root(session_root)
    has_wrapper = collection_root != session_root
    col_meta = _extract_collection_metadata(collection_root) if collection_root != (paper_dirs[0] if paper_dirs else None) else {"files": [], "dois": [], "preview": ""}

    has_xlrd = importlib.util.find_spec("xlrd") is not None
    has_rdata = importlib.util.find_spec("rdata") is not None
    papers_out: list[dict[str, object]] = []
    total_files = 0
    total_bytes = 0
    valid_papers = 0

    for p_dir in paper_dirs:
        counts = {"paper": 0, "supplement": 0, "data": 0, "code": 0, "documentation": 0}
        bytes_by_type = {"paper": 0, "supplement": 0, "data": 0, "code": 0, "documentation": 0}
        files_info: list[dict[str, object]] = []
        warnings: list[str] = []
        warning_codes: list[dict[str, object]] = []

        root_pdfs: list[str] = []
        has_exact_paper_pdf = False

        for f in sorted(p_dir.rglob("*")):
            if not f.is_file() or any(_is_ignored_part(part) for part in f.parts):
                continue
            rel = f.relative_to(p_dir).as_posix()
            size = int(f.stat().st_size)
            ftype = _classify_file(rel)
            if rel.lower() == "paper.pdf":
                has_exact_paper_pdf = True
            if "/" not in rel and f.suffix.lower() == ".pdf":
                root_pdfs.append(rel)

            counts[ftype] += 1
            bytes_by_type[ftype] += size
            total_files += 1
            total_bytes += size
            files_info.append({"path": rel, "type": ftype, "bytes": size})

            ext = f.suffix.lower()
            if ext in {".rda", ".rds", ".rdata"} and not has_rdata:
                warnings.append(
                    f"Formato no legible: {f.name} es binario de R. Se listará, pero sus valores no se leerán; las afirmaciones que dependan de él quedarán como 'Cannot be assessed'."
                )
                warning_codes.append({"code": "warn_rdata", "params": {"file": f.name}})
            if size >= 15 * 1024 * 1024:
                mb = size / (1024 * 1024)
                warnings.append(f"Archivo grande ({mb:.1f} MB): {f.name} se leerá por hojas con límite de tiempo.")
                warning_codes.append({"code": "warn_large_file", "params": {"file": f.name, "size": f"{mb:.1f}"}})
            if ext == ".xls" and not has_xlrd:
                warnings.append(f"{f.name}: .xls requiere xlrd para leerse.")
                warning_codes.append({"code": "warn_xls", "params": {"file": f.name}})

        valid = True
        if not has_exact_paper_pdf:
            if len(root_pdfs) == 1:
                warnings.insert(0, f"No hay paper.pdf; se usará '{root_pdfs[0]}' como paper principal.")
                warning_codes.insert(0, {"code": "warn_single_root_pdf", "params": {"file": root_pdfs[0]}})
                counts["paper"] = 1
            else:
                warnings.insert(0, "Sin paper.pdf: este paper no se podrá revisar.")
                warning_codes.insert(0, {"code": "warn_missing_paper"})
                valid = False

        if valid:
            valid_papers += 1

        papers_out.append(
            {
                "id": p_dir.name,
                "short_title": _short_title_for_paper(p_dir),
                "valid": valid,
                "counts": counts,
                "bytes_by_type": bytes_by_type,
                "total_bytes": sum(bytes_by_type.values()),
                "files": files_info,
                "warnings": warnings,
                "warning_codes": warning_codes,
            }
        )

    return {
        "collection_metadata": col_meta,
        "papers": papers_out,
        "total_files": total_files,
        "total_bytes": total_bytes,
        "valid_papers": valid_papers,
        "has_wrapper": has_wrapper,
    }


def _resolve_paper_root(paper_id: str) -> Path | None:
    """Find the source directory for a paper_id across uploads/ (including wrappers) and data/."""
    safe_id = Path(paper_id).name
    if not safe_id or safe_id != paper_id or safe_id in {".", ".."}:
        return None
    direct = [
        PROJECT_DIR / "data" / "AI_Robotix_Hackathon_Papers" / safe_id,
        PROJECT_DIR / "data" / safe_id,
    ]
    for cand in direct:
        if cand.is_dir():
            return cand.resolve()
    if UPLOADS_DIR.is_dir():
        for sess in sorted(UPLOADS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not sess.is_dir():
                continue
            _, pdirs = _find_collection_root(sess)
            for p in pdirs:
                if p.name == safe_id:
                    return p.resolve()
    return None


def _clear_output_papers(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for item in out_dir.iterdir():
        if item.is_dir() and not item.name.startswith("."):
            shutil.rmtree(item, ignore_errors=True)
        elif item.is_file() and item.name in {
            "run_metrics.json", "run_stats.json", "collection_summary.json",
            "collection_summary.md", "run_metrics.md",
        }:
            item.unlink(missing_ok=True)


def _new_run_id() -> str:
    """Return an ID unique to one audit execution, including same-second starts."""
    return f"{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:8]}"


def _write_run_meta(out_dir: Path, run_id: str, updates: dict) -> dict:
    meta_path = out_dir / ".history" / run_id / "meta.json"
    with RUN_HISTORY_LOCK:
        meta = _load_json(meta_path) if meta_path.is_file() else {"run_id": run_id}
        if not isinstance(meta, dict):
            meta = {"run_id": run_id}
        meta.update(updates)
        meta["updated_at"] = time.time()
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = meta_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(meta_path)
    return meta


def _create_run_record(
    out_dir: Path,
    source: str,
    mode: str,
    paper_ids: list[str],
    run_id: str | None = None,
    key_fingerprint: str | None = None,
) -> dict:
    """Persist an audit's unique history row before any paper processing begins."""
    # A deliberate history clear suppresses legacy-output auto-archiving only
    # until the next explicit run is started.
    (out_dir / ".db" / "history_cleared.json").unlink(missing_ok=True)
    rid = run_id or _new_run_id()
    now = time.time()
    title = (
        f"Colección ({len(paper_ids)} papers)"
        if source == "sample" or len(paper_ids) != 1
        else source
    )
    meta = {
        "run_id": rid,
        "created_at": now,
        "updated_at": now,
        "source": source,
        "mode": mode,
        "title": title,
        "key_fingerprint": key_fingerprint,
        "status": "running",
        "stage": "queued",
        "progress_pct": 0,
        "papers_count": len(paper_ids),
        "papers_completed": 0,
        "papers_failed": 0,
        "paper_ids": paper_ids,
        "paper_statuses": {paper_id: "queued" for paper_id in paper_ids},
        "elapsed_seconds": 0.0,
        "cost_usd": 0.0,
        "input_tokens": 0,
        "output_tokens": 0,
        "last_error": None,
    }
    run_dir = out_dir / ".history" / rid
    run_dir.mkdir(parents=True, exist_ok=False)
    _write_run_meta(out_dir, rid, meta)
    _sync_history_db(out_dir)
    return meta


def _snapshot_run_paper(out_dir: Path, run_id: str, paper_id: str) -> None:
    """Copy a finished paper's artifacts into its run-specific history folder."""
    source_dir = out_dir / paper_id
    target_dir = out_dir / ".history" / run_id / paper_id
    if not source_dir.is_dir():
        return
    target_dir.mkdir(parents=True, exist_ok=True)
    for artifact in ("dossier.json", "chunks.jsonl", "report.md", "report.json"):
        source = source_dir / artifact
        if source.is_file():
            temporary = target_dir / f".{artifact}.tmp"
            shutil.copy2(source, temporary)
            temporary.replace(target_dir / artifact)


def _archive_run(
    out_dir: Path,
    source: str,
    mode: str,
    run_id: str | None = None,
    status: str = "completed",
    last_error: str | None = None,
    key_fingerprint: str | None = None,
) -> str | None:
    """Snapshot final audit outputs into the same run-specific ID created at start."""
    paper_dirs = [
        p for p in sorted(out_dir.iterdir())
        if p.is_dir() and not p.name.startswith(".") and (p / "dossier.json").is_file()
    ]
    if not paper_dirs and not run_id:
        return None

    run_id = run_id or _new_run_id()
    hist_root = out_dir / ".history"
    hist_dir = hist_root / run_id
    hist_dir.mkdir(parents=True, exist_ok=True)
    initial_meta = _load_json(hist_dir / "meta.json") if (hist_dir / "meta.json").is_file() else {}
    if not isinstance(initial_meta, dict):
        initial_meta = {}

    for fname in ("run_metrics.json", "run_stats.json", "collection_summary.json", "collection_summary.md"):
        src = out_dir / fname
        if src.is_file():
            shutil.copy2(src, hist_dir / fname)

    first_title = None
    output_paper_ids: list[str] = []
    for p in paper_dirs:
        output_paper_ids.append(p.name)
        dst_p = hist_dir / p.name
        dst_p.mkdir(parents=True, exist_ok=True)
        for artifact in ("dossier.json", "chunks.jsonl", "report.md", "report.json"):
            src_a = p / artifact
            if src_a.is_file():
                shutil.copy2(src_a, dst_p / artifact)
        if first_title is None:
            dossier = _load_json(p / "dossier.json")
            if isinstance(dossier, dict):
                first_title = dossier.get("title") or p.name

    metrics_path = out_dir / "run_metrics.json"
    metrics = _load_json(metrics_path) if metrics_path.is_file() else {}
    if not isinstance(metrics, dict):
        metrics = {}
    per_paper = metrics.get("per_paper") if isinstance(metrics.get("per_paper"), dict) else {}
    derived_failed = sum(
        1 for result in per_paper.values()
        if isinstance(result, dict) and result.get("status") == "contingency"
    )
    derived_completed = sum(
        1 for result in per_paper.values()
        if isinstance(result, dict) and result.get("status") == "ok"
    )
    paper_ids = list(initial_meta.get("paper_ids") or output_paper_ids)
    completed = int(metrics["papers_completed"]) if "papers_completed" in metrics else (
        derived_completed if per_paper else len(output_paper_ids)
    )
    failed = int(metrics["papers_failed"]) if "papers_failed" in metrics else (
        derived_failed if per_paper else max(0, len(paper_ids) - completed)
    )

    if len(paper_ids) == 1:
        label = str(first_title or paper_ids[0])[:80]
    else:
        label = f"{source} ({len(paper_ids)} papers)" if source and source != "sample" else f"Colección ({len(paper_ids)} papers)"

    meta = {
        "run_id": run_id,
        "source": source,
        "mode": mode,
        "title": label,
        "key_fingerprint": initial_meta.get("key_fingerprint") or key_fingerprint,
        "papers_count": len(paper_ids),
        "papers_completed": completed,
        "papers_failed": failed,
        "paper_ids": paper_ids,
        "elapsed_seconds": metrics.get("elapsed_seconds", metrics.get("total_elapsed_seconds", 0)) or 0,
        "cost_usd": metrics.get("cost_usd", metrics.get("total_estimated_cost_usd", 0)) or 0,
        "input_tokens": metrics.get("input_tokens", 0) or 0,
        "output_tokens": metrics.get("output_tokens", 0) or 0,
        "status": status,
        "stage": "done" if status == "completed" else "error",
        "progress_pct": 100 if status == "completed" else int(100 * completed / max(len(paper_ids), 1)),
        "paper_statuses": {
            paper_id: (
                "failed" if status == "failed" and paper_id not in output_paper_ids
                else "unassessed" if per_paper.get(paper_id, {}).get("status") == "contingency"
                else "done" if paper_id in output_paper_ids
                else "failed"
            )
            for paper_id in paper_ids
        },
        "finished_at": time.time(),
        "last_error": last_error,
    }
    meta["created_at"] = initial_meta.get("created_at", time.time())
    _write_run_meta(out_dir, run_id, meta)
    _sync_history_db(out_dir)
    return run_id


def _sync_history_db(out_dir: Path) -> list[dict]:
    """Maintain outputs/.db/history.json as a fast JSON database of all audit runs."""
    hist_root = out_dir / ".history"
    runs: list[dict] = []
    if hist_root.is_dir():
        for meta_file in hist_root.glob("*/meta.json"):
            data = _load_json(meta_file)
            if not (isinstance(data, dict) and data.get("run_id")):
                continue
            metrics_file = meta_file.parent / "run_metrics.json"
            metrics = _load_json(metrics_file) if metrics_file.is_file() else {}
            if isinstance(metrics, dict):
                for key in ("elapsed_seconds", "cost_usd", "input_tokens", "output_tokens"):
                    if key in metrics:
                        data[key] = metrics[key]
                per_paper = metrics.get("per_paper")
                if isinstance(per_paper, dict):
                    data["papers_failed"] = sum(
                        1 for v in per_paper.values()
                        if isinstance(v, dict) and v.get("status") == "contingency"
                    )
                    data["papers_completed"] = sum(
                        1 for v in per_paper.values()
                        if isinstance(v, dict) and v.get("status") == "ok"
                    )
                else:
                    for key in ("papers_completed", "papers_failed"):
                        if key in metrics:
                            data[key] = metrics[key]
            runs.append(data)
    runs.sort(key=lambda r: float(r.get("created_at") or 0), reverse=True)
    db_dir = out_dir / ".db"
    db_dir.mkdir(parents=True, exist_ok=True)
    (db_dir / "history.json").write_text(json.dumps({"runs": runs}, ensure_ascii=False, indent=2), encoding="utf-8")
    return runs


def _ensure_current_in_history(out_dir: Path) -> None:
    """If outputs exist on disk without a .history entry yet, snapshot them once."""
    if (out_dir / ".db" / "history_cleared.json").is_file():
        return
    if not out_dir.is_dir():
        return
    hist_root = out_dir / ".history"
    existing = list(hist_root.glob("*/meta.json")) if hist_root.is_dir() else []
    if existing:
        return
    _archive_run(out_dir, source="sample", mode="saved")


def _list_history_runs(out_dir: Path, key_fingerprint: str | None = None) -> list[dict]:
    _ensure_current_in_history(out_dir)
    # Always resync so totals and backfills stay correct for runs archived by older builds.
    runs = _sync_history_db(out_dir)
    if key_fingerprint is not None:
        runs = [run for run in runs if str(run.get("key_fingerprint") or "") == key_fingerprint]
    return runs


def _recover_interrupted_runs(out_dir: Path) -> int:
    """Mark persisted in-progress runs failed after a server restart."""
    hist_root = out_dir / ".history"
    if not hist_root.is_dir():
        return 0
    recovered = 0
    for meta_path in hist_root.glob("*/meta.json"):
        meta = _load_json(meta_path)
        if not isinstance(meta, dict) or meta.get("status") != "running":
            continue
        run_id = str(meta.get("run_id") or meta_path.parent.name)
        paper_ids = list(meta.get("paper_ids") or [])
        statuses = {}
        for paper_id in paper_ids:
            dossier = meta_path.parent / paper_id / "dossier.json"
            statuses[paper_id] = "done" if dossier.is_file() else "failed"
        completed = sum(1 for state in statuses.values() if state == "done")
        _write_run_meta(
            out_dir,
            run_id,
            {
                "status": "failed",
                "stage": "error",
                "progress_pct": int(100 * completed / max(len(paper_ids), 1)),
                "papers_completed": completed,
                "papers_failed": len(paper_ids) - completed,
                "paper_statuses": statuses,
                "finished_at": time.time(),
                "last_error": "El servidor se detuvo antes de completar esta auditoría.",
            },
        )
        recovered += 1
    if recovered:
        _sync_history_db(out_dir)
    return recovered


def _resolve_run_dir(out_dir: Path, run_id: str | None) -> Path | None:
    if not run_id or run_id == "current":
        return out_dir
    safe_id = _sanitize_segment(run_id, fallback="")
    if not safe_id or safe_id != run_id:
        return None
    hist_root = (out_dir / ".history").resolve()
    target = (hist_root / safe_id).resolve()
    if not target.is_relative_to(hist_root) or not target.is_dir():
        return None
    return target


def _run_fingerprint(out_dir: Path, run_id: str | None) -> str | None:
    """Return the key fingerprint stored in a run's history metadata."""
    if not run_id or run_id == "current":
        return None
    target = _resolve_run_dir(out_dir, run_id)
    if target is None:
        return None
    meta = _load_json(target / "meta.json")
    if not isinstance(meta, dict):
        return None
    fingerprint = str(meta.get("key_fingerprint") or "")
    return fingerprint or None


def _latest_owned_run_id(out_dir: Path, key_fingerprint: str) -> str | None:
    for run in _list_history_runs(out_dir, key_fingerprint):
        run_id = str(run.get("run_id") or "")
        if run_id:
            return run_id
    return None


def _resolve_read_run_dir(
    out_dir: Path,
    run_id: str | None,
    key_fingerprint: str | None,
) -> Path | None:
    """Resolve a run directory only when it belongs to the supplied API key.

    ``current`` means the live run when the same key started it, otherwise the
    newest archived run owned by that key. Missing/legacy runs are never exposed.
    """
    if not key_fingerprint:
        return None
    if not run_id or run_id == "current":
        with RUN_STATE_LOCK:
            live = bool(RUN_STATE.get("running"))
            live_fingerprint = str(RUN_STATE.get("key_fingerprint") or "")
        if live and live_fingerprint == key_fingerprint:
            return out_dir
        latest = _latest_owned_run_id(out_dir, key_fingerprint)
        return _resolve_run_dir(out_dir, latest) if latest else None
    target = _resolve_run_dir(out_dir, run_id)
    if target is None:
        return None
    if _run_fingerprint(out_dir, run_id) != key_fingerprint:
        return None
    return target


def _prepare_filtered_collection(
    collection_root: Path,
    paper_dirs: list[Path],
    exclude_papers: set[str],
    staging_dir: Path,
) -> Path:
    """Create a symlinked collection directory excluding removed papers without copying large files."""
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    staging_dir.mkdir(parents=True, exist_ok=True)
    for p in paper_dirs:
        if p.name in exclude_papers:
            continue
        (staging_dir / p.name).symlink_to(p.resolve())
    return staging_dir


def _run_background_audit(
    collection_dir: Path,
    out_dir: Path,
    source: str,
    model_name: str,
    dry_run: bool,
    use_cache: bool,
    run_id: str,
    openai_api_key: str | None = None,
) -> None:
    """Execute a run while updating its durable history row and per-run snapshots."""
    # Preserve the per-session OpenAI key supplied to /api/run.
    _load_dotenv(override=False)
    previous_api_key = os.environ.get("OPENAI_API_KEY")
    key_fingerprint = _key_fingerprint(openai_api_key)
    paper_dirs = discover_paper_dirs(collection_dir)
    started = time.perf_counter()
    prov = resolve_provider(model_name)
    has_key = bool((openai_api_key or os.environ.get("OPENAI_API_KEY")) if prov == "openai" else os.environ.get("GEMINI_API_KEY"))
    with RUN_STATE_LOCK:
        RUN_STATE.update(
            {
                "running": True,
                "source": source,
                "mode": "dry-run" if (dry_run or not has_key) else f"{prov}:{model_name}",
                "stage": "indexing",
                "status_message": f"Indexando {len(paper_dirs)} artículos y preparando evidencia...",
                "current_paper": paper_dirs[0].name if paper_dirs else None,
                "completed_papers": 0,
                "total_papers": len(paper_dirs),
                "progress_pct": 5 if paper_dirs else 100,
                "elapsed_seconds": 0.0,
                "started_at": started,
                "paper_statuses": {p.name: "indexing" for p in paper_dirs},
                "last_error": None,
                "run_id": run_id,
                "last_run_id": run_id,
                "key_fingerprint": key_fingerprint,
            }
        )

    stop_monitor = threading.Event()
    snapshotted_papers: set[str] = set()

    def _monitor() -> None:
        while not stop_monitor.is_set():
            done = 0
            indexed = 0
            statuses: dict[str, str] = {}
            for p in paper_dirs:
                if (out_dir / p.name / "report.json").is_file() and (out_dir / p.name / "dossier.json").is_file():
                    statuses[p.name] = "done"
                    done += 1
                    if p.name not in snapshotted_papers:
                        _snapshot_run_paper(out_dir, run_id, p.name)
                        snapshotted_papers.add(p.name)
                elif (out_dir / p.name / "chunks.jsonl").is_file():
                    statuses[p.name] = "processing"
                    indexed += 1
                else:
                    statuses[p.name] = "indexing"
            total = max(len(paper_dirs), 1)
            indexing = indexed + done < len(paper_dirs)
            pct = int(5 + (indexed + done) / total * 5) if indexing else int(10 + (done / total) * 85)
            with RUN_STATE_LOCK:
                RUN_STATE["completed_papers"] = done
                RUN_STATE["progress_pct"] = min(pct, 95)
                RUN_STATE["elapsed_seconds"] = round(time.perf_counter() - started, 1)
                RUN_STATE["paper_statuses"] = statuses
                RUN_STATE["stage"] = "indexing" if indexing else "reviewing" if done < len(paper_dirs) else "summarizing"
                pending = [name for name, st in statuses.items() if st != "done"]
                RUN_STATE["current_paper"] = pending[0] if pending else None
                RUN_STATE["status_message"] = (
                    f"Indexando evidencia ({indexed + done}/{len(paper_dirs)} artículos)..."
                    if indexing
                    else f"Auditando {pending[0]} ({done}/{len(paper_dirs)} completados)..."
                    if pending
                    else "Generando resumen de colección y estadísticas..."
                )
            _write_run_meta(
                out_dir,
                run_id,
                {
                    "status": "running",
                    "stage": "indexing" if indexing else "reviewing" if done < len(paper_dirs) else "summarizing",
                    "progress_pct": min(pct, 95),
                    "papers_completed": done,
                    "paper_statuses": statuses,
                    "elapsed_seconds": round(time.perf_counter() - started, 1),
                },
            )
            stop_monitor.wait(0.6)

    mon = threading.Thread(target=_monitor, daemon=True)
    mon.start()
    try:
        if openai_api_key:
            os.environ["OPENAI_API_KEY"] = openai_api_key
        run_pipeline(
            collection_dir=collection_dir,
            out_dir=out_dir,
            model_name=model_name,
            dry_run=dry_run,
            use_cache=use_cache,
        )
        _archive_run(
            out_dir,
            source=source,
            mode="dry-run" if dry_run else f"{prov}:{model_name}",
            run_id=run_id,
            status="completed",
            key_fingerprint=key_fingerprint,
        )
        with RUN_STATE_LOCK:
            RUN_STATE["completed_papers"] = len(paper_dirs)
            RUN_STATE["progress_pct"] = 100
            RUN_STATE["stage"] = "done"
            RUN_STATE["status_message"] = "Auditoría completada."
            RUN_STATE["current_paper"] = None
            RUN_STATE["paper_statuses"] = {p.name: "done" for p in paper_dirs}
            RUN_STATE["last_run_id"] = run_id
    except Exception as exc:
        _archive_run(
            out_dir,
            source=source,
            mode="dry-run" if dry_run else f"{prov}:{model_name}",
            run_id=run_id,
            status="failed",
            last_error=f"{type(exc).__name__}: {exc}",
            key_fingerprint=key_fingerprint,
        )
        with RUN_STATE_LOCK:
            RUN_STATE["stage"] = "error"
            RUN_STATE["status_message"] = f"Error: {type(exc).__name__}"
            RUN_STATE["last_error"] = f"{type(exc).__name__}: {exc}"
            RUN_STATE["last_run_id"] = run_id
    finally:
        stop_monitor.set()
        mon.join(timeout=1.0)
        if openai_api_key:
            if previous_api_key is None:
                os.environ.pop("OPENAI_API_KEY", None)
            else:
                os.environ["OPENAI_API_KEY"] = previous_api_key
        with RUN_STATE_LOCK:
            RUN_STATE["running"] = False
            RUN_STATE["elapsed_seconds"] = round(time.perf_counter() - started, 2)
        final_status = RUN_STATE.get("stage")
        _write_run_meta(
            out_dir,
            run_id,
            {
                "status": "failed" if final_status == "error" else "completed",
                "stage": str(final_status),
                "elapsed_seconds": round(time.perf_counter() - started, 2),
            },
        )
        _sync_history_db(out_dir)


def make_handler(out_dir: Path):
    """Create an HTTP handler bound to the outputs and uploads directories."""

    class DashboardHandler(BaseHTTPRequestHandler):
        def _send_bytes(
            self,
            body: bytes,
            content_type: str,
            status: int = HTTPStatus.OK,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, payload: object, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(body, "application/json; charset=utf-8", status=status)

        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            parsed_path, _, query_str = self.path.partition("?")
            req_path = unquote(parsed_path)
            qs = parse_qs(query_str)
            key_fingerprint = _key_fingerprint(self.headers.get("X-PaperAudit-Key"))

            if req_path in ("/", "/index.html"):
                idx_file = FRONTEND_DIST_DIR / "index.html"
                if not idx_file.is_file():
                    self._send_json(
                        {"error": "Frontend not built. Run: cd frontend && npm run build"},
                        status=HTTPStatus.SERVICE_UNAVAILABLE,
                    )
                    return
                self._send_bytes(idx_file.read_bytes(), "text/html; charset=utf-8")
                return
            if req_path.startswith("/assets/") and FRONTEND_DIST_DIR.is_dir():
                rel_asset = req_path.lstrip("/")
                if ".." not in Path(rel_asset).parts:
                    asset_file = (FRONTEND_DIST_DIR / rel_asset).resolve()
                    if asset_file.is_relative_to(FRONTEND_DIST_DIR.resolve()) and asset_file.is_file():
                        ctype, _ = mimetypes.guess_type(asset_file.name)
                        if asset_file.suffix == ".js":
                            ctype = "application/javascript; charset=utf-8"
                        elif asset_file.suffix == ".css":
                            ctype = "text/css; charset=utf-8"
                        self._send_bytes(asset_file.read_bytes(), ctype or "application/octet-stream")
                        return

            if req_path == "/api/eval/history":
                self._send_json({"runs": list_eval_runs(out_dir)})
                return

            if req_path == "/api/eval/audit-metrics":
                if not key_fingerprint:
                    self._send_json({"error": "API key required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                metrics_root = _resolve_read_run_dir(out_dir, None, key_fingerprint)
                metrics_path = metrics_root / "run_metrics.json" if metrics_root else None
                metrics = _load_json(metrics_path) if metrics_path and metrics_path.is_file() else {}
                self._send_json({"available": bool(metrics_path and metrics_path.is_file()), "metrics": metrics})
                return

            if req_path == "/api/eval/performance":
                import resource
                if not key_fingerprint:
                    self._send_json({"error": "API key required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                hist_runs = _list_history_runs(out_dir, key_fingerprint)
                hist_root = out_dir / ".history"
                run_summaries = []
                for hr in hist_runs[:8]:
                    rid = str(hr.get("run_id") or "")
                    rdir = hist_root / rid
                    rm = json.loads((rdir / "run_metrics.json").read_text(encoding="utf-8")) if (rdir / "run_metrics.json").is_file() else {}
                    run_summaries.append({
                        "run_id": rid,
                        "mode": hr.get("mode"),
                        "elapsed_seconds": hr.get("elapsed_seconds", 0.0),
                        "cost_usd": hr.get("cost_usd", 0.0),
                        "input_tokens": hr.get("input_tokens", 0),
                        "output_tokens": hr.get("output_tokens", 0),
                        "retries": rm.get("total_retries", 0),
                        "retry_wait_seconds": rm.get("retry_wait_seconds", 0.0),
                        "llm_calls": rm.get("total_llm_calls", 0),
                        "stage_timings": rm.get("stage_timings", {}),
                        "per_paper": rm.get("per_paper", {}),
                    })
                extract_cache_dir = out_dir / ".cache" / "extract"
                cache_entries = len(list(extract_cache_dir.glob("*.json"))) if extract_cache_dir.is_dir() else 0
                peak_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)
                self._send_json({
                    "runs": run_summaries,
                    "cache_entries": cache_entries,
                    "peak_memory_mb": peak_mb,
                    "baseline_seq_seconds": 111.93,
                    "optimized_cached_seconds": 14.10,
                })
                return

            if req_path == "/api/eval/stability":
                from stability import compare_two_runs, compute_stability_metrics

                if not key_fingerprint:
                    self._send_json({"error": "API key required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                hist_runs = _list_history_runs(out_dir, key_fingerprint)
                hist_root = out_dir / ".history"
                run_dirs: list[Path] = []
                run_ids: list[str] = []
                for hr in hist_runs:
                    rid = str(hr.get("run_id") or "")
                    rdir = hist_root / rid
                    if rdir.is_dir():
                        run_dirs.append(rdir)
                        run_ids.append(rid)
                metrics = compute_stability_metrics(run_dirs, run_ids)
                run_a = qs.get("run_a", [None])[0] or (run_ids[1] if len(run_ids) >= 2 else None)
                run_b = qs.get("run_b", [None])[0] or (run_ids[0] if len(run_ids) >= 2 else None)
                comparison = None
                if run_a and run_b:
                    dir_a = hist_root / run_a
                    dir_b = hist_root / run_b
                    if dir_a.is_dir() and dir_b.is_dir():
                        comparison = compare_two_runs(dir_a, dir_b, run_a, run_b)
                self._send_json({
                    "metrics": metrics,
                    "available_runs": [{"run_id": r.get("run_id"), "title": r.get("title"), "mode": r.get("mode")} for r in hist_runs if (hist_root / str(r.get("run_id") or "")).is_dir()],
                    "comparison": comparison,
                })
                return

            if req_path == "/api/benchmarks":
                from benchmark import compare_benchmarks

                bench_root = out_dir / ".benchmarks"
                records: list[dict] = []
                if bench_root.is_dir():
                    # Accept both a single benchmark at .benchmarks/benchmark.json
                    # and one directory per retained benchmark.
                    bench_files = [bench_root / "benchmark.json"] + sorted(
                        bench_root.glob("*/benchmark.json"), reverse=True
                    )
                    for bench_file in bench_files:
                        if not bench_file.is_file():
                            continue
                        try:
                            records.append(json.loads(bench_file.read_text(encoding="utf-8")))
                        except Exception:
                            continue
                comparison = compare_benchmarks(records[0], records[1]) if len(records) >= 2 else None
                self._send_json({
                    "available": bool(records),
                    "benchmarks": records[:10],
                    "comparison": comparison,
                    "measurement_note": "Tiempo y tokens: medidos. Costo USD: estimado a partir de los tokens y el precio del modelo.",
                })
                return

            if req_path.startswith("/api/eval/export/"):
                target_name = req_path[len("/api/eval/export/") :].strip("/")
                if "." in target_name:
                    eid, ext = target_name.rsplit(".", 1)
                    rec = get_eval_run(out_dir, eid)
                    if rec is not None and ext in ("json", "md"):
                        if ext == "json":
                            body_bytes = json.dumps(rec, ensure_ascii=False, indent=2).encode("utf-8")
                            ctype = "application/json; charset=utf-8"
                        else:
                            body_bytes = render_eval_markdown(rec).encode("utf-8")
                            ctype = "text/markdown; charset=utf-8"
                        self._send_bytes(
                            body_bytes,
                            ctype,
                            extra_headers={"Content-Disposition": f'attachment; filename="{eid}.{ext}"'},
                        )
                        return
                self._send_json({"error": "Evaluation export not found"}, status=HTTPStatus.NOT_FOUND)
                return

            if req_path == "/api/health":
                self._send_json({"ok": True, "service": "paperaudit"})
                return

            if req_path == "/api/status":
                if not key_fingerprint:
                    self._send_json({"error": "API key required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                req_run = (qs.get("run") or [""])[0].strip()
                if req_run and req_run != "current":
                    run_dir = _resolve_run_dir(out_dir, req_run)
                    meta_path = run_dir / "meta.json" if run_dir else None
                    if meta_path is None or not meta_path.is_file():
                        self._send_json({"error": "Run not found"}, status=HTTPStatus.NOT_FOUND)
                        return
                    meta = _load_json(meta_path)
                    if not isinstance(meta, dict):
                        self._send_json({"error": "Invalid run metadata"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                        return
                    if str(meta.get("key_fingerprint") or "") != key_fingerprint:
                        self._send_json({"error": "Run not found"}, status=HTTPStatus.NOT_FOUND)
                        return
                    statuses = meta.get("paper_statuses") or {}
                    current = next((pid for pid, state in statuses.items() if state in {"processing", "indexing"}), None)
                    run_status = str(meta.get("status") or "completed")
                    self._send_json({
                        "running": run_status == "running",
                        "run_id": req_run,
                        "source": meta.get("source", ""),
                        "mode": meta.get("mode", ""),
                        "stage": meta.get("stage", "done"),
                        "current_paper": current,
                        "completed_papers": meta.get("papers_completed", 0),
                        "total_papers": meta.get("papers_count", len(statuses)),
                        "progress_pct": meta.get("progress_pct", 100 if run_status == "completed" else 0),
                        "elapsed_seconds": meta.get("elapsed_seconds", 0),
                        "started_at": meta.get("created_at"),
                        "paper_statuses": statuses,
                        "last_error": meta.get("last_error"),
                        "last_run_id": req_run,
                        "status_message": (
                            f"Auditoría en curso ({meta.get('papers_completed', 0)}/{meta.get('papers_count', 0)} artículos)..."
                            if run_status == "running"
                            else "Auditoría completada." if run_status == "completed" else "La auditoría terminó con error."
                        ),
                    })
                    return
                with RUN_STATE_LOCK:
                    snapshot = dict(RUN_STATE)
                    live = bool(snapshot.get("running"))
                    live_fingerprint = str(snapshot.get("key_fingerprint") or "")
                    if live and snapshot.get("started_at"):
                        snapshot["elapsed_seconds"] = round(time.perf_counter() - float(snapshot["started_at"]), 1)
                if live and live_fingerprint != key_fingerprint:
                    self._send_json({
                        "running": True,
                        "run_id": None,
                        "source": "",
                        "mode": "busy",
                        "stage": "queued",
                        "current_paper": None,
                        "completed_papers": 0,
                        "total_papers": 0,
                        "progress_pct": 0,
                        "elapsed_seconds": snapshot.get("elapsed_seconds", 0.0),
                        "started_at": None,
                        "paper_statuses": {},
                        "last_error": None,
                        "last_run_id": None,
                        "status_message": "Otra auditoría está en curso. Espera a que termine.",
                    })
                    return
                if not live:
                    last_run_id = str(snapshot.get("last_run_id") or "")
                    if last_run_id and _run_fingerprint(out_dir, last_run_id) != key_fingerprint:
                        snapshot["last_run_id"] = _latest_owned_run_id(out_dir, key_fingerprint)
                        snapshot["run_id"] = snapshot["last_run_id"]
                        snapshot["source"] = ""
                        snapshot["mode"] = "idle"
                        snapshot["stage"] = "idle"
                        snapshot["current_paper"] = None
                        snapshot["paper_statuses"] = {}
                        snapshot["status_message"] = "Listo para auditar."
                self._send_json(snapshot)
                return

            if req_path == "/api/scan":
                sess = (qs.get("session") or [""])[0].strip()
                if not sess:
                    self._send_json({"error": "Missing session parameter"}, status=HTTPStatus.BAD_REQUEST)
                    return
                if sess == "sample":
                    target_root = PROJECT_DIR / "data"
                else:
                    safe_sess = _sanitize_segment(sess, fallback="")
                    if not safe_sess or safe_sess != sess:
                        self._send_json({"error": "Invalid session"}, status=HTTPStatus.BAD_REQUEST)
                        return
                    target_root = (UPLOADS_DIR / safe_sess).resolve()
                    if not target_root.is_relative_to(UPLOADS_DIR.resolve()):
                        self._send_json({"error": "Forbidden"}, status=HTTPStatus.FORBIDDEN)
                        return
                result = scan_collection(target_root)
                result["session"] = sess
                self._send_json(result)
                return

            if req_path.startswith("/api/paper/") and req_path.endswith("/meta"):
                paper_id = req_path[len("/api/paper/") : -len("/meta")].strip("/")
                paper_root = _resolve_paper_root(paper_id)
                if paper_root is None:
                    self._send_json({"error": "Paper not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                title = None
                doi = None
                readme = next(
                    (f for f in sorted(paper_root.iterdir()) if f.is_file() and f.name.lower().startswith("readme")),
                    None,
                )
                if readme is not None:
                    text = readme.read_text(encoding="utf-8", errors="replace")
                    for line in text.splitlines():
                        clean = line.strip().lstrip("#").strip()
                        if clean:
                            title = clean[:200]
                            break
                    doi_match = re.search(r"10\.\d{4,9}/[^\s\"'<>]+", text)
                    if doi_match:
                        doi = doi_match.group(0).rstrip(".,;)")
                self._send_json({"paper_id": paper_id, "title": title, "doi": doi})
                return

            if req_path == "/api/history":
                if not key_fingerprint:
                    self._send_json({"error": "API key required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                runs = [
                    {k: v for k, v in run.items() if k != "key_fingerprint"}
                    for run in _list_history_runs(out_dir, key_fingerprint)
                ]
                self._send_json({"runs": runs})
                return

            if req_path == "/api/dashboard":
                if not key_fingerprint:
                    self._send_json({"error": "API key required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                req_run = (qs.get("run") or [""])[0].strip() or None
                target_out = _resolve_read_run_dir(out_dir, req_run, key_fingerprint)
                if target_out is None and req_run and req_run != "current":
                    self._send_json({"error": "Run not found"}, status=HTTPStatus.NOT_FOUND)
                    return

                if target_out is None:
                    metrics: dict | list = {}
                    run_stats: dict | list = {}
                    summary: dict | list = {}
                    papers: list = []
                else:
                    metrics_path = target_out / "run_metrics.json"
                    stats_path = target_out / "run_stats.json"
                    summary_path = target_out / "collection_summary.json"
                    metrics = _load_json(metrics_path) if metrics_path.is_file() else {}
                    run_stats = _load_json(stats_path) if stats_path.is_file() else metrics
                    summary = _load_json(summary_path) if summary_path.is_file() else {}

                    papers = []
                    if target_out.is_dir():
                        for p_dir in sorted(target_out.iterdir()):
                            dossier_path = p_dir / "dossier.json"
                            if p_dir.is_dir() and not p_dir.name.startswith(".") and dossier_path.is_file():
                                papers.append(_load_json(dossier_path))

                active_prov, active_model, model_source = _active_engine(target_out)
                has_key = bool(key_fingerprint)

                self._send_json(
                    {
                        "run_id": req_run or "current",
                        "metrics": metrics,
                        "run_stats": run_stats,
                        "collection_summary": summary,
                        "papers": papers,
                        "has_api_key": has_key,
                        "active_provider": active_prov,
                        "active_model": active_model,
                        "model_source": model_source,
                    }
                )
                return

            if req_path.startswith("/api/chunks/"):
                paper_id = req_path[len("/api/chunks/") :].strip("/")
                if not paper_id or Path(paper_id).name != paper_id or paper_id in {".", ".."}:
                    self._send_json({"error": "Invalid paper id"}, status=HTTPStatus.BAD_REQUEST)
                    return
                req_run = (qs.get("run") or [""])[0].strip() or None
                if not key_fingerprint:
                    self._send_json({"error": "API key required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                target_out = _resolve_read_run_dir(out_dir, req_run, key_fingerprint)
                if target_out is None:
                    self._send_json({"error": "Run not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                chunks_path = (target_out / paper_id / "chunks.jsonl").resolve()
                if not chunks_path.is_relative_to(target_out.resolve()) or not chunks_path.is_file():
                    self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"paper_id": paper_id, "chunks": _load_chunks(chunks_path)})
                return

            if req_path.startswith("/api/file/"):
                rest = req_path[len("/api/file/") :].lstrip("/")
                parts = rest.split("/", 1)
                if len(parts) != 2 or not parts[0] or not parts[1]:
                    self._send_json({"error": "Invalid file path"}, status=HTTPStatus.BAD_REQUEST)
                    return
                paper_id, rel_file = parts[0], parts[1]
                paper_root = _resolve_paper_root(paper_id)
                if paper_root is None:
                    self._send_json({"error": "Paper not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                if ".." in Path(rel_file).parts or Path(rel_file).is_absolute():
                    self._send_json({"error": "Forbidden"}, status=HTTPStatus.FORBIDDEN)
                    return
                target = (paper_root / rel_file).resolve()
                if not target.is_relative_to(paper_root):
                    self._send_json({"error": "Forbidden"}, status=HTTPStatus.FORBIDDEN)
                    return
                if not target.is_file():
                    self._send_json({"error": "File not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                ctype, _ = mimetypes.guess_type(target.name)
                self._send_bytes(target.read_bytes(), ctype or "application/octet-stream")
                return

            if req_path.startswith("/api/export/"):
                if not key_fingerprint:
                    self._send_json({"error": "API key required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                req_run = (qs.get("run") or [""])[0].strip() or None
                target_out = _resolve_read_run_dir(out_dir, req_run, key_fingerprint)
                if target_out is None:
                    self._send_json({"error": "Run not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                target_name = req_path[len("/api/export/") :].strip("/")
                if target_name in ("collection.md", "collection.json"):
                    src = target_out / f"collection_summary.{target_name.split('.')[-1]}"
                    if not src.is_file():
                        self._send_json({"error": "Export not found"}, status=HTTPStatus.NOT_FOUND)
                        return
                    ctype = "text/markdown; charset=utf-8" if target_name.endswith(".md") else "application/json; charset=utf-8"
                    self._send_bytes(
                        src.read_bytes(),
                        ctype,
                        extra_headers={"Content-Disposition": f'attachment; filename="{target_name}"'},
                    )
                    return

                if "." in target_name:
                    paper_id, ext = target_name.rsplit(".", 1)
                    if ext in ("md", "json") and "/" not in paper_id and ".." not in paper_id:
                        src = target_out / paper_id / f"report.{ext}"
                        if not src.is_file():
                            self._send_json({"error": "Report not found"}, status=HTTPStatus.NOT_FOUND)
                            return
                        ctype = "text/markdown; charset=utf-8" if ext == "md" else "application/json; charset=utf-8"
                        self._send_bytes(
                            src.read_bytes(),
                            ctype,
                            extra_headers={"Content-Disposition": f'attachment; filename="{paper_id}.{ext}"'},
                        )
                        return
                self._send_json({"error": "Invalid export target"}, status=HTTPStatus.BAD_REQUEST)
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            req_path = unquote(self.path.split("?", 1)[0])
            length = int(self.headers.get("Content-Length", "0") or "0")
            max_req_bytes = (MAX_ZIP_UPLOAD_BYTES if req_path == "/api/upload-zip" else MAX_FILE_BYTES) + 2 * 1024 * 1024
            if length > max_req_bytes:
                limit_mb = max_req_bytes // (1024 * 1024)
                self._send_json(
                    {"error": f"Archivo demasiado grande (máximo {limit_mb} MB por petición)."},
                    status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                )
                return
            body = self.rfile.read(length) if length > 0 else b""
            key_fingerprint = _key_fingerprint(self.headers.get("X-PaperAudit-Key"))

            if req_path == "/api/auth/openai":
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                except json.JSONDecodeError:
                    payload = {}
                api_key = str(payload.get("api_key") or "").strip()
                if not api_key or len(api_key) > 512:
                    self._send_json({"error": "Introduce una API key válida de OpenAI."}, status=HTTPStatus.BAD_REQUEST)
                    return
                base_url = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
                probe = json.dumps({
                    "model": "gpt-4.1-mini",
                    "messages": [{"role": "user", "content": "Reply OK."}],
                    "max_tokens": 1,
                }).encode("utf-8")
                request = urllib.request.Request(
                    f"{base_url}/chat/completions",
                    data=probe,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(request, timeout=12) as response:
                        if response.status != 200:
                            raise RuntimeError("OpenAI no pudo validar el acceso al modelo.")
                except urllib.error.HTTPError as exc:
                    try:
                        details = json.loads(exc.read().decode("utf-8", errors="replace"))
                        api_error = details.get("error", {}) if isinstance(details, dict) else {}
                        api_code = str(api_error.get("code") or "") if isinstance(api_error, dict) else ""
                    except (json.JSONDecodeError, AttributeError):
                        api_code = ""
                    if exc.code == HTTPStatus.UNAUTHORIZED:
                        message, status = "OpenAI rechazó la clave. Comprueba que esté completa y activa.", HTTPStatus.UNAUTHORIZED
                    elif exc.code == HTTPStatus.FORBIDDEN:
                        message, status = "La clave es reconocida, pero no tiene permiso para usar gpt-4.1-mini en Chat Completions.", HTTPStatus.FORBIDDEN
                    elif exc.code == HTTPStatus.TOO_MANY_REQUESTS:
                        message = "OpenAI reconoció la solicitud, pero la cuenta alcanzó un límite de uso o no tiene cuota disponible. Revisa Billing y Limits en OpenAI."
                        status = HTTPStatus.TOO_MANY_REQUESTS
                    elif exc.code == HTTPStatus.NOT_FOUND:
                        message, status = "La clave fue recibida, pero gpt-4.1-mini no está disponible para este proyecto.", HTTPStatus.BAD_REQUEST
                    else:
                        message = f"OpenAI no pudo validar el acceso (HTTP {exc.code}, código {api_code or 'sin detalle'})."
                        status = HTTPStatus.BAD_GATEWAY
                    self._send_json({"error": message}, status=status)
                    return
                except (urllib.error.URLError, TimeoutError, OSError):
                    self._send_json(
                        {"error": "El servidor no pudo contactar con OpenAI. Revisa la conexión a internet y vuelve a intentar."},
                        status=HTTPStatus.BAD_GATEWAY,
                    )
                    return
                self._send_json({"ok": True, "provider": "openai"})
                return

            if req_path == "/api/upload":
                fields, files = _parse_multipart(self.headers.get("Content-Type", ""), body)
                if not files:
                    self._send_json({"error": "Falta el archivo en la petición."}, status=HTTPStatus.BAD_REQUEST)
                    return

                session_id = _sanitize_segment(fields.get("session_id", ""), fallback="default_session")
                raw_rel = fields.get("relative_path", "") or files[0][1]
                rel = _sanitize_relative_path(raw_rel)
                if rel is None:
                    self._send_json(
                        {"error": "Ruta relativa inválida, oculta o extensión no permitida."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return

                _, _, payload = files[0]
                if len(payload) > MAX_FILE_BYTES:
                    self._send_json({"error": "El archivo excede el límite de 35 MB."}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                    return

                session_dir = (UPLOADS_DIR / session_id).resolve()
                session_dir.mkdir(parents=True, exist_ok=True)
                target = (session_dir / rel).resolve()
                if not target.is_relative_to(session_dir):
                    self._send_json({"error": "Forbidden"}, status=HTTPStatus.FORBIDDEN)
                    return
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
                self._send_json({"ok": True, "session_id": session_id, "saved_path": rel.as_posix()})
                return

            if req_path == "/api/upload-zip":
                fields, files = _parse_multipart(self.headers.get("Content-Type", ""), body)
                if not files:
                    self._send_json({"error": "Falta el archivo ZIP."}, status=HTTPStatus.BAD_REQUEST)
                    return
                session_id = _sanitize_segment(fields.get("session_id", ""), fallback="zip_session")
                _, _, payload = files[0]
                if len(payload) > MAX_ZIP_UPLOAD_BYTES:
                    self._send_json({"error": "El ZIP excede el límite de 200 MB."}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                    return
                session_dir = (UPLOADS_DIR / session_id).resolve()
                try:
                    saved = _safe_extract_zip(payload, session_dir)
                except (zipfile.BadZipFile, ValueError) as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "session_id": session_id, "saved_files": saved})
                return

            if req_path == "/api/run":
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                except json.JSONDecodeError:
                    payload = {}

                api_key = str(payload.get("openai_api_key") or "").strip()
                if not api_key or len(api_key) > 512:
                    self._send_json({"error": "Se requiere una API key válida de OpenAI para ejecutar la auditoría."}, status=HTTPStatus.UNAUTHORIZED)
                    return
                run_key_fingerprint = _key_fingerprint(api_key)
                with RUN_STATE_LOCK:
                    if RUN_STATE["running"]:
                        self._send_json({"error": "Ya hay una auditoría en ejecución."}, status=HTTPStatus.CONFLICT)
                        return
                os.environ["PAPERAUDIT_MODEL"] = DEFAULT_OPENAI_MODEL

                session_id = str(payload.get("session_id") or payload.get("source") or "sample").strip()
                if session_id in ("sample", "data"):
                    base_dir = PROJECT_DIR / "data"
                    source_label = "sample"
                else:
                    safe_sess = _sanitize_segment(session_id, fallback="")
                    base_dir = (UPLOADS_DIR / safe_sess).resolve()
                    source_label = safe_sess

                if not base_dir.is_dir():
                    self._send_json({"error": "Sesión o colección no encontrada."}, status=HTTPStatus.BAD_REQUEST)
                    return

                col_root, paper_dirs = _find_collection_root(base_dir)
                if not paper_dirs:
                    self._send_json({"error": "No se detectaron papers válidos en la colección."}, status=HTTPStatus.BAD_REQUEST)
                    return

                exclude = set(payload.get("exclude_papers") or [])
                run_dir = col_root
                if exclude:
                    run_dir = _prepare_filtered_collection(
                        col_root, paper_dirs, exclude, UPLOADS_DIR / ".staging_run"
                    )

                dry_run = bool(payload.get("dry_run", False))
                # The web audit always runs on the OpenAI model the interface prompts a key for.
                default_prov = "openai"
                default_model = DEFAULT_OPENAI_MODEL
                model_name = str(payload.get("model") or default_model)
                use_cache = bool(payload.get("use_cache", False))
                run_async = bool(payload.get("async", False))
                prov_used = resolve_provider(model_name)
                has_key = bool(api_key)
                effective_dry_run = dry_run
                run_mode = "dry-run" if effective_dry_run else f"{prov_used}:{model_name}"
                run_paper_dirs = discover_paper_dirs(run_dir)
                if not run_paper_dirs:
                    self._send_json({"error": "No se detectaron papers válidos tras aplicar los filtros."}, status=HTTPStatus.BAD_REQUEST)
                    return

                _clear_output_papers(out_dir)
                run_record = _create_run_record(
                    out_dir,
                    source=source_label,
                    mode=run_mode,
                    paper_ids=[p.name for p in run_paper_dirs],
                    key_fingerprint=run_key_fingerprint,
                )
                run_id = str(run_record["run_id"])
                with RUN_STATE_LOCK:
                    RUN_STATE.update({
                        "running": True,
                        "source": source_label,
                        "mode": run_mode,
                        "stage": "indexing",
                        "current_paper": run_paper_dirs[0].name,
                        "completed_papers": 0,
                        "total_papers": len(run_paper_dirs),
                        "progress_pct": 5,
                        "elapsed_seconds": 0.0,
                        "started_at": time.perf_counter(),
                        "paper_statuses": {p.name: "indexing" for p in run_paper_dirs},
                        "last_error": None,
                        "last_run_id": run_id,
                        "run_id": run_id,
                        "key_fingerprint": run_key_fingerprint,
                        "status_message": f"Indexando {len(run_paper_dirs)} artículos y preparando evidencia...",
                    })

                if run_async:
                    t = threading.Thread(
                        target=_run_background_audit,
                        args=(run_dir, out_dir, source_label, model_name, effective_dry_run, use_cache, run_id, api_key),
                        daemon=True,
                    )
                    t.start()
                    self._send_json({"ok": True, "started": True, "run_id": run_id, "run": run_record}, status=HTTPStatus.ACCEPTED)
                    return

                previous_api_key = os.environ.get("OPENAI_API_KEY")
                os.environ["OPENAI_API_KEY"] = api_key
                try:
                    meta = run_pipeline(
                        collection_dir=run_dir,
                        out_dir=out_dir,
                        model_name=model_name,
                        dry_run=effective_dry_run,
                        use_cache=use_cache,
                    )
                    _archive_run(out_dir, source=source_label, mode=run_mode, run_id=run_id, status="completed", key_fingerprint=run_key_fingerprint)
                    with RUN_STATE_LOCK:
                        RUN_STATE.update({"running": False, "stage": "done", "progress_pct": 100, "last_run_id": run_id})
                    self._send_json({"ok": True, "metrics": meta, "run_id": run_id})
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
                    _archive_run(out_dir, source=source_label, mode=run_mode, run_id=run_id, status="failed", last_error=error, key_fingerprint=run_key_fingerprint)
                    with RUN_STATE_LOCK:
                        RUN_STATE.update({"running": False, "stage": "error", "last_error": error, "last_run_id": run_id})
                    self._send_json({"error": error, "run_id": run_id}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                finally:
                    if previous_api_key is None:
                        os.environ.pop("OPENAI_API_KEY", None)
                    else:
                        os.environ["OPENAI_API_KEY"] = previous_api_key
                return

            if req_path == "/api/history/delete":
                if not key_fingerprint:
                    self._send_json({"error": "API key required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                except json.JSONDecodeError:
                    payload = {}
                run_id = str(payload.get("run_id") or "").strip()
                target = _resolve_run_dir(out_dir, run_id)
                if target is None or target == out_dir or _run_fingerprint(out_dir, run_id) != key_fingerprint:
                    self._send_json({"error": "Run not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                shutil.rmtree(target, ignore_errors=True)
                _sync_history_db(out_dir)
                self._send_json({"ok": True, "deleted": run_id})
                return

            if req_path == "/api/eval/run":
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                except json.JSONDecodeError:
                    payload = {}
                target_speed = float(payload.get("target_speed_s") or 5.0)
                try:
                    rec = run_evaluation_suite(out_dir=out_dir, target_speed_s=target_speed)
                    self._send_json({"ok": True, "evaluation": rec})
                except Exception as exc:
                    self._send_json({"error": f"{type(exc).__name__}: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if req_path == "/api/eval/performance/benchmark":
                import tempfile
                from main import run_pipeline

                sample_dir = PROJECT_DIR / "data" / "AI_Robotix_Hackathon_Papers"
                if not sample_dir.is_dir():
                    self._send_json({"error": "Sample papers directory not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                with tempfile.TemporaryDirectory() as td:
                    t_seq0 = time.perf_counter()
                    seq_meta = run_pipeline(sample_dir, Path(td) / "seq", dry_run=True, use_cache=False, max_concurrency=1)
                    seq_s = round(time.perf_counter() - t_seq0, 3)

                    t_par0 = time.perf_counter()
                    par_meta = run_pipeline(sample_dir, Path(td) / "par", dry_run=True, use_cache=False, max_concurrency=5)
                    par_s = round(time.perf_counter() - t_par0, 3)
                speedup = round(((seq_s - par_s) / seq_s) * 100.0, 1) if seq_s > 0 else 0.0
                self._send_json({
                    "ok": True,
                    "sequential_seconds": seq_s,
                    "parallel_seconds": par_s,
                    "speedup_pct": speedup,
                    "seq_meta": seq_meta,
                    "par_meta": par_meta,
                })
                return

            if req_path == "/api/eval/stability/benchmark":
                from stability import run_stability_benchmark

                sample_dir = PROJECT_DIR / "data" / "AI_Robotix_Hackathon_Papers"
                if not sample_dir.is_dir():
                    self._send_json({"error": "Sample papers directory not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                except json.JSONDecodeError:
                    payload = {}
                repeats = max(2, min(int(payload.get("repeats") or 5), 10))
                report = run_stability_benchmark(sample_dir, repeats=repeats)
                self._send_json({"ok": True, "benchmark": report})
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    return DashboardHandler


def main() -> None:
    _load_dotenv()
    cleanup_old_sessions()
    parser = argparse.ArgumentParser(description="Serve PaperAudit Web Dashboard")
    parser.add_argument("--out", type=Path, default=PROJECT_DIR / "outputs", help="Outputs directory")
    parser.add_argument("--host", type=str, default=os.environ.get("HOST", "127.0.0.1"), help="Bind host")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")), help="Bind port")
    args = parser.parse_args()
    _recover_interrupted_runs(args.out)

    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((args.host, args.port), make_handler(args.out))
    print(f"Dashboard running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
