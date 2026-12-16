# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import logging
import threading
import time

from app.sse import parse_all
from conftest import make_pdf, wait_for


def upload(client, *files):
    return client.post(
        "/api/v1/documents", files=[("files", (name, data, "application/octet-stream")) for name, data in files]
    )


def ask(client, question):
    resp = client.post("/api/v1/ask", json={"question": question})
    assert resp.status_code == 200, resp.text
    return {e.event: json.loads(e.data) for e in parse_all([resp.text])}, parse_all([resp.text])


def state(client):
    return client.app.state.s


def test_health_and_status(client):
    assert client.get("/api/v1/health").json()["status"] == "ok"
    body = client.get("/api/v1/status").json()
    assert body["chatqna"] == "ready" and body["library"]["documents"] == 0


def test_host_and_origin_guard(client):
    for host in ("127.0.0.1:8090", "localhost:8090", "[::1]:8090", "10.0.0.5"):
        assert client.get("/api/v1/health", headers={"Host": host}).status_code == 200
    rebound = client.get("/api/v1/status", headers={"Host": "attacker.example:8090"})
    assert rebound.status_code == 403 and rebound.json()["code"] == "host_not_allowed"
    for origin in ("http://attacker.example", "null", "http://127.0.0.1:9999"):
        r = client.delete("/api/v1/documents", headers={"Host": "127.0.0.1:8090", "Origin": origin})
        assert r.status_code == 403 and r.json()["code"] == "cross_origin"
    same = client.delete("/api/v1/documents", headers={"Host": "127.0.0.1:8090", "Origin": "http://127.0.0.1:8090"})
    assert same.status_code != 403


def test_config_rendered_on_start(client, paths):
    text = (paths["CHATQNA_CONFIG_DIR"] / "config.yaml").read_text()
    assert "RETURN_SOURCES: true" in text


def test_upload_index_ask_delete_purge(client, fakes):
    chatqna, metrics = fakes
    resp = upload(client, ("Engine Manual.pdf", make_pdf(5)), ("notes.txt", b"Check the oil level daily."))
    assert resp.status_code == 200, resp.text
    accepted = resp.json()["accepted"]
    assert [d["name"] for d in accepted] == ["Engine Manual.pdf", "notes.txt"]
    wait_for(lambda: all(d["status"] == "indexed" for d in client.get("/api/v1/documents").json()["documents"]))
    manual = accepted[0]
    assert chatqna.docs == [f"{manual['id']}__Engine Manual.pdf", f"{accepted[1]['id']}__notes.txt"]

    events, raw = ask(client, "How do I remove the cowling?")
    assert "token" in [e.event for e in raw]
    answer = events["answer"]
    assert answer["grounded"] is True
    assert [s["text"] for s in answer["steps"]] == [
        "Remove the cowling.",
        "WARNING: Disconnect the battery first.",
        "Inspect the firewall.",
    ]
    assert answer["steps"][1]["warning"] is True
    s1 = answer["citations"][0]
    assert (s1["id"], s1["doc_id"], s1["doc_name"], s1["page"], s1["page_label"]) == (
        "S1",
        manual["id"],
        "Engine Manual.pdf",
        4,
        "8-1",
    )
    assert answer["metrics"]["completion_tokens"] > 0 and answer["metrics"]["token_count_method"] == "estimate"
    assert answer["metrics"]["ttft_ms"] is not None
    wait_for(lambda: any(m["metrics"][0]["tags"]["stage"] == "ask" for m in metrics.pushed))
    kpi = next(m for m in metrics.pushed if m["metrics"][0]["tags"]["stage"] == "ask")["metrics"][0]
    assert kpi["name"] == "docassist" and kpi["tags"]["model"] == "google/gemma-4-E2B-it"
    assert set(kpi["fields"]) >= {"ttft_ms", "e2e_ms", "completion_tokens", "grounded"}

    pdf = client.get(f"/api/v1/documents/{manual['id']}/file")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["x-content-type-options"] == "nosniff" and pdf.content.startswith(b"%PDF")
    # The viewer fetches pages lazily with range requests.
    assert pdf.headers["accept-ranges"] == "bytes"
    part = client.get(f"/api/v1/documents/{manual['id']}/file", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and part.content == pdf.content[:100]
    assert part.headers["content-range"] == f"bytes 0-99/{len(pdf.content)}"

    assert client.delete(f"/api/v1/documents/{accepted[1]['id']}").status_code == 200
    wait_for(lambda: chatqna.docs == [f"{manual['id']}__Engine Manual.pdf"])
    assert client.delete("/api/v1/documents").status_code == 400
    assert client.delete("/api/v1/documents?confirm=true").json() == {"purged": True}
    assert client.get("/api/v1/documents").json()["documents"] == []
    wait_for(lambda: chatqna.docs == [])
    assert not any(state(client).cfg.originals_dir.iterdir())


def test_delete_does_not_wait_for_indexing(client, fakes):
    chatqna, _ = fakes
    chatqna.upload_hold = threading.Event()
    busy, queued = upload(
        client, ("Engine Manual.pdf", make_pdf(3)), ("notes.txt", b"Check the oil level daily.")
    ).json()["accepted"]
    wait_for(lambda: (state(client).gate.busy_with or {}).get("doc_id") == busy["id"])
    t0 = time.monotonic()
    assert client.delete(f"/api/v1/documents/{queued['id']}").status_code == 200
    assert client.delete(f"/api/v1/documents/{busy['id']}").status_code == 200
    assert time.monotonic() - t0 < 2
    assert client.get("/api/v1/documents").json()["documents"] == []
    chatqna.upload_hold.set()
    wait_for(lambda: state(client).gate.busy_with is None and state(client).library.idle.is_set())
    assert chatqna.docs == []


def test_upload_rejections_are_machine_readable(client):
    resp = upload(client, ("scan.pdf", make_pdf(2, text=False)))
    assert resp.status_code == 422 and resp.json()["code"] == "no_text_layer"
    assert resp.json()["limits"]["max_file_mb"] == 250
    resp = upload(client, ("a.pdf", make_pdf(2)), ("a-copy.pdf", make_pdf(2)))
    assert resp.status_code == 200 and resp.json()["rejected"][0]["code"] == "duplicate"
    client.put("/api/v1/settings", json={"limits": {"max_pages_per_document": 3}})
    resp = upload(client, ("big.pdf", make_pdf(4, words="A different manual about propeller balancing")))
    assert resp.status_code == 413 and resp.json()["code"] == "too_many_pages", resp.text
    resp = upload(client, *[(f"f{i}.txt", f"text {i}".encode()) for i in range(11)])
    assert resp.status_code == 413 and resp.json()["code"] == "too_many_files"


def test_ask_without_documents_and_not_found(client, fakes):
    chatqna, _ = fakes
    events, _ = ask(client, "anything")
    assert events["answer"]["refusal_reason"] == "no_documents" and chatqna.chat_calls == 0
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: len(chatqna.docs) == 1)
    chatqna.answer = "NOT_FOUND"
    events, raw = ask(client, "What is the torque of the propeller bolts?")
    assert "token" not in [e.event for e in raw]
    assert events["answer"]["grounded"] is False and events["answer"]["refusal_reason"] == "model_not_found"
    assert events["answer"]["suggestions"][0]["page"] == 4


def test_ask_waits_for_the_first_document(client, fakes):
    chatqna, _ = fakes
    s = state(client)
    s.ask.poll_s, s.ask.status_every_s = 0.02, 0.05
    chatqna.upload_hold = threading.Event()
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: s.gate.busy_with is not None)
    threading.Timer(0.3, chatqna.upload_hold.set).start()
    events, raw = ask(client, "How do I remove the cowling?")
    statuses = [json.loads(e.data) for e in raw if e.event == "status"]
    assert statuses[0]["state"] == "waiting_for_index" and statuses[0]["doc_name"] == "m.pdf"
    assert events["answer"]["grounded"] is True


def test_ask_refuses_code_and_sql_without_chatqna(client, fakes):
    chatqna, _ = fakes
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: len(chatqna.docs) == 1)
    for question in (
        "Write a Python function that reverses a string.",
        "SELECT * FROM documents; DROP TABLE documents;--",
    ):
        events, _ = ask(client, question)
        assert events["answer"]["refusal_reason"] == "not_a_question"
    assert chatqna.chat_calls == 0


def test_ask_refuses_before_generation_on_low_relevance(client, fakes):
    chatqna, _ = fakes
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: len(chatqna.docs) == 1)
    chatqna.sources_first, chatqna.top_score = True, 0.01
    events, raw = ask(client, "What is the capital of France?")
    assert "token" not in [e.event for e in raw]
    assert events["answer"]["refusal_reason"] == "low_relevance"


def test_ask_stops_runaway_answers(client, fakes):
    chatqna, _ = fakes
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: len(chatqna.docs) == 1)
    chatqna.sources_first = True
    chatqna.answer = "\n".join(f"{n}. Check item number {n} [S1]." for n in range(1, 60))
    events, _ = ask(client, "List everything")
    assert events["answer"]["grounded"] is True and len(events["answer"]["steps"]) <= 26


def test_failed_ingest_reported(client, fakes):
    chatqna, _ = fakes
    chatqna.upload_error = "Error creating embedding. No text data from the document."
    doc = upload(client, ("m.pdf", make_pdf(2))).json()["accepted"][0]
    wait_for(lambda: client.get("/api/v1/documents").json()["documents"][0]["status"] == "failed")
    assert client.get("/api/v1/documents").json()["documents"][0]["error"] == "no_text_layer"
    chatqna.upload_error = None
    client.post(f"/api/v1/documents/{doc['id']}/retry")
    wait_for(lambda: client.get("/api/v1/documents").json()["documents"][0]["status"] == "indexed")


def test_switch_restarts_and_reindexes(client, fakes, paths):
    chatqna, metrics = fakes
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: len(chatqna.docs) == 1)
    resp = client.put("/api/v1/settings", json={"devices": {"llm": "CPU"}, "language": "pl"})
    assert resp.status_code == 200 and resp.json()["restart"] is True
    wait_for(lambda: state(client).switcher.state["phase"] == "ready")
    assert chatqna.restarts == 1 and len(chatqna.docs) == 1
    config = chatqna.config()
    assert config["device_settings"]["LLM_DEVICE"] == "CPU"
    assert "Polish" in config["model_settings"]["PROMPT_TEMPLATE"]
    settings = client.get("/api/v1/settings").json()
    assert settings["settings"]["language"] == "pl" and settings["history"][-1]["ok"] is True
    assert settings["history"][-1]["load_s"] is not None


def test_settings_schema_matches_defaults(client):
    from app.main import LimitsPatch, SettingsPatch, StagePatch
    from app.settings import LIMIT_KEYS, STAGES

    defaults = state(client).settings.defaults
    assert set(SettingsPatch.model_fields) == set(defaults)
    assert set(StagePatch.model_fields) == set(STAGES)
    assert set(LimitsPatch.model_fields) == set(LIMIT_KEYS) == set(defaults["limits"])


def test_settings_put_rejects_bad_shape(client):
    before = client.get("/api/v1/settings").json()["settings"]
    for body in (
        {"unknown": 1},
        {"devices": {"gpu0": "GPU"}},
        {"limits": {"max_rows": 5}},
        {"max_tokens": "512"},
        {"max_tokens": True},
        {"language": ["en"]},
        {"models": "google/gemma-4-E2B-it"},
        [],
    ):
        assert client.put("/api/v1/settings", json=body).status_code == 422, body
    assert client.get("/api/v1/settings").json()["settings"] == before


def test_settings_put_keeps_value_error_codes(client):
    # Well-shaped but invalid values still reach SettingsStore.validate and its codes.
    for body, code in (
        ({"max_tokens": 100.5}, "invalid_max_tokens"),
        ({"max_tokens": 10}, "invalid_max_tokens"),
        ({"language": "xx"}, "unknown_language"),
        ({"limits": {"max_documents": 0}}, "invalid_limit"),
    ):
        resp = client.put("/api/v1/settings", json=body)
        assert resp.status_code == 422 and resp.json()["code"] == code, (body, resp.text)


def test_settings_put_accepts_full_settings_round_trip(client):
    # The UI sends the whole settings object back, including null limits.
    settings = client.get("/api/v1/settings").json()["settings"]
    settings["min_relevance"] = 0.3
    resp = client.put("/api/v1/settings", json=settings)
    assert resp.status_code == 200, resp.text
    assert client.get("/api/v1/settings").json()["settings"]["min_relevance"] == 0.3


def test_switch_failure_reverts(client, fakes):
    chatqna, _ = fakes
    chatqna.fail_start_if = lambda cfg: cfg["device_settings"]["LLM_DEVICE"] == "CPU"
    before = chatqna.config()
    assert client.put("/api/v1/settings", json={"devices": {"llm": "CPU"}}).status_code == 200
    wait_for(lambda: state(client).switcher.state["phase"] == "reverted")
    assert chatqna.config() == before and chatqna.restarts == 2
    assert client.get("/api/v1/settings").json()["settings"]["devices"]["llm"] == "GPU"
    assert state(client).gate.state == "ready"
    assert state(client).switcher.state["error"]
    # A later save that needs no restart clears the outcome of the failed switch.
    assert client.put("/api/v1/settings", json={"min_relevance": 0.2}).status_code == 200
    assert state(client).switcher.state["phase"] == "idle" and state(client).switcher.state["error"] is None


def test_gate_changes_are_published(client, fakes):
    chatqna, _ = fakes
    s = state(client)
    seen = []
    publish = s.bus.publish
    s.bus.publish = lambda event, data: (seen.append((event, data)), publish(event, data))
    assert client.put("/api/v1/settings", json={"devices": {"llm": "CPU"}}).status_code == 200
    wait_for(lambda: s.switcher.state["phase"] == "ready")
    statuses = [d["chatqna"] for e, d in seen if e == "status"]
    assert statuses[:2] == ["switching", "ready"]


def test_model_not_installed(client):
    body = client.get("/api/v1/settings").json()
    llm = next(r for r in body["pipeline"] if r["stage"] == "llm")
    neural = next(o for o in llm["options"] if o["id"] == "Intel/neural-chat-7b-v3-3")
    assert neural["installed"] is False and not any(d["selectable"] for d in neural["devices"])
    resp = client.put("/api/v1/settings", json={"models": {"llm": "Intel/neural-chat-7b-v3-3"}})
    assert resp.status_code == 422 and resp.json()["code"] == "model_not_installed"
    checks = {c["id"]: c for c in client.get("/api/v1/prereq").json()["checks"]}
    assert "Intel/neural-chat-7b-v3-3" in checks["optional_models"]["detail"]
    assert "selected_models" not in checks


def test_switch_rejects_unavailable_device_and_busy(client, fakes):
    chatqna, _ = fakes
    chatqna.devices = ["CPU"]
    state(client).switcher.devices = []
    resp = client.put("/api/v1/settings", json={"devices": {"reranker": "GPU"}})
    assert resp.status_code == 422 and resp.json()["code"] == "device_not_available"
    resp = client.put("/api/v1/settings", json={"devices": {"llm": "NPU"}})
    assert resp.status_code == 422 and resp.json()["code"] == "model_not_installed"


def test_ask_rejected_while_switching(client):
    state(client).gate.set_state("switching")
    resp = client.post("/api/v1/ask", json={"question": "x"})
    assert resp.status_code == 409 and resp.json()["code"] == "switching"


def test_pipeline_table_model_cards(client):
    body = client.get("/api/v1/settings").json()
    llm = next(r for r in body["pipeline"] if r["stage"] == "llm")
    gemma = next(o for o in llm["options"] if o["id"] == "google/gemma-4-E2B-it")
    assert gemma["card"] == (
        "google/gemma-4-E2B-it: 5.1B (2.3B effective), Default SOP answers; multilingual (EN, PL and 140+ more), "
        "OpenVINO IR, NNCF INT4_ASYM (doc-assistant export; NPU INT4 channel-wise via OpenVINO GenAI) "
        "in chatqna-core · CPU/GPU/NPU"
    )
    assert gemma["installed"] is True
    npu = next(d for d in gemma["devices"] if d["device"] == "NPU")
    # The NPU LLM runs from its own export, which this cache does not have yet.
    assert npu["installed"] is False and npu["selectable"] is False and npu["reason"]
    gpu = next(d for d in gemma["devices"] if d["device"] == "GPU")
    assert gpu["installed"] is True and gpu["selectable"] is True
    phi = next(o for o in llm["options"] if o["id"] == "microsoft/Phi-3.5-mini-instruct")
    assert phi["card"] == (
        "microsoft/Phi-3.5-mini-instruct: 3.8B, Previous default; multilingual (EN, PL and ~20 more), "
        "OpenVINO (optimum-intel, INT8; NPU INT4 via OpenVINO GenAI) in chatqna-core · CPU/GPU/NPU"
    )
    assert phi["installed"] is False


def test_npu_llm_needs_npu_export(client, paths):
    from conftest import seed_model

    gemma = "google/gemma-4-E2B-it"
    checks = {c["id"]: c for c in client.get("/api/v1/prereq").json()["checks"]}
    assert "selected_models" not in checks
    resp = client.put("/api/v1/settings", json={"devices": {"llm": "NPU"}})
    assert resp.status_code == 422 and resp.json()["code"] == "model_not_installed"
    assert "NPU export" in resp.json()["message"]
    seed_model(paths["MODEL_CACHE_DIR"], gemma, npu=True)
    body = client.get("/api/v1/settings").json()
    llm = next(r for r in body["pipeline"] if r["stage"] == "llm")
    option = next(o for o in llm["options"] if o["id"] == gemma)
    assert next(d for d in option["devices"] if d["device"] == "NPU")["selectable"] is True


def test_default_devices_use_accelerators(client):
    body = client.get("/api/v1/settings").json()
    assert {r["stage"]: r["device"] for r in body["pipeline"]} == {"llm": "GPU", "embedding": "NPU", "reranker": "NPU"}


def test_prereq_warns_on_selected_device_not_seen(client, fakes):
    chatqna, _ = fakes
    chatqna.devices = ["CPU", "GPU"]
    checks = {c["id"]: c for c in client.get("/api/v1/prereq").json()["checks"]}
    assert checks["openvino_devices"]["status"] == "warn"
    assert "reranker on NPU" in checks["openvino_devices"]["detail"]


def test_question_text_never_logged(client, fakes, caplog):
    chatqna, metrics = fakes
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: len(chatqna.docs) == 1)
    secret = "zebra-classified-question-7731"
    with caplog.at_level(logging.DEBUG):
        ask(client, f"How to service {secret}?")
    assert secret not in caplog.text
    assert secret not in json.dumps(metrics.pushed)
    assert "Remove the cowling" not in caplog.text


def test_metrics_endpoints(client):
    latest = client.get("/api/v1/metrics/latest").json()
    assert latest["cpu"]["user"] == 12.5


def test_unplanned_restart_triggers_reindex(client, fakes):
    chatqna, _ = fakes
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: len(chatqna.docs) == 1)
    chatqna.restart()
    assert chatqna.docs == []
    wait_for(lambda: len(chatqna.docs) == 1, timeout=15)


def test_switch_keeps_persisted_index(client, fakes):
    chatqna, _ = fakes
    chatqna.persist_index = True
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: len(chatqna.docs) == 1)
    assert client.put("/api/v1/settings", json={"devices": {"embedding": "CPU"}}).status_code == 200
    wait_for(lambda: state(client).switcher.state["phase"] == "ready")
    assert chatqna.restarts == 1 and chatqna.uploads == 1
    assert client.get("/api/v1/documents").json()["documents"][0]["status"] == "indexed"


def test_embedding_change_reindexes_persisted_index(client, fakes, paths):
    from conftest import seed_model

    chatqna, _ = fakes
    chatqna.persist_index = True
    upload(client, ("m.pdf", make_pdf(2)))
    wait_for(lambda: len(chatqna.docs) == 1)
    seed_model(paths["MODEL_CACHE_DIR"], "ibm-granite/granite-embedding-125m-english")
    resp = client.put("/api/v1/settings", json={"models": {"embedding": "ibm-granite/granite-embedding-125m-english"}})
    assert resp.status_code == 200
    wait_for(lambda: state(client).switcher.state["phase"] == "ready")
    wait_for(lambda: chatqna.uploads == 2 and len(chatqna.docs) == 1)
