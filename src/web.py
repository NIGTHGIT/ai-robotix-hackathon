"""Lightweight local web server for uploading papers, running PaperAudit, and inspecting dossiers."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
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
from main import _load_dotenv, run_pipeline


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
    """Parse multipart/form-data without deprecated cgi module (Python 3.13 safe)."""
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


def make_handler(out_dir: Path):
    """Create an HTTP handler bound to the outputs and uploads directories."""

    class DashboardHandler(BaseHTTPRequestHandler):
        def _send_json(self, payload: object, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, path: Path) -> None:
            body = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            req_path = unquote(self.path.split("?", 1)[0])

            if req_path in ("/", "/index.html"):
                self._send_html(WEB_DIR / "index.html")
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

                uploaded_papers = (
                    sorted(p.name for p in UPLOADS_DIR.iterdir() if p.is_dir() and not p.name.startswith("."))
                    if UPLOADS_DIR.is_dir()
                    else []
                )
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
                paper_dir = UPLOADS_DIR / paper_id
                paper_dir.mkdir(parents=True, exist_ok=True)

                saved: list[str] = []
                for field_name, fname, payload in files:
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
                    saved.append(target.relative_to(paper_dir).as_posix())

                self._send_json({"ok": True, "paper_id": paper_id, "saved_files": saved})
                return

            if req_path == "/api/run":
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                except json.JSONDecodeError:
                    payload = {}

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

                # Clear previous paper directories in out_dir so the view reflects the new run cleanly
                out_dir.mkdir(parents=True, exist_ok=True)
                for item in out_dir.iterdir():
                    if item.is_dir() and not item.name.startswith("."):
                        for sub in sorted(item.rglob("*"), reverse=True):
                            if sub.is_file():
                                sub.unlink()
                            elif sub.is_dir():
                                sub.rmdir()
                        item.rmdir()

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
