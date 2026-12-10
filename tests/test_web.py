"""Pytest suite for PaperAudit web endpoints (status, safe file serving, export)."""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import web as web_mod


TEST_API_KEY = "sk-test-history-key"


@pytest.fixture()
def web_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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
    (out_dir / "run_metrics.json").write_text(json.dumps({
        "mode": "dry-run",
        "claim_metrics": {"total": 2, "verified": 1, "partially_supported": 0, "contradicted": 0, "cannot_be_assessed": 1},
        "evidence_validation": {"total_candidates": 3, "location_verified": 3, "text_verified": 2, "relevance_verified": 1},
        "verification_level_metrics": {"computational_reproduction": {"papers_with_level": 1, "performed": 0, "not_performed": 1}},
        "per_paper": {"demo_paper": {"verified_citations": 1, "total_citations": 2}},
    }), encoding="utf-8")
    web_mod._archive_run(
        out_dir,
        source="sample",
        mode="dry-run",
        key_fingerprint=web_mod._key_fingerprint(TEST_API_KEY),
    )

    monkeypatch.setattr(web_mod, "UPLOADS_DIR", uploads_dir)
    server = ThreadingHTTPServer(("127.0.0.1", 0), web_mod.make_handler(out_dir))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"url": f"http://127.0.0.1:{port}", "out_dir": out_dir}
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def web_server(web_context: dict) -> str:
    return web_context["url"]


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_OPENER.addheaders = [("X-PaperAudit-Key", TEST_API_KEY)]


def test_api_health_works_without_api_key(web_server: str) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"{web_server}/api/health") as resp:
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
    assert data["ok"] is True
    assert data["service"] == "paperaudit"


def test_api_status_returns_valid_state(web_server: str) -> None:
    with _OPENER.open(f"{web_server}/api/status") as resp:
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
    assert "running" in data
    assert "progress_pct" in data
    assert "stage" in data


def test_eval_audit_metrics_keeps_claim_evidence_and_reproduction_counts_separate(web_server: str) -> None:
    with _OPENER.open(f"{web_server}/api/eval/audit-metrics") as resp:
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
    assert data["available"] is True
    assert data["metrics"]["claim_metrics"]["total"] == 2
    assert data["metrics"]["evidence_validation"]["total_candidates"] == 3
    assert data["metrics"]["verification_level_metrics"]["computational_reproduction"]["performed"] == 0
    assert data["metrics"]["per_paper"]["demo_paper"]["verified_citations"] == 1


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


def _open_with_key(url: str, api_key: str) -> bytes:
    request = urllib.request.Request(url, headers={"X-PaperAudit-Key": api_key})
    return _OPENER.open(request).read()


def test_history_is_scoped_to_the_supplied_api_key(web_context: dict) -> None:
    base = web_context["url"]
    out_dir = web_context["out_dir"]
    other_key = "sk-other-user"
    other_run = web_mod._create_run_record(
        out_dir,
        "sample",
        "openai:test-model",
        ["other-paper"],
        key_fingerprint=web_mod._key_fingerprint(other_key),
    )
    other_id = other_run["run_id"]

    default_runs = json.loads(_OPENER.open(f"{base}/api/history").read().decode("utf-8"))["runs"]
    assert other_id not in {run["run_id"] for run in default_runs}

    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _OPENER.open(f"{base}/api/dashboard?run={other_id}")
    assert exc_info.value.code == 404

    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _OPENER.open(f"{base}/api/status?run={other_id}")
    assert exc_info.value.code == 404

    delete_req = urllib.request.Request(
        f"{base}/api/history/delete",
        data=json.dumps({"run_id": other_id}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-PaperAudit-Key": TEST_API_KEY},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _OPENER.open(delete_req)
    assert exc_info.value.code == 404

    other_runs = json.loads(_open_with_key(f"{base}/api/history", other_key).decode("utf-8"))["runs"]
    assert {run["run_id"] for run in other_runs} == {other_id}

    no_key_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        no_key_opener.open(f"{base}/api/history")
    assert exc_info.value.code == 401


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
                "per_paper": {"p1": {"status": "contingency"}},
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
    assert meta["papers_completed"] == 0
    assert meta["papers_failed"] == 1

    synced = web_mod._sync_history_db(out_dir)
    assert synced[0]["papers_completed"] == 0
    assert synced[0]["papers_failed"] == 1


def test_cleared_history_does_not_rearchive_legacy_outputs(tmp_path: Path) -> None:
    out_dir = tmp_path / "outputs"
    (out_dir / "paper-x").mkdir(parents=True)
    (out_dir / "paper-x" / "dossier.json").write_text(
        json.dumps({"paper_id": "paper-x"}), encoding="utf-8"
    )
    db_dir = out_dir / ".db"
    db_dir.mkdir()
    marker = db_dir / "history_cleared.json"
    marker.write_text("{}", encoding="utf-8")

    assert web_mod._list_history_runs(out_dir) == []
    assert marker.is_file()
    assert not (out_dir / ".history").exists()

    web_mod._create_run_record(out_dir, "paper-x", "dry-run", ["paper-x"])

    assert not marker.exists()
    assert len(web_mod._list_history_runs(out_dir)) == 1


def test_audit_history_record_is_persisted_before_completion(tmp_path: Path) -> None:
    out_dir = tmp_path / "outputs"
    first = web_mod._create_run_record(out_dir, "sample", "openai:test-model", ["p1", "p2"])
    second = web_mod._create_run_record(out_dir, "sample", "openai:test-model", ["p1", "p2"])

    assert first["run_id"] != second["run_id"]
    history = web_mod._list_history_runs(out_dir)
    first_row = next(run for run in history if run["run_id"] == first["run_id"])
    assert first_row["status"] == "running"
    assert first_row["papers_count"] == 2
    assert first_row["papers_completed"] == 0
    assert first_row["paper_statuses"] == {"p1": "queued", "p2": "queued"}

    paper_out = out_dir / "p1"
    paper_out.mkdir(parents=True)
    (paper_out / "dossier.json").write_text(json.dumps({"paper_id": "p1"}), encoding="utf-8")
    (paper_out / "report.json").write_text(json.dumps({"paper_id": "p1"}), encoding="utf-8")
    finalized_id = web_mod._archive_run(
        out_dir, source="sample", mode="openai:test-model", run_id=first["run_id"], status="completed",
    )
    assert finalized_id == first["run_id"]
    history = web_mod._list_history_runs(out_dir)
    assert sum(run["run_id"] == first["run_id"] for run in history) == 1
    finalized = next(run for run in history if run["run_id"] == first["run_id"])
    assert finalized["status"] == "completed"


def test_interrupted_audit_keeps_its_id_and_becomes_failed(tmp_path: Path) -> None:
    out_dir = tmp_path / "outputs"
    run = web_mod._create_run_record(out_dir, "session-x", "openai:test-model", ["paper-a", "paper-b"])
    assert web_mod._recover_interrupted_runs(out_dir) == 1
    history = web_mod._list_history_runs(out_dir)
    recovered = next(row for row in history if row["run_id"] == run["run_id"])
    assert recovered["status"] == "failed"
    assert recovered["papers_failed"] == 2
    assert recovered["last_error"]


def test_async_run_is_in_history_immediately_with_its_unique_id(
    web_server: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered = threading.Event()
    release = threading.Event()

    def delayed_pipeline(*, collection_dir, out_dir, model_name, dry_run, use_cache):
        entered.set()
        assert release.wait(timeout=5)
        paper_out = out_dir / "demo_paper"
        paper_out.mkdir(parents=True, exist_ok=True)
        (paper_out / "dossier.json").write_text(json.dumps({"paper_id": "demo_paper"}), encoding="utf-8")
        (paper_out / "report.json").write_text(json.dumps({"paper_id": "demo_paper"}), encoding="utf-8")
        (out_dir / "run_metrics.json").write_text(
            json.dumps({
                "elapsed_seconds": 1.0,
                "papers_count": 1,
                "papers_completed": 1,
                "papers_failed": 0,
                "per_paper": {"demo_paper": {"status": "ok"}},
            }),
            encoding="utf-8",
        )
        return {"papers_completed": 1, "papers_failed": 0}

    monkeypatch.setattr(web_mod, "run_pipeline", delayed_pipeline)
    req = urllib.request.Request(
        f"{web_server}/api/run",
        data=json.dumps({"session_id": "demo_paper", "async": True, "dry_run": True, "openai_api_key": TEST_API_KEY}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = json.loads(_OPENER.open(req).read().decode("utf-8"))
    run_id = started["run_id"]
    assert run_id and started["run"]["status"] == "running"
    assert entered.wait(timeout=2)

    history = json.loads(_OPENER.open(f"{web_server}/api/history").read().decode("utf-8"))["runs"]
    row = next(run for run in history if run["run_id"] == run_id)
    assert row["status"] == "running"
    live = json.loads(_OPENER.open(f"{web_server}/api/status?run={run_id}").read().decode("utf-8"))
    assert live["running"] is True
    assert live["run_id"] == run_id

    release.set()
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        history = json.loads(_OPENER.open(f"{web_server}/api/history").read().decode("utf-8"))["runs"]
        row = next(run for run in history if run["run_id"] == run_id)
        if row["status"] == "completed":
            break
        time.sleep(0.05)
    assert row["status"] == "completed"
    assert "key_fingerprint" not in row
    other_history = json.loads(_open_with_key(f"{web_server}/api/history", "sk-other-user").decode("utf-8"))["runs"]
    assert all(run["run_id"] != run_id for run in other_history)
    assert web_mod.os.environ.get("OPENAI_API_KEY") != TEST_API_KEY


def test_active_engine_prefers_the_model_recorded_on_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "manifest.json").write_text(json.dumps({"model": "gemini:gemini-3.5-flash-lite"}), encoding="utf-8")
    monkeypatch.setenv("PAPERAUDIT_PROVIDER", "openai")
    monkeypatch.setenv("PAPERAUDIT_MODEL", "gpt-4.1-mini")
    assert web_mod._active_engine(run_dir) == ("gemini", "gemini-3.5-flash-lite", "run")


def test_active_engine_ignores_dry_run_and_env_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "meta.json").write_text(json.dumps({"mode": "dry-run"}), encoding="utf-8")
    monkeypatch.setenv("PAPERAUDIT_PROVIDER", "gemini")
    monkeypatch.delenv("PAPERAUDIT_MODEL", raising=False)
    assert web_mod._active_engine(run_dir) == ("openai", web_mod.DEFAULT_OPENAI_MODEL, "default")


def test_dashboard_reports_the_model_the_run_used(web_context: dict) -> None:
    base = web_context["url"]
    out_dir = web_context["out_dir"]
    run = web_mod._create_run_record(
        out_dir,
        "sample",
        "openai:gpt-4.1-mini",
        ["demo_paper"],
        key_fingerprint=web_mod._key_fingerprint(TEST_API_KEY),
    )
    dash = json.loads(_OPENER.open(f"{base}/api/dashboard?run={run['run_id']}").read().decode("utf-8"))
    assert dash["active_provider"] == "openai"
    assert dash["active_model"] == "gpt-4.1-mini"
    assert dash["model_source"] == "run"


def test_dashboard_does_not_advertise_an_unused_gemini_default(web_context: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAPERAUDIT_PROVIDER", "gemini")
    monkeypatch.delenv("PAPERAUDIT_MODEL", raising=False)
    dash = json.loads(_OPENER.open(f"{web_context['url']}/api/dashboard").read().decode("utf-8"))
    assert dash["active_provider"] == "openai"
    assert dash["active_model"] == web_mod.DEFAULT_OPENAI_MODEL
    assert dash["model_source"] == "default"
