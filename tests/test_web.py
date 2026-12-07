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
    (paper_out / "dossier.json").write_text(json.dumps({"paper_id": "demo_paper", "title": "Demo Paper"}), encoding="utf-8")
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


def _multipart_body(fields: dict[str, str], file_field: str, filename: str, payload: bytes) -> tuple[bytes, str]:
    boundary = "----PaperAuditTestBoundary123"
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
        + payload
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def test_scan_detects_five_papers_structure(tmp_path: Path) -> None:
    col = tmp_path / "AI_Robotix_Hackathon_Papers"
    col.mkdir()
    (col / "README.md").write_text("# Collection\nhttps://doi.org/10.1056/NEJMoa0804742", encoding="utf-8")
    (col / "sources.csv").write_text("id,doi\n1,10.1126/science.aar3247\n", encoding="utf-8")

    p1 = col / "01_Meigs_2008_Type_2_Diabetes"
    (p1 / "data").mkdir(parents=True)
    (p1 / "supplements").mkdir()
    (p1 / "paper.pdf").write_bytes(b"%PDF")
    (p1 / "README.md").write_text("# Meigs 2008", encoding="utf-8")
    (p1 / "data" / "t3.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (p1 / "supplements" / "correction.pdf").write_bytes(b"%PDF")

    for name in ("02_Cohen_2018_CancerSEEK", "03_Strittmatter_1993_APOE_Alzheimers"):
        d = col / name
        (d / "data").mkdir(parents=True)
        (d / "paper.pdf").write_bytes(b"%PDF")
        (d / "data" / "d.csv").write_text("x\n1\n", encoding="utf-8")

    p4 = col / "04_Parsons_2008_Glioblastoma"
    (p4 / "data" / "bioconductor_documentation").mkdir(parents=True)
    (p4 / "paper.pdf").write_bytes(b"%PDF")
    (p4 / "data" / "ParsonsGBM08.rda").write_bytes(b"RDA2")
    (p4 / "data" / "bioconductor_documentation" / "DESCRIPTION").write_text("Package: GBM", encoding="utf-8")

    p5 = col / "05_Mathys_2019_Alzheimers_Single_Cell"
    (p5 / "data").mkdir(parents=True)
    (p5 / "supplements").mkdir()
    (p5 / "paper.pdf").write_bytes(b"%PDF")
    (p5 / "data" / "s1.xlsx").write_bytes(b"PK")
    (p5 / "supplements" / "author_correction.pdf").write_bytes(b"%PDF")

    res = web_mod.scan_collection(tmp_path)
    assert res["valid_papers"] == 5
    assert [p["id"] for p in res["papers"]] == [
        "01_Meigs_2008_Type_2_Diabetes",
        "02_Cohen_2018_CancerSEEK",
        "03_Strittmatter_1993_APOE_Alzheimers",
        "04_Parsons_2008_Glioblastoma",
        "05_Mathys_2019_Alzheimers_Single_Cell",
    ]
    assert "README.md" in res["collection_metadata"]["files"]
    p4_info = next(p for p in res["papers"] if p["id"] == "04_Parsons_2008_Glioblastoma")
    assert p4_info["valid"] is True
    assert p4_info["counts"]["data"] == 1


def test_scan_tolerates_wrapper_folder_and_single_paper(tmp_path: Path) -> None:
    wrapped = tmp_path / "wrapped" / "Outer" / "Inner" / "PaperA"
    wrapped.mkdir(parents=True)
    (wrapped / "paper.pdf").write_bytes(b"%PDF")
    res_w = web_mod.scan_collection(tmp_path / "wrapped")
    assert res_w["valid_papers"] == 1
    assert res_w["papers"][0]["id"] == "PaperA"

    single = tmp_path / "SinglePaper"
    single.mkdir()
    (single / "paper.pdf").write_bytes(b"%PDF")
    res_s = web_mod.scan_collection(single)
    assert res_s["valid_papers"] == 1
    assert res_s["papers"][0]["id"] == "SinglePaper"


def test_upload_zip_rejects_zip_slip(web_server: str, tmp_path: Path) -> None:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../evil.txt", "owned")
    body, ctype = _multipart_body({"session_id": "s_zip"}, "zip_file", "bad.zip", buf.getvalue())
    req = urllib.request.Request(f"{web_server}/api/upload-zip", data=body, headers={"Content-Type": ctype}, method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _OPENER.open(req)
    assert exc_info.value.code == 400
    assert not (tmp_path / "evil.txt").exists()


def test_upload_rejects_relative_path_traversal(web_server: str) -> None:
    body, ctype = _multipart_body(
        {"session_id": "s_up", "relative_path": "../../escape.pdf"},
        "file",
        "escape.pdf",
        b"%PDF",
    )
    req = urllib.request.Request(f"{web_server}/api/upload", data=body, headers={"Content-Type": ctype}, method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _OPENER.open(req)
    assert exc_info.value.code == 400


def test_scan_warns_on_missing_paper_pdf_without_crashing(tmp_path: Path) -> None:
    p = tmp_path / "NoPdfPaper"
    (p / "data").mkdir(parents=True)
    (p / "data" / "metrics.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    res = web_mod.scan_collection(tmp_path)
    assert res["valid_papers"] == 0
    assert len(res["papers"]) == 1
    assert res["papers"][0]["valid"] is False
    assert any("Sin paper.pdf" in w for w in res["papers"][0]["warnings"])


def test_history_list_switch_and_delete(web_server: str) -> None:
    hist_res = json.loads(_OPENER.open(f"{web_server}/api/history").read().decode("utf-8"))
    runs = hist_res["runs"]
    assert len(runs) >= 1
    run_id = runs[0]["run_id"]

    dash = json.loads(_OPENER.open(f"{web_server}/api/dashboard?run={run_id}").read().decode("utf-8"))
    assert dash["run_id"] == run_id
    assert len(dash["papers"]) >= 1

    del_req = urllib.request.Request(
        f"{web_server}/api/history/delete",
        data=json.dumps({"run_id": run_id}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    del_res = json.loads(_OPENER.open(del_req).read().decode("utf-8"))
    assert del_res["ok"] is True
    assert del_res["deleted"] == run_id


def test_eval_center_run_history_and_export(web_server: str) -> None:
    req = urllib.request.Request(
        f"{web_server}/api/eval/run",
        data=json.dumps({"target_speed_s": 10.0}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    res = json.loads(_OPENER.open(req).read().decode("utf-8"))
    assert res["ok"] is True
    ev = res["evaluation"]
    assert len(ev["criteria"]) == 7
    assert sum(c["weight"] for c in ev["criteria"]) == 100.0
    assert abs(ev["total_score"] - sum(c["score"] for c in ev["criteria"])) < 0.05

    hist = json.loads(_OPENER.open(f"{web_server}/api/eval/history").read().decode("utf-8"))
    assert any(r["eval_id"] == ev["eval_id"] for r in hist["runs"])

    md = _OPENER.open(f"{web_server}/api/eval/export/{ev['eval_id']}.md").read().decode("utf-8")
    assert "PaperAudit Evaluation Center Report" in md


def test_history_meta_uses_run_metrics_totals(tmp_path: Path) -> None:
    out_dir = tmp_path / "outputs"
    paper_out = out_dir / "p1"
    paper_out.mkdir(parents=True)
    (paper_out / "dossier.json").write_text(json.dumps({"paper_id": "p1"}), encoding="utf-8")
    (out_dir / "run_metrics.json").write_text(
        json.dumps(
            {
                "elapsed_seconds": 12.5,
                "cost_usd": 0.25,
                "input_tokens": 1000,
                "output_tokens": 200,
                "papers_completed": 0,
                "papers_failed": 1,
            }
        ),
        encoding="utf-8",
    )

    run_id = web_mod._archive_run(out_dir, source="sess_test", mode="openai:gpt-4.1-mini")
    assert run_id
    meta = json.loads((out_dir / ".history" / run_id / "meta.json").read_text(encoding="utf-8"))
    assert meta["elapsed_seconds"] == 12.5
    assert meta["cost_usd"] == 0.25
    assert meta["input_tokens"] == 1000
    assert meta["papers_failed"] == 1
