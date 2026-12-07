"""Pytest suite for PaperAudit web endpoints (status, safe file serving, export)."""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import web as web_mod


@pytest.fixture()
def web_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    out_dir = tmp_path / "outputs"
    uploads_dir = tmp_path / "uploads"
    paper_dir = uploads_dir / "demo_paper"
    paper_dir.mkdir(parents=True)
    (paper_dir / "paper.pdf").write_bytes(b"%PDF-1.4\n%test")

    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("TOP_SECRET", encoding="utf-8")

    paper_out = out_dir / "demo_paper"
    paper_out.mkdir(parents=True)
    (paper_out / "report.md").write_text("# Report demo_paper\n", encoding="utf-8")
    (paper_out / "report.json").write_text(json.dumps({"paper_id": "demo_paper"}), encoding="utf-8")
    (out_dir / "collection_summary.md").write_text("# Collection\n", encoding="utf-8")
    (out_dir / "collection_summary.json").write_text(json.dumps({"papers_reviewed": ["demo_paper"]}), encoding="utf-8")

    monkeypatch.setattr(web_mod, "UPLOADS_DIR", uploads_dir)
    server = ThreadingHTTPServer(("127.0.0.1", 0), web_mod.make_handler(out_dir))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def test_api_status_returns_valid_state(web_server: str) -> None:
    with _OPENER.open(f"{web_server}/api/status") as resp:
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
    assert "running" in data
    assert "progress_pct" in data
    assert "stage" in data


def test_api_file_serves_and_blocks_path_traversal(web_server: str) -> None:
    with _OPENER.open(f"{web_server}/api/file/demo_paper/paper.pdf") as resp:
        assert resp.status == 200
        assert resp.read().startswith(b"%PDF-1.4")

    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _OPENER.open(f"{web_server}/api/file/demo_paper/../../secret.txt")
    assert exc_info.value.code in (403, 404)


def test_api_export_markdown_and_json(web_server: str) -> None:
    with _OPENER.open(f"{web_server}/api/export/demo_paper.md") as resp:
        assert resp.status == 200
        assert "# Report demo_paper" in resp.read().decode("utf-8")

    with _OPENER.open(f"{web_server}/api/export/demo_paper.json") as resp:
        assert resp.status == 200
        assert json.loads(resp.read().decode("utf-8"))["paper_id"] == "demo_paper"

    with _OPENER.open(f"{web_server}/api/export/collection.md") as resp:
        assert resp.status == 200
        assert "# Collection" in resp.read().decode("utf-8")
