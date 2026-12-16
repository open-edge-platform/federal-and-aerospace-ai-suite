# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import csv
import io
import sqlite3
import threading
import time

import pytest
from pypdf import PdfReader

from app import bench_report
from app.benchmark import BenchCorpus, aggregate, percentile
from app.library import sha256_file
from conftest import APP_DIR, make_pdf, wait_for

GEMMA = "google/gemma-4-E2B-it"
EMBED = "google/embeddinggemma-2"


def start(client, selection, preset="quick"):
    return client.post("/api/v1/benchmarks", json={"preset": preset, "selection": selection})


def wait_done(client, run_id, timeout=10.0):
    wait_for(
        lambda: client.get(f"/api/v1/benchmarks/{run_id}").json()["status"] in ("done", "failed", "cancelled"),
        timeout=timeout,
    )
    return client.get(f"/api/v1/benchmarks/{run_id}").json()


def test_committed_corpus_matches_its_manifest():
    corpus = BenchCorpus(APP_DIR / "config")
    corpus.verify()
    assert sha256_file(corpus.path) == corpus.meta["sha256"]
    assert corpus.path.stat().st_size < 500_000
    reader = PdfReader(corpus.path)
    assert len(reader.pages) == corpus.meta["pages"] == 12
    assert all(len(p.extract_text().strip()) > 300 for p in reader.pages)
    assert [qid for qid, _ in corpus.questions["quick"]] == ["b-001"]
    assert len(corpus.questions["standard"]) == 5


def test_options_list_stages_presets_and_corpus(client):
    body = client.get("/api/v1/benchmarks/options").json()
    assert [s["stage"] for s in body["stages"]] == ["llm", "embedding", "reranker"]
    llm = body["stages"][0]
    gemma = next(m for m in llm["models"] if m["id"] == GEMMA)
    npu = next(d for d in gemma["devices"] if d["device"] == "NPU")
    assert npu["selectable"] is False and npu["installed"] is False
    assert body["presets"]["quick"] == {"warmup": 0, "reps": 1, "questions": 1}
    assert body["presets"]["standard"] == {"warmup": 1, "reps": 3, "questions": 5}
    assert body["corpus"]["pages"] == 12 and body["active"] is None


def test_quick_run_sweeps_devices_indexes_only_the_corpus_and_restores(client, fakes):
    chatqna, _ = fakes
    s = client.app.state.s
    client.post("/api/v1/documents", files=[("files", ("Engine Manual.pdf", make_pdf(3), "application/pdf"))])
    wait_for(lambda: s.library.summary()["by_status"].get("indexed") == 1)
    library_doc = s.db.list_documents()[0]["stored_name"]
    before = s.settings.current()
    restarts = chatqna.restarts
    uploads: list[list[str]] = []
    original = chatqna._accept_upload

    def spy(request):
        response = original(request)
        uploads.append(list(chatqna.docs))
        return response

    chatqna._accept_upload = spy
    resp = start(client, {"llm": {"models": [GEMMA], "devices": ["CPU", "GPU", "NPU"]}})
    assert resp.status_code == 202, resp.text
    run = wait_done(client, resp.json()["id"])

    assert run["status"] == "done"
    by_device = {j["device"]: j for j in run["jobs"]}
    assert by_device["NPU"]["status"] == "skipped" and "NPU export" in by_device["NPU"]["error"]
    for device in ("CPU", "GPU"):
        job = by_device[device]
        assert job["status"] == "ok", job
        m = job["metrics"]
        assert m["samples"] == 1 and m["ttft_p50_ms"] is not None and m["e2e_p50_ms"] is not None
        assert m["index_s"] is not None and m["pages_per_s"] > 0 and m["load_s"] is not None
        assert m["cpu_util_pct"] == 16.0 and m["token_count_method"] == "estimate"
        assert "samples" not in job
    # Two jobs plus the restore; each job indexed only the benchmark corpus.
    assert chatqna.restarts - restarts == 3
    assert uploads[:2] == [["benchmark__corpus.pdf"], ["benchmark__corpus.pdf"]]
    wait_for(lambda: chatqna.docs == [library_doc])
    assert chatqna.config()["device_settings"]["LLM_DEVICE"] == before["devices"]["llm"]
    assert s.settings.current() == before
    assert s.gate.state == "ready" and s.switcher.state["phase"] == "ready"

    listed = client.get("/api/v1/benchmarks").json()
    assert listed["active"] is None
    assert listed["runs"][0]["id"] == run["id"] and listed["runs"][0]["by_status"] == {"ok": 2, "skipped": 1}


def test_run_leaves_the_persisted_library_index_alone(client, fakes):
    chatqna, _ = fakes
    chatqna.persist_index = True
    s = client.app.state.s
    client.post("/api/v1/documents", files=[("files", ("Engine Manual.pdf", make_pdf(3), "application/pdf"))])
    wait_for(lambda: s.library.summary()["by_status"].get("indexed") == 1)
    library_doc = s.db.list_documents()[0]["stored_name"]
    uploads: list[list[str]] = []
    original = chatqna._accept_upload

    def spy(request):
        response = original(request)
        uploads.append(list(chatqna.docs))
        return response

    chatqna._accept_upload = spy
    run = wait_done(client, start(client, {"llm": {"models": [GEMMA], "devices": ["CPU", "GPU"]}}).json()["id"])

    assert run["status"] == "done"
    # Jobs start from an empty in-memory index; the restore reloads the library without re-ingesting it.
    assert uploads == [["benchmark__corpus.pdf"], ["benchmark__corpus.pdf"]]
    wait_for(lambda: s.switcher.state["phase"] == "ready")
    assert chatqna.docs == [library_doc] and chatqna.saved_index[1] == [library_doc]
    assert "INDEX_DIR" not in chatqna.config()["model_settings"]


def test_no_question_or_answer_text_is_stored(client, fakes, paths):
    run = wait_done(
        client,
        start(client, {"reranker": {"models": ["cross-encoder/ms-marco-electra-base"], "devices": ["CPU"]}}).json()[
            "id"
        ],
    )
    assert run["status"] == "done"
    conn = sqlite3.connect(paths["DATA_DIR"] / "app.sqlite3")
    dump = "\n".join(conn.iterdump())
    assert "tie down" not in dump.lower()
    assert "cowling" not in dump.lower()
    assert '"question": "b-001"' in dump


def test_reports_csv_html(client):
    run_id = start(client, {"embedding": {"models": [EMBED], "devices": ["CPU", "GPU"]}}).json()["id"]
    wait_done(client, run_id)

    resp = client.get(f"/api/v1/benchmarks/{run_id}/report.csv")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    assert resp.headers["content-disposition"] == f'attachment; filename="benchmark-{run_id[:8]}.csv"'
    rows = list(csv.DictReader(io.StringIO(resp.text)))
    assert [(r["device"], r["status"]) for r in rows] == [("CPU", "ok"), ("GPU", "ok")]
    assert float(rows[0]["index_s"]) >= 0

    resp = client.get(f"/api/v1/benchmarks/{run_id}/report.html")
    assert resp.status_code == 200 and resp.headers["x-content-type-options"] == "nosniff"
    assert "<svg" in resp.text and EMBED in resp.text and "<script" not in resp.text

    assert client.get(f"/api/v1/benchmarks/{run_id}/report.pdf").status_code == 404
    assert client.get(f"/api/v1/benchmarks/{run_id}/report.exe").status_code == 404
    assert client.get(f"/api/v1/benchmarks/{'0' * 32}/report.csv").status_code == 404


def test_running_benchmark_blocks_ask_settings_and_second_run_then_cancels(client, fakes):
    chatqna, _ = fakes
    s = client.app.state.s
    before = s.settings.current()
    chatqna.upload_hold = threading.Event()
    run_id = start(client, {"llm": {"models": [GEMMA], "devices": ["CPU", "GPU"]}}).json()["id"]
    wait_for(lambda: client.get(f"/api/v1/benchmarks/{run_id}").json()["progress"]["phase"] == "indexing")

    second = start(client, {"llm": {"models": [GEMMA], "devices": ["CPU"]}})
    assert second.status_code == 409 and second.json()["code"] == "benchmark_running"
    ask = client.post("/api/v1/ask", json={"question": "How do I remove the cowling?"})
    assert ask.status_code == 409 and ask.json()["code"] == "benchmark_running"
    put = client.put("/api/v1/settings", json={"max_tokens": 300})
    assert put.status_code == 409 and put.json()["code"] == "benchmark_running"
    assert client.delete(f"/api/v1/benchmarks/{run_id}").status_code == 409

    assert client.post(f"/api/v1/benchmarks/{run_id}/cancel").status_code == 200
    chatqna.upload_hold.set()
    run = wait_done(client, run_id)
    assert run["status"] == "cancelled"
    assert [j["status"] for j in run["jobs"]] == ["cancelled", "cancelled"]
    assert chatqna.config()["device_settings"]["LLM_DEVICE"] == before["devices"]["llm"]
    wait_for(lambda: s.gate.state == "ready")
    assert client.post(f"/api/v1/benchmarks/{run_id}/cancel").status_code == 409
    assert client.delete(f"/api/v1/benchmarks/{run_id}").json() == {"deleted": run_id}
    assert client.get(f"/api/v1/benchmarks/{run_id}").status_code == 404


def test_invalid_requests(client):
    assert (
        start(client, {"llm": {"models": [GEMMA], "devices": ["CPU"]}}, preset="huge").json()["code"]
        == "unknown_preset"
    )
    assert start(client, {}).json()["code"] == "empty_selection"
    assert start(client, {"llm": {"models": [EMBED], "devices": ["CPU"]}}).json()["code"] == "model_not_allowed"
    assert start(client, {"llm": {"models": [GEMMA], "devices": ["TPU"]}}).json()["code"] == "unknown_device"
    resp = start(client, {"llm": {"models": [GEMMA], "devices": ["NPU"]}})
    assert resp.status_code == 422 and resp.json()["code"] == "nothing_to_run"
    assert start(client, {"vision": {"models": ["x"], "devices": ["CPU"]}}).json()["code"] == "unknown_stage"
    resp = start(client, {"llm": {"models": [GEMMA], "devices": ["CPU"]}, "embedding": {"devices": ["CPU", "GPU"]}})
    assert resp.status_code == 422 and resp.json()["code"] == "incomplete_stage"
    assert client.get("/api/v1/benchmarks/not-an-id").status_code == 404
    assert client.get("/api/v1/benchmarks").json() == {"runs": [], "active": None}


def test_corpus_mismatch_refuses_to_run(client, paths):
    (paths["CONFIG_DIR"] / "benchmark" / "hangar-notes.pdf").write_bytes(make_pdf(12))
    resp = start(client, {"llm": {"models": [GEMMA], "devices": ["CPU"]}})
    assert resp.status_code == 500 and resp.json()["code"] == "corpus_mismatch"
    assert client.app.state.s.gate.state == "ready"


def test_interrupted_runs_are_marked_failed_at_start(client):
    s = client.app.state.s
    s.db.add_benchmark_run(
        {
            "id": "a" * 32,
            "created_at": time.time(),
            "status": "running",
            "preset": "quick",
            "data": {"progress": {"done": 0, "total": 1, "current": 0, "phase": "asking"}},
        },
        [{"idx": 0, "stage": "llm", "model": GEMMA, "device": "CPU", "status": "running"}],
    )
    s.benchmark.recover()
    run = client.get(f"/api/v1/benchmarks/{'a' * 32}").json()
    assert run["status"] == "failed" and run["error"] == "interrupted"
    assert run["jobs"][0]["status"] == "cancelled"


def test_aggregate_and_percentiles():
    assert percentile([], 50) is None
    assert percentile([10, 20, 30, 40], 50) == 25
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 100], 95) == pytest.approx(59.05)
    agg = aggregate(
        [
            {
                "ttft_ms": 100,
                "tpot_ms": 20,
                "tokens_per_s": 50,
                "e2e_ms": 900,
                "completion_tokens": 40,
                "token_count_method": "tokenizer",
            },
            {
                "ttft_ms": 300,
                "tpot_ms": None,
                "tokens_per_s": 30,
                "e2e_ms": 1100,
                "completion_tokens": 60,
                "token_count_method": "tokenizer",
            },
        ]
    )
    assert agg["ttft_p50_ms"] == 200 and agg["tpot_p50_ms"] == 20 and agg["tokens_per_s_mean"] == 40
    assert agg["token_count_method"] == "tokenizer" and agg["samples"] == 2


def test_csv_neutralizes_formulas():
    run = {
        "id": "r",
        "jobs": [
            {
                "stage": "llm",
                "model": "m",
                "device": "CPU",
                "status": "failed",
                "error": '=HYPERLINK("x")',
                "metrics": {},
            }
        ],
    }
    row = list(csv.reader(io.StringIO(bench_report.to_csv(run))))[1]
    assert row[5].startswith("'=")
