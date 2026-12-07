"""Lightweight local web server for PaperAudit (upload, live status, safe file serving, exports)."""

from __future__ import annotations

import argparse
import io
import json
import mimetypes
import os
import re
import sys
import threading
import time
import zipfile
from email.parser import BytesParser
from email.policy import default as email_default
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

PROJECT_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = PROJECT_DIR / "web"
UPLOADS_DIR = PROJECT_DIR / "uploads"

sys.path.insert(0, str(PROJECT_DIR / "src"))
from indexer import discover_paper_dirs
from main import _load_dotenv, run_pipeline

RUN_STATE_LOCK = threading.Lock()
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
}


def _load_json(path: Path) -> dict | list:
    return json.loads(path.read_text(encoding="utf-8"))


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


def _sanitize_name(raw: str, fallback: str = "uploaded_paper") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw.strip()).strip("._")
    return cleaned or fallback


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


def _resolve_paper_root(paper_id: str) -> Path | None:
    """Find the source directory for a paper_id across uploads/ and data/."""
    safe_id = Path(paper_id).name
    if not safe_id or safe_id != paper_id or safe_id in {".", ".."}:
        return None
    candidates = [
        UPLOADS_DIR / safe_id,
        PROJECT_DIR / "data" / "AI_Robotix_Hackathon_Papers" / safe_id,
        PROJECT_DIR / "data" / safe_id,
    ]
    for cand in candidates:
        if cand.is_dir():
            return cand.resolve()
    return None


def _safe_extract_zip(zip_bytes: bytes, dest_root: Path, fallback_paper_id: str) -> list[str]:
    """Extract a ZIP archive safely into uploads/, preventing zip-slip."""
    saved: list[str] = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        members = [m for m in zf.infolist() if not m.is_dir() and not m.filename.startswith("__MACOSX")]
        if not members:
            return saved
        # Check if all files share a top-level folder
        top_parts = {Path(m.filename).parts[0] for m in members if Path(m.filename).parts}
        wrap_in_paper = len(top_parts) > 1 or any(p.lower().endswith(".pdf") for p in top_parts)

        base = (dest_root / fallback_paper_id).resolve() if wrap_in_paper else dest_root.resolve()
        base.mkdir(parents=True, exist_ok=True)
        for member in members:
            rel = Path(member.filename)
            if rel.is_absolute() or ".." in rel.parts:
                continue
            target = (base / rel).resolve()
            if not target.is_relative_to(base):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member.filename))
            saved.append(target.relative_to(dest_root.resolve()).as_posix())
    return saved


def _clear_output_papers(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for item in out_dir.iterdir():
        if item.is_dir() and not item.name.startswith("."):
            for sub in sorted(item.rglob("*"), reverse=True):
                if sub.is_file():
                    sub.unlink()
                elif sub.is_dir():
                    sub.rmdir()
            item.rmdir()


def _run_background_audit(
    collection_dir: Path,
    out_dir: Path,
    source: str,
    model_name: str,
    dry_run: bool,
    use_cache: bool,
) -> None:
    """Execute run_pipeline in a background thread while updating RUN_STATE."""
    paper_dirs = discover_paper_dirs(collection_dir)
    started = time.perf_counter()
    with RUN_STATE_LOCK:
        RUN_STATE.update(
            {
                "running": True,
                "source": source,
                "mode": "dry-run" if (dry_run or not os.environ.get("GEMINI_API_KEY")) else f"gemini:{model_name}",
                "stage": "indexing",
                "current_paper": paper_dirs[0].name if paper_dirs else None,
                "completed_papers": 0,
                "total_papers": len(paper_dirs),
                "progress_pct": 5 if paper_dirs else 100,
                "elapsed_seconds": 0.0,
                "started_at": started,
                "paper_statuses": {p.name: "indexing" for p in paper_dirs},
                "last_error": None,
            }
        )

    stop_monitor = threading.Event()

    def _monitor() -> None:
        while not stop_monitor.is_set():
            done = 0
            statuses: dict[str, str] = {}
            for p in paper_dirs:
                report_file = out_dir / p.name / "report.json"
                if report_file.is_file():
                    statuses[p.name] = "done"
                    done += 1
                else:
                    statuses[p.name] = "processing"
            pct = int(10 + (done / max(len(paper_dirs), 1)) * 85)
            with RUN_STATE_LOCK:
                RUN_STATE["completed_papers"] = done
                RUN_STATE["progress_pct"] = min(pct, 95)
                RUN_STATE["elapsed_seconds"] = round(time.perf_counter() - started, 1)
                RUN_STATE["paper_statuses"] = statuses
                RUN_STATE["stage"] = "reviewing" if done < len(paper_dirs) else "summarizing"
                pending = [name for name, st in statuses.items() if st != "done"]
                RUN_STATE["current_paper"] = pending[0] if pending else None
            stop_monitor.wait(0.6)

    mon = threading.Thread(target=_monitor, daemon=True)
    mon.start()
    try:
        run_pipeline(
            collection_dir=collection_dir,
            out_dir=out_dir,
            model_name=model_name,
            dry_run=dry_run,
            use_cache=use_cache,
        )
        with RUN_STATE_LOCK:
            RUN_STATE["completed_papers"] = len(paper_dirs)
            RUN_STATE["progress_pct"] = 100
            RUN_STATE["stage"] = "done"
            RUN_STATE["current_paper"] = None
            RUN_STATE["paper_statuses"] = {p.name: "done" for p in paper_dirs}
    except Exception as exc:
        with RUN_STATE_LOCK:
            RUN_STATE["stage"] = "error"
            RUN_STATE["last_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        stop_monitor.set()
        mon.join(timeout=1.0)
        with RUN_STATE_LOCK:
            RUN_STATE["running"] = False
            RUN_STATE["elapsed_seconds"] = round(time.perf_counter() - started, 2)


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
            req_path = unquote(self.path.split("?", 1)[0])

            if req_path in ("/", "/index.html"):
                self._send_bytes((WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
                return
            if req_path == "/styles.css":
                self._send_bytes((WEB_DIR / "styles.css").read_bytes(), "text/css; charset=utf-8")
                return
            if req_path == "/app.js":
                self._send_bytes((WEB_DIR / "app.js").read_bytes(), "application/javascript; charset=utf-8")
                return

            if req_path == "/api/status":
                with RUN_STATE_LOCK:
                    snapshot = dict(RUN_STATE)
                    if snapshot["running"] and snapshot["started_at"]:
                        snapshot["elapsed_seconds"] = round(time.perf_counter() - float(snapshot["started_at"]), 1)
                self._send_json(snapshot)
                return

            if req_path == "/api/dashboard":
                metrics_path = out_dir / "run_metrics.json"
                summary_path = out_dir / "collection_summary.json"
                metrics = _load_json(metrics_path) if metrics_path.is_file() else {}
                summary = _load_json(summary_path) if summary_path.is_file() else {}

                papers = []
                if out_dir.is_dir():
                    for p_dir in sorted(out_dir.iterdir()):
                        dossier_path = p_dir / "dossier.json"
                        if p_dir.is_dir() and not p_dir.name.startswith(".") and dossier_path.is_file():
                            papers.append(_load_json(dossier_path))

                uploaded_papers = []
                if UPLOADS_DIR.is_dir():
                    for p in sorted(UPLOADS_DIR.iterdir()):
                        if p.is_dir() and not p.name.startswith("."):
                            files = [
                                f.relative_to(p).as_posix()
                                for f in sorted(p.rglob("*"))
                                if f.is_file()
                            ]
                            uploaded_papers.append({"paper_id": p.name, "files": files})

                self._send_json(
                    {
                        "metrics": metrics,
                        "collection_summary": summary,
                        "papers": papers,
                        "uploaded_papers": uploaded_papers,
                        "has_api_key": bool(os.environ.get("GEMINI_API_KEY")),
                    }
                )
                return

            if req_path.startswith("/api/chunks/"):
                paper_id = req_path[len("/api/chunks/") :].strip("/")
                chunks_path = out_dir / paper_id / "chunks.jsonl"
                if not chunks_path.is_file():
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
                # Path traversal protection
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
                target_name = req_path[len("/api/export/") :].strip("/")
                if target_name in ("collection.md", "collection.json"):
                    src = out_dir / f"collection_summary.{target_name.split('.')[-1]}"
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
                        src = out_dir / paper_id / f"report.{ext}"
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
            body = self.rfile.read(length) if length > 0 else b""

            if req_path == "/api/upload":
                ctype = self.headers.get("Content-Type", "")
                fields, files = _parse_multipart(ctype, body)
                if not files:
                    self._send_json({"error": "Debes adjuntar al menos un archivo."}, status=HTTPStatus.BAD_REQUEST)
                    return

                paper_id = _sanitize_name(fields.get("paper_id", ""), fallback="custom_paper")
                UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
                saved: list[str] = []

                for field_name, fname, payload in files:
                    if fname.lower().endswith(".zip") or field_name == "zip_file":
                        saved.extend(_safe_extract_zip(payload, UPLOADS_DIR, paper_id))
                        continue

                    paper_dir = UPLOADS_DIR / paper_id
                    paper_dir.mkdir(parents=True, exist_ok=True)
                    safe_fname = _sanitize_name(fname, fallback="file.bin")
                    if field_name == "paper_pdf":
                        target = paper_dir / "paper.pdf"
                    elif field_name == "supplements":
                        (paper_dir / "supplements").mkdir(exist_ok=True)
                        target = paper_dir / "supplements" / safe_fname
                    elif field_name == "data_files":
                        (paper_dir / "data").mkdir(exist_ok=True)
                        target = paper_dir / "data" / safe_fname
                    elif field_name == "code_files":
                        (paper_dir / "code").mkdir(exist_ok=True)
                        target = paper_dir / "code" / safe_fname
                    else:
                        target = paper_dir / safe_fname
                    target.write_bytes(payload)
                    saved.append(target.relative_to(UPLOADS_DIR).as_posix())

                self._send_json({"ok": True, "paper_id": paper_id, "saved_files": saved})
                return

            if req_path == "/api/run":
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                except json.JSONDecodeError:
                    payload = {}

                with RUN_STATE_LOCK:
                    if RUN_STATE["running"]:
                        self._send_json({"error": "Ya hay una auditoría en ejecución."}, status=HTTPStatus.CONFLICT)
                        return

                source = payload.get("source", "uploads")
                collection_dir = UPLOADS_DIR if source == "uploads" else (PROJECT_DIR / "data")
                if not collection_dir.is_dir() or not any(p.is_dir() for p in collection_dir.iterdir()):
                    self._send_json(
                        {"error": f"No hay papers en '{collection_dir.name}/'. Sube al menos un paper primero."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return

                dry_run = bool(payload.get("dry_run", False))
                model_name = str(payload.get("model") or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"))
                use_cache = bool(payload.get("use_cache", False))
                run_async = bool(payload.get("async", False))

                _clear_output_papers(out_dir)

                if run_async:
                    t = threading.Thread(
                        target=_run_background_audit,
                        args=(collection_dir, out_dir, source, model_name, dry_run, use_cache),
                        daemon=True,
                    )
                    t.start()
                    self._send_json({"ok": True, "started": True}, status=HTTPStatus.ACCEPTED)
                    return

                try:
                    meta = run_pipeline(
                        collection_dir=collection_dir,
                        out_dir=out_dir,
                        model_name=model_name,
                        dry_run=dry_run,
                        use_cache=use_cache,
                    )
                    self._send_json({"ok": True, "metrics": meta})
                except Exception as exc:
                    self._send_json({"error": f"{type(exc).__name__}: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    return DashboardHandler


def main() -> None:
    _load_dotenv()
    parser = argparse.ArgumentParser(description="Serve PaperAudit Web Dashboard")
    parser.add_argument("--out", type=Path, default=PROJECT_DIR / "outputs", help="Outputs directory")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host")
    parser.add_argument("--port", type=int, default=8765, help="Bind port")
    args = parser.parse_args()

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
