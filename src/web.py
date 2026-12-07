"""Lightweight local web server to inspect Review Dossiers and trace citations to source chunks."""

from __future__ import annotations

import argparse
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

PROJECT_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = PROJECT_DIR / "web"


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


def make_handler(out_dir: Path):
    """Create an HTTP handler bound to the outputs directory."""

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
                for p_dir in sorted(out_dir.iterdir()):
                    dossier_path = p_dir / "dossier.json"
                    if p_dir.is_dir() and dossier_path.is_file():
                        dossier = _load_json(dossier_path)
                        papers.append(dossier)

                self._send_json(
                    {
                        "metrics": metrics,
                        "collection_summary": summary,
                        "papers": papers,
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

    return DashboardHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve AI Robotix Hackathon Review Dashboard")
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

