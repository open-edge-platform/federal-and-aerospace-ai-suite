# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Handheld User Documentation Assistant backend: FastAPI app on top of chatqna-core."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, File, HTTPException, Path, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

from . import architecture, bench_report, prereq_live
from . import chatqna_config as cc
from .ask import MAX_QUESTION_CHARS, AskService
from .benchmark import BenchCorpus, BenchmarkError, BenchmarkRunner
from .clients import ChatqnaClient, DockerProxyClient
from .config import AppConfig, load_config
from .db import Database
from .demo import Demo
from .events import Broadcaster
from .library import ChatqnaGate, Library
from .limits import MIME, LimitError
from .metrics import MetricsService
from .settings import DEVICES, LANGUAGES, RESTART_KEYS, STAGES, Catalog, SettingsError, SettingsStore
from .sse import encode
from .switcher import SwitchBusy, Switcher, base_devices
from .tokens import TokenCounter

VERSION = "2027.0.0"
KEEPALIVE_S = 15.0
UPLOAD_CHUNK = 1 << 20
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

log = logging.getLogger("docassist")


def setup_logging() -> None:
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # httpx logs full request URLs at INFO; keep them out of the log.
    logging.getLogger("httpx").setLevel(logging.WARNING)


@dataclass
class Services:
    cfg: AppConfig
    db: Database
    bus: Broadcaster
    catalog: Catalog
    settings: SettingsStore
    gate: ChatqnaGate
    chatqna: ChatqnaClient
    docker: DockerProxyClient
    metrics: MetricsService
    library: Library
    switcher: Switcher
    ask: AskService
    demo: Demo
    benchmark: BenchmarkRunner


def build_services(cfg: AppConfig, transports: dict[str, httpx.AsyncBaseTransport] | None = None) -> Services:
    transports = transports or {}
    db = Database(cfg.db_path)
    bus = Broadcaster()
    catalog = Catalog(cfg.config_dir, cfg.allow_experimental, cfg.model_cache_dir)
    settings = SettingsStore(cfg.config_dir, db, catalog, cfg.default_devices)
    gate = ChatqnaGate()
    gate.on_change = lambda state: bus.publish("status", {"chatqna": state})
    chatqna = ChatqnaClient(cfg.chatqna_url, cfg.ingest_timeout_s, transports.get("chatqna"))
    docker = DockerProxyClient(cfg.docker_proxy_url, cfg.chatqna_container, transports.get("docker"))
    metrics = MetricsService(cfg.metrics_url, cfg.metrics_host, cfg.metrics_poll_s, bus, transports.get("metrics"))
    library = Library(cfg.originals_dir, db, chatqna, settings, gate, bus)
    switcher = Switcher(
        chatqna_config_dir=cfg.chatqna_config_dir,
        settings=settings,
        catalog=catalog,
        prompts=cc.load_prompts(cfg.config_dir),
        chatqna=chatqna,
        docker=docker,
        gate=gate,
        library=library,
        bus=bus,
        metrics=metrics,
        db=db,
        ready_timeout_s=cfg.chatqna_ready_timeout_s,
    )
    ask = AskService(chatqna, gate, db, settings, metrics, TokenCounter(cfg.model_cache_dir))
    demo = Demo(cfg.config_dir, cfg.demo_dir, cfg.eval_dir, library)
    benchmark = BenchmarkRunner(
        db=db,
        bus=bus,
        settings=settings,
        catalog=catalog,
        switcher=switcher,
        chatqna=chatqna,
        gate=gate,
        metrics=metrics,
        tokens=TokenCounter(cfg.model_cache_dir),
        corpus=BenchCorpus(cfg.config_dir),
        version=VERSION,
    )
    return Services(
        cfg, db, bus, catalog, settings, gate, chatqna, docker, metrics, library, switcher, ask, demo, benchmark
    )


def host_allowed(host: str, allowed: frozenset[str]) -> bool:
    """IP literals and localhost cannot be DNS-rebound; other names must be listed in ALLOWED_HOSTS."""
    try:
        name = urlsplit(f"//{host}").hostname or ""
    except ValueError:
        return False
    if name == "localhost" or name in allowed:
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def create_app(cfg: AppConfig | None = None, transports: dict | None = None, background: bool = True) -> FastAPI:
    cfg = cfg or load_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = build_services(cfg, transports)
        cfg.originals_dir.mkdir(parents=True, exist_ok=True)
        app.state.s = s
        s.benchmark.recover()
        if background:
            s.library.start()
            s.metrics.start()
            await s.switcher.start()
        try:
            yield
        finally:
            await s.benchmark.stop()
            await s.switcher.stop()
            await s.library.stop()
            await s.metrics.stop()
            await s.chatqna.aclose()
            await s.docker.aclose()
            s.db.close()

    app = FastAPI(
        title="Handheld User Documentation Assistant",
        version=VERSION,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        # The API has no authentication: block DNS rebinding and cross-site writes (T-001).
        if request.url.path.startswith("/api/"):
            host = request.headers.get("host", "")
            if not host_allowed(host, cfg.allowed_hosts):
                return error(403, "host_not_allowed", "Unexpected Host header; add the name to ALLOWED_HOSTS")
            origin = request.headers.get("origin")
            if request.method in UNSAFE_METHODS and origin is not None and urlsplit(origin).netloc != host:
                return error(403, "cross_origin", "Cross-origin requests are not allowed")
        return await call_next(request)

    register_routes(app)
    return app


def svc(request: Request) -> Services:
    return request.app.state.s


def error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "message": message, **extra})


def sse_response(gen: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        gen, media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


async def bus_stream(
    s: Services, request: Request, events: set[str], initial: list[tuple[str, Any]]
) -> AsyncIterator[str]:
    with s.bus.subscribe() as queue:
        for event, data in initial:
            yield encode(event, data)
        while True:
            if await request.is_disconnected():
                return
            try:
                event, data = await asyncio.wait_for(queue.get(), KEEPALIVE_S)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            if event in events:
                yield encode(event, data)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)


class DemoLoadRequest(BaseModel):
    corpus: str | None = Field(default=None, max_length=64)


class BenchmarkStage(BaseModel):
    models: list[str] = Field(default_factory=list, max_length=20)
    devices: list[str] = Field(default_factory=list, max_length=3)


class BenchmarkRequest(BaseModel):
    preset: str = Field(default="quick", max_length=32)
    selection: dict[str, BenchmarkStage]


# PUT /api/v1/settings body. The schema fixes the shape (known keys only, JSON types);
# SettingsStore.validate stays the authority on values (ranges, allowlist, placements) so the
# UI keeps getting its specific error codes. Numbers accept floats so that, for example,
# max_tokens=100.5 reaches validate() and is reported as invalid_max_tokens.
Number = StrictInt | StrictFloat


class _Patch(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StagePatch(_Patch):
    llm: str | None = Field(default=None, max_length=200)
    embedding: str | None = Field(default=None, max_length=200)
    reranker: str | None = Field(default=None, max_length=200)


class LimitsPatch(_Patch):
    max_file_mb: Number | None = None
    max_pages_per_document: Number | None = None
    max_documents: Number | None = None
    max_total_pages: Number | None = None
    max_files_per_request: Number | None = None


class SettingsPatch(_Patch):
    profile: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)
    models: StagePatch | None = None
    devices: StagePatch | None = None
    max_tokens: Number | None = None
    min_relevance: Number | None = None
    limits: LimitsPatch | None = None


RUN_ID = re.compile(r"^[0-9a-f]{32}$")
DOC_ID = Path(pattern=r"^[0-9a-f]{12}$")
REPORTS = {
    "csv": ("text/csv; charset=utf-8", lambda run: bench_report.to_csv(run).encode()),
    "html": ("text/html; charset=utf-8", lambda run: bench_report.to_html(run).encode()),
}


def pipeline_table(s: Services) -> list[dict]:
    settings = s.settings.current()
    available = base_devices(s.switcher.devices) if s.switcher.devices else None
    rows = []
    for stage in STAGES:
        options = []
        for m in s.catalog.models_for(stage):
            installed = s.catalog.installed(m["id"])
            devices = []
            for device in DEVICES:
                cell = s.catalog.placement(m["id"], device)
                present = available is None or device in available
                on_device = installed and s.catalog.installed(m["id"], device)
                devices.append(
                    {
                        "device": device,
                        "status": cell["status"],
                        "reason": cell.get("reason"),
                        "present": present,
                        "installed": on_device,
                        "selectable": s.catalog.selectable(m["id"], device) and present and on_device,
                    }
                )
            xpus = "/".join(d["device"] for d in devices if d["status"] in ("validated", "expected"))
            options.append(
                {
                    "id": m["id"],
                    "params": m["params"],
                    "use": m["use"],
                    "backend": m["backend"],
                    "license": m["license"],
                    "revision": m["revision"],
                    "languages": m.get("languages"),
                    "card": f"{m['id']}: {m['params']}, {m['use']}, {m['backend']} · {xpus}",
                    "devices": devices,
                    "installed": installed,
                }
            )
        rows.append(
            {
                "stage": stage,
                "model": settings["models"][stage],
                "device": settings["devices"][stage],
                "options": options,
            }
        )
    return rows


def register_routes(app: FastAPI) -> None:
    @app.get("/api/v1/health")
    async def health(request: Request):
        s = svc(request)
        return {"status": "ok", "version": VERSION, "chatqna": s.gate.state}

    @app.get("/api/v1/status")
    async def status(request: Request):
        s = svc(request)
        return {
            "version": VERSION,
            "chatqna": s.gate.state,
            "switch": s.switcher.state,
            "library": s.library.summary(),
            "ephemeral": s.cfg.ephemeral,
            "language": s.settings.current()["language"],
            "demo_available": s.demo.status()["available"],
        }

    @app.get("/api/v1/events")
    async def events(request: Request):
        s = svc(request)
        active = s.benchmark.get(s.benchmark.active_id) if s.benchmark.active_id else {"id": None}
        initial = [
            ("status", {"chatqna": s.gate.state}),
            ("switch", s.switcher.state),
            ("library", s.library.summary()),
            ("benchmark", active),
        ]
        return sse_response(bus_stream(s, request, {"status", "switch", "library", "document", "benchmark"}, initial))

    # documents ---------------------------------------------------------------
    @app.get("/api/v1/documents")
    async def list_documents(request: Request):
        s = svc(request)
        return {"documents": s.library.documents(), "summary": s.library.summary()}

    @app.post("/api/v1/documents")
    async def upload(request: Request, files: list[UploadFile] = File(...)):
        s = svc(request)
        limits = s.settings.limits()
        if len(files) > limits["max_files_per_request"]:
            return error(
                413, "too_many_files", f"At most {limits['max_files_per_request']} files per upload", limits=limits
            )
        accepted, rejected = [], []
        max_bytes = limits["max_file_mb"] * 1024 * 1024
        for upload_file in files:
            name = upload_file.filename or "document"
            tmp = s.library.new_tmp_path()
            size = 0
            too_large = False
            with tmp.open("wb") as out:
                while chunk := await upload_file.read(UPLOAD_CHUNK):
                    size += len(chunk)
                    if size > max_bytes:
                        too_large = True
                        break
                    out.write(chunk)
            if too_large:
                tmp.unlink(missing_ok=True)
                rejected.append(
                    {
                        "name": name,
                        "code": "file_too_large",
                        "message": f"The file is larger than {limits['max_file_mb']} MB",
                        "status": 413,
                    }
                )
                continue
            try:
                accepted.append(await s.library.add_file(tmp, name))
            except LimitError as exc:
                rejected.append({"name": name, **exc.as_dict(), "status": exc.http_status})
        body = {"accepted": accepted, "rejected": rejected, "limits": limits}
        if rejected and not accepted:
            return JSONResponse(
                status_code=rejected[0]["status"],
                content={**body, "code": rejected[0]["code"], "message": rejected[0]["message"]},
            )
        return body

    @app.delete("/api/v1/documents/{doc_id}")
    async def delete_document(request: Request, doc_id: str = DOC_ID):
        s = svc(request)
        if not await s.library.delete(doc_id):
            return error(404, "not_found", "No such document")
        return {"deleted": doc_id}

    @app.post("/api/v1/documents/{doc_id}/retry")
    async def retry_document(request: Request, doc_id: str = DOC_ID):
        doc = svc(request).library.retry(doc_id)
        return doc if doc else error(404, "not_found", "No such document")

    @app.delete("/api/v1/documents")
    async def purge(request: Request, confirm: bool = False):
        if not confirm:
            return error(400, "confirm_required", "Add ?confirm=true to delete every document")
        await svc(request).library.purge()
        return {"purged": True}

    @app.get("/api/v1/documents/{doc_id}/file")
    async def document_file(request: Request, doc_id: str = DOC_ID):
        s = svc(request)
        doc = s.db.get_document(doc_id)
        if not doc:
            return error(404, "not_found", "No such document")
        path = s.library.original_path(doc)
        if not path.is_file():
            return error(404, "not_found", "The original file is missing")
        return FileResponse(
            path,
            media_type=MIME[doc["kind"]],
            headers={
                "Content-Disposition": "inline",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "sandbox; default-src 'none'",
                "Cache-Control": "private, no-store",
            },
        )

    # ask ----------------------------------------------------------------------
    @app.post("/api/v1/ask")
    async def ask(body: AskRequest, request: Request):
        s = svc(request)
        if not body.question.strip():
            return error(422, "empty_question", "Type a question")
        if s.gate.state == "benchmarking":
            return error(409, "benchmark_running", "A benchmark is running; try again when it has finished")
        if s.gate.state == "switching" or s.switcher.busy:
            return error(409, "switching", "Settings are being applied; try again when the pipeline is ready")
        if s.gate.state != "ready":
            return error(503, "chatqna_" + s.gate.state, "The answer service is not ready yet")
        return sse_response(s.ask.stream(body.question.strip()))

    # settings -----------------------------------------------------------------
    @app.get("/api/v1/settings")
    async def get_settings(request: Request):
        s = svc(request)
        return {
            "settings": s.settings.current(),
            "limits": s.settings.limits(),
            "defaults": s.settings.defaults,
            "restart_keys": list(RESTART_KEYS),
            "languages": list(LANGUAGES),
            "pipeline": pipeline_table(s),
            "devices_available": s.switcher.devices,
            "allow_experimental": s.cfg.allow_experimental,
            "switch": s.switcher.state,
            "history": s.switcher.history()[-10:],
        }

    @app.put("/api/v1/settings")
    async def put_settings(body: SettingsPatch, request: Request):
        s = svc(request)
        try:
            return await s.switcher.apply(body.model_dump(exclude_unset=True))
        except SettingsError as exc:
            return error(422, exc.code, exc.message)
        except SwitchBusy:
            if s.benchmark.active_id:
                return error(
                    409, "benchmark_running", "A benchmark is running; settings can change when it has finished"
                )
            return error(409, "switching", "A pipeline change is already in progress")

    # benchmarks -----------------------------------------------------------------
    @app.get("/api/v1/benchmarks/options")
    async def benchmark_options(request: Request):
        return svc(request).benchmark.options()

    @app.get("/api/v1/benchmarks")
    async def benchmark_list(request: Request):
        s = svc(request)
        return {"runs": s.benchmark.list(), "active": s.benchmark.active_id}

    @app.post("/api/v1/benchmarks", status_code=202)
    async def benchmark_start(body: BenchmarkRequest, request: Request):
        s = svc(request)
        selection = {
            stage: choice.model_dump() for stage, choice in body.selection.items() if choice.models or choice.devices
        }
        try:
            return await s.benchmark.start(selection, body.preset)
        except BenchmarkError as exc:
            return error(exc.status, exc.code, exc.message)
        except SwitchBusy:
            return error(409, "switching", "A pipeline change is already in progress")

    def run_or_404(s: Services, run_id: str, samples: bool = False) -> dict | None:
        return s.benchmark.get(run_id, samples=samples) if RUN_ID.match(run_id) else None

    @app.get("/api/v1/benchmarks/{run_id}")
    async def benchmark_get(run_id: str, request: Request):
        run = run_or_404(svc(request), run_id)
        return run if run else error(404, "not_found", "No such benchmark run")

    @app.post("/api/v1/benchmarks/{run_id}/cancel")
    async def benchmark_cancel(run_id: str, request: Request):
        s = svc(request)
        if not run_or_404(s, run_id):
            return error(404, "not_found", "No such benchmark run")
        if not s.benchmark.cancel(run_id):
            return error(409, "not_running", "This run is not running")
        return {"cancelling": run_id}

    @app.delete("/api/v1/benchmarks/{run_id}")
    async def benchmark_delete(run_id: str, request: Request):
        s = svc(request)
        try:
            if not RUN_ID.match(run_id) or not s.benchmark.delete(run_id):
                return error(404, "not_found", "No such benchmark run")
        except BenchmarkError as exc:
            return error(exc.status, exc.code, exc.message)
        return {"deleted": run_id}

    @app.get("/api/v1/benchmarks/{run_id}/report.{fmt}")
    async def benchmark_report(run_id: str, fmt: str, request: Request):
        if fmt not in REPORTS:
            return error(404, "not_found", "Reports are csv or html")
        run = run_or_404(svc(request), run_id, samples=True)
        if not run:
            return error(404, "not_found", "No such benchmark run")
        media_type, render = REPORTS[fmt]
        body = await asyncio.to_thread(render, run)
        return Response(
            body,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="benchmark-{run_id[:8]}.{fmt}"',
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
                "Cache-Control": "private, no-store",
            },
        )

    # metrics --------------------------------------------------------------------
    @app.get("/api/v1/metrics/latest")
    async def metrics_latest(request: Request):
        return svc(request).metrics.latest

    @app.get("/api/v1/metrics/history")
    async def metrics_history(request: Request):
        return {"samples": list(svc(request).metrics.history)}

    @app.get("/api/v1/metrics/stream")
    async def metrics_stream(request: Request):
        s = svc(request)
        return sse_response(bus_stream(s, request, {"metrics"}, [("metrics", s.metrics.latest)]))

    # prerequisites / architecture / demo -----------------------------------------
    @app.get("/api/v1/prereq")
    async def prereq(request: Request):
        s = svc(request)
        current = s.settings.current()
        selected = {model: current["devices"][stage] for stage, model in current["models"].items()}
        missing = [m["id"] for m in s.catalog.models if not s.catalog.installed(m["id"])]
        selected_missing = [m for m, device in selected.items() if not s.catalog.installed(m, device)]
        return await prereq_live.container_checks(
            data_dir=s.cfg.data_dir,
            model_cache=s.cfg.model_cache_dir,
            chatqna=s.chatqna,
            docker=s.docker,
            metrics=s.metrics,
            gate_state=s.gate.state,
            host_report=s.cfg.host_report,
            indexing=s.library.summary()["indexing"] is not None,
            selected_missing=selected_missing,
            optional_missing=[m for m in missing if m not in selected],
            selected_devices=current["devices"],
        )

    @app.get("/api/v1/architecture")
    async def get_architecture(request: Request):
        s = svc(request)
        if not s.cfg.compose_file.is_file():
            raise HTTPException(404, "compose file not mounted")
        return architecture.build(
            architecture.load_compose(s.cfg.compose_file),
            s.catalog,
            s.settings.current(),
            architecture.load_env_file(s.cfg.config_dir / "images.env"),
        )

    @app.get("/api/v1/demo")
    async def demo_status(request: Request):
        return svc(request).demo.status()

    @app.post("/api/v1/demo/load")
    async def demo_load(body: DemoLoadRequest, request: Request):
        s = svc(request)
        if not s.demo.status()["available"]:
            return error(404, "demo_not_prepared", "Run `make demo-prereq` first")
        try:
            return {"results": await s.demo.load(body.corpus)}
        except KeyError:
            return error(422, "unknown_corpus", "Unknown demo corpus")

    @app.get("/api/v1/demo/questions")
    async def demo_questions(request: Request, language: str | None = Query(default=None, max_length=8)):
        return {"questions": svc(request).demo.questions(language)}


setup_logging()
app = create_app()
