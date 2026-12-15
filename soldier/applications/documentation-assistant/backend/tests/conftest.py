# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Shared fixtures: an app wired to in-memory fakes of chatqna-core, the socket proxy and metrics-manager."""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import sys
import threading
import time
import zipfile
from pathlib import Path

import httpx
import pytest
import yaml

BACKEND = Path(__file__).resolve().parents[1]
APP_DIR = BACKEND.parent
sys.path.insert(0, str(BACKEND))


# --- documents ----------------------------------------------------------------


def make_pdf(pages: int = 3, text: bool = True, words: str = "Remove the cowling and inspect the firewall") -> bytes:
    """Minimal valid PDF with one text line per page (or blank pages)."""
    objects: list[bytes] = []
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(pages))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i in range(pages):
        content = f"BT /F1 12 Tf 72 720 Td ({words} page {i + 1}) Tj ET".encode() if text else b""
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {5 + 2 * i} 0 R >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_docx(text: str = "Torque the bolts to 25 in-lb.", pages: int | None = 2) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr(
            "word/document.xml", f"<w:document><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
        )
        if pages:
            zf.writestr("docProps/app.xml", f"<Properties><Pages>{pages}</Pages></Properties>")
    return buf.getvalue()


# --- fakes ----------------------------------------------------------------------


class FakeChatqna:
    def __init__(self, config_dir: Path):
        self.config_dir = config_dir
        self.docs: list[str] = []
        self.healthy = True
        self.started_at = "2026-01-01T00:00:00Z"
        self.restarts = 0
        self.fail_start_if = None  # callable(config) -> bool
        self.status = "running"
        self.answer = (
            "1. Remove the cowling [S1].\n2. WARNING: Disconnect the battery first [S2].\n3. Inspect the firewall [S1]."
        )
        self.top_score = 0.9
        self.sources_first = False  # chatqna-core patch 0002 order
        self.chat_calls = 0
        self.upload_error: str | None = None
        self.upload_hold: threading.Event | None = None  # uploads wait until set
        self.devices = ["CPU", "GPU", "NPU"]
        # Like chatqna-core with INDEX_DIR: the index is saved on every change and reloaded on
        # restart unless the embedding settings changed or the config sets INDEX_DIR to "".
        self.persist_index = False
        self.saved_index: tuple[dict, list[str]] | None = None
        self.running_config: dict | None = None
        self.uploads = 0

    def config(self) -> dict:
        path = self.config_dir / "config.yaml"
        return yaml.safe_load(path.read_text()) if path.is_file() else {}

    def _settings(self) -> dict:
        if self.running_config is None:
            self.running_config = self.config()
        return self.running_config.get("model_settings", {})

    def _fingerprint(self) -> dict:
        return {k: v for k, v in self._settings().items() if k.startswith("EMBEDDING_")}

    def _persisting(self) -> bool:
        return self.persist_index and self._settings().get("INDEX_DIR") != ""

    def _save_index(self) -> None:
        if self._persisting():
            self.saved_index = (self._fingerprint(), list(self.docs)) if self.docs else None

    def restart(self) -> None:
        self.restarts += 1
        self.running_config = self.config()
        self.docs = []
        if self._persisting() and self.saved_index:
            if self.saved_index[0] == self._fingerprint():
                self.docs = list(self.saved_index[1])
            else:
                self.saved_index = None
        self.started_at = f"2026-01-01T00:00:{self.restarts:02d}Z"
        if self.fail_start_if and self.fail_start_if(self.config()):
            self.healthy = False
            self.status = "exited"
        else:
            self.healthy = True
            self.status = "running"

    def sources(self) -> list[dict]:
        out = []
        for n, name in enumerate(self.docs[:2], start=1):
            out.append(
                {
                    "id": f"S{n}",
                    "source": name,
                    "page": 2 + n,
                    "page_label": f"8-{n}",
                    "snippet": "snippet text",
                    "relevance_score": self.top_score / n,
                }
            )
        return out

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if not self.healthy:
            raise httpx.ConnectError("down", request=request)
        if path == "/health":
            return httpx.Response(200, json={"status": "Success"})
        if path == "/devices":
            return httpx.Response(200, json={"devices": self.devices})
        if path == "/documents" and request.method == "GET":
            return httpx.Response(200, json={"status": "Success", "metadata": {"documents": list(self.docs)}})
        if path == "/documents" and request.method == "POST":
            if self.upload_error:
                return httpx.Response(500, json={"detail": self.upload_error})
            if self.upload_hold is not None:
                return self._held_upload(request)
            return self._accept_upload(request)
        if path == "/documents" and request.method == "DELETE":
            if request.url.params.get("delete_all") == "true":
                self.docs = []
            else:
                name = request.url.params.get("document")
                self.docs = [d for d in self.docs if d != name]
            self._save_index()
            return httpx.Response(204)
        if path == "/chat":
            self.chat_calls += 1
            chunks = []
            for line in self.answer.split("\n"):
                for word in line.split(" "):
                    chunks.append(word + " ")
                chunks.append("\n")
            frames = "".join("".join(f"data: {part}\n" for part in c.split("\n")) + "\n" for c in chunks)
            sources = f"event: sources\ndata: {json.dumps({'sources': self.sources()})}\n\n"
            frames = sources + frames if self.sources_first else frames + sources
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=frames.encode())
        return httpx.Response(404)

    def _accept_upload(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        marker = b'filename="'
        start = body.index(marker) + len(marker)
        name = body[start : body.index(b'"', start)].decode()
        self.docs.append(name)
        self.uploads += 1
        self._save_index()
        return httpx.Response(200, json={"status": "Success", "metadata": {"documents": [name]}})

    async def _held_upload(self, request: httpx.Request) -> httpx.Response:
        while not self.upload_hold.is_set():
            await asyncio.sleep(0.01)
        return self._accept_upload(request)

    def docker_handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/restart") and request.method == "POST":
            self.restart()
            return httpx.Response(204)
        if request.url.path.endswith("/json"):
            return httpx.Response(
                200,
                json={
                    "State": {
                        "Status": self.status,
                        "Running": self.status == "running",
                        "Restarting": False,
                        "ExitCode": 0 if self.healthy else 1,
                        "StartedAt": self.started_at,
                        "OOMKilled": False,
                    }
                },
            )
        return httpx.Response(403)


def metrics_payload(now: float | None = None, **overrides) -> dict:
    ts = int((now or time.time()) * 1e9)

    def s(name, value, **tags):
        return {
            f"{name}{{{','.join(f'{k}={v}' for k, v in sorted(tags.items()))}}}": {
                "name": name,
                "tags": {"host": "doc-assistant", **tags},
                "fields": {"value": value},
                "timestamp": ts,
            }
        }

    series = {}
    for item in (
        s("cpu_usage_user", 12.5, cpu="cpu-total"),
        s("cpu_usage_system", 3.5, cpu="cpu-total"),
        s("cpu_usage_idle", 84.0, cpu="cpu-total"),
        s("cpu_frequency_avg_frequency_hz", 3.1e9),
        s("temp_temp", 55.0, sensor="coretemp_package_id_0"),
        s("mem_used", 8 * 2**30),
        s("mem_total", 32 * 2**30),
        s("mem_used_percent", 25.0),
        s("gpu_engine_usage_usage", 40.0, engine="rcs"),
        s("gpu_engine_usage_usage", 70.0, engine="ccs"),
        s("gpu_frequency_cur_freq_hz", 2.05e9, type="cur_freq"),
        s("gpu_power_power_w", 9.5, type="gpu_cur_power"),
        s("gpu_power_power_w", 21.0, type="pkg_cur_power"),
        s("npu_utilization", 0.0),
        s("npu_power_w", -1),
        s("npu_frequency_hz", 1.85e9),
    ):
        series.update(item)
    series.update(overrides)
    return {"metrics": series}


class FakeMetrics:
    def __init__(self):
        self.pushed: list[dict] = []
        self.up = True

    def handler(self, request: httpx.Request) -> httpx.Response:
        if not self.up:
            raise httpx.ConnectError("down", request=request)
        if request.method == "POST":
            self.pushed.append(json.loads(request.read()))
            return httpx.Response(202, json={"accepted": 1})
        return httpx.Response(200, json=metrics_payload())


# --- app fixtures -------------------------------------------------------------


def seed_model(cache: Path, model_id: str, npu: bool = False) -> None:
    """Marks a model as installed the way `make prereq` leaves it (HF snapshot ref + OpenVINO IR).

    `npu=True` also adds the LLM's NPU export (`<id>/npu`).
    """
    (cache / model_id).mkdir(parents=True, exist_ok=True)
    (cache / model_id / "openvino_model.xml").write_text("<xml/>")
    if npu:
        from app.settings import NPU_EXPORT_DIR, NPU_EXPORT_FILES

        (cache / model_id / NPU_EXPORT_DIR).mkdir(exist_ok=True)
        for name in NPU_EXPORT_FILES:
            (cache / model_id / NPU_EXPORT_DIR / name).write_text("x")
    ref = cache / ("models--" + model_id.replace("/", "--")) / "refs" / "main"
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_text("0" * 40)


@pytest.fixture
def paths(tmp_path, monkeypatch):
    config = tmp_path / "config"
    shutil.copytree(APP_DIR / "config", config)
    dirs = {
        "DATA_DIR": tmp_path / "data",
        "CONFIG_DIR": config,
        "CHATQNA_CONFIG_DIR": tmp_path / "chatqna-config",
        "MODEL_CACHE_DIR": tmp_path / "models",
        "DEMO_DIR": tmp_path / "demo",
        "EVAL_DIR": APP_DIR / "eval",
        "COMPOSE_FILE_PATH": APP_DIR / "compose" / "compose.yaml",
        "HOST_REPORT": tmp_path / "host" / "prereq-host.json",
    }
    for key, value in dirs.items():
        monkeypatch.setenv(key, str(value))
    for model in yaml.safe_load((config / "models.yaml").read_text())["models"]:
        if model.get("seed") == "default":
            seed_model(dirs["MODEL_CACHE_DIR"], model["id"])
    monkeypatch.setenv("DEFAULT_LLM_DEVICE", "GPU")
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    monkeypatch.delenv("PREREQ_INJECT_FAIL", raising=False)
    return dirs


@pytest.fixture
def fakes(paths):
    return FakeChatqna(paths["CHATQNA_CONFIG_DIR"]), FakeMetrics()


@pytest.fixture
def client(paths, fakes):
    from fastapi.testclient import TestClient

    from app.config import load_config
    from app.main import create_app

    chatqna, metrics = fakes
    transports = {
        "chatqna": httpx.MockTransport(chatqna.handler),
        "docker": httpx.MockTransport(chatqna.docker_handler),
        "metrics": httpx.MockTransport(metrics.handler),
    }
    app = create_app(load_config(), transports=transports)
    with TestClient(app) as c:
        s = app.state.s
        s.switcher.health_interval_s = 0.02
        wait_for(lambda: s.gate.state == "ready")
        yield c


def wait_for(predicate, timeout: float = 5.0, interval: float = 0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError("condition not met in time")
