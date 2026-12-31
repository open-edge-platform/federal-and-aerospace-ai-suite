# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Fixtures for the ground-station tests: the real FastAPI app, with fake UAV host, mediamtx and VSS servers."""

import asyncio
import socket
import sys

import pytest

from lib import fakes, gs


class _AsyncioWith:
    """The asyncio module with some attributes replaced, installed as one backend module's `asyncio` only."""

    def __init__(self, **overrides):
        self.__dict__.update(overrides)

    def __getattr__(self, name):
        return getattr(asyncio, name)


def _backend_modules():
    return (sys.modules[m] for m in ("main", "uav_naming", "vss_live_sync", "vss_search", "caption_log"))


def _clear_backend_tables():
    main, naming, sync, search, captions = _backend_modules()
    for table in (
        main._sessions,
        naming._registry,
        naming._known,
        sync._hosts,
        sync._recreated_at,
        sync._last_running,
        search._thumbnail_cache,
        search._preview_locks,
        captions._subscribers,
    ):
        table.clear()


def _isolate_backend_globals(monkeypatch):
    """Scalars the tests or the code under test reassign are restored afterwards; asyncio primitives are fresh."""
    main, _naming, sync, search, captions = _backend_modules()
    monkeypatch.setattr(main, "_active_host", None)
    monkeypatch.setattr(sync, "_detector", sync._detector)
    monkeypatch.setattr(sync, "_priority_host", None)
    monkeypatch.setattr(sync, "_task", None)
    monkeypatch.setattr(sync, "_capacity", {"limit": sync.LIVE_STREAM_MAX, "active": 0})
    # asyncio primitives bind to the first event loop that waits on them; every test runs its own loop.
    monkeypatch.setattr(sync, "_kick", asyncio.Event())
    monkeypatch.setattr(sync, "_lock", asyncio.Lock())
    monkeypatch.setattr(search, "_preview_slots", asyncio.Semaphore(2))
    monkeypatch.setattr(captions, "_lock", None)
    monkeypatch.setattr(captions, "_gc_task", None)


@pytest.fixture(scope="session")
def gs_main():
    pytest.importorskip("fastapi")
    return gs.load()


@pytest.fixture(autouse=True)
def backend_state(request, monkeypatch):
    """Every test that can reach the backend starts and ends with its global state empty."""
    if "gs_main" in request.fixturenames:
        request.getfixturevalue("gs_main")
    loaded = gs.load.cache_info().currsize > 0
    if loaded:
        _clear_backend_tables()
        _isolate_backend_globals(monkeypatch)
    yield
    if loaded:
        _clear_backend_tables()


@pytest.fixture
def client(gs_main, monkeypatch):
    """TestClient without startup events (the keep-warm loop would try to reach real hosts); `client.noted` records note_active calls."""
    from fastapi.testclient import TestClient

    monkeypatch.chdir(gs.BACKEND)  # StaticFiles(directory="static") is resolved against the working directory on every request
    noted = []

    async def note_active(host, camera, topic):
        noted.append((host, camera, topic))

    monkeypatch.setattr(gs_main.caption_log, "note_active", note_active)
    test_client = TestClient(gs_main.app)
    test_client.noted = noted
    return test_client


def _shared(server):
    """Start `server` once; `reset()` restores its own routes and forgets what the previous test sent and added."""
    base = list(server.routes)

    def reset():
        server.routes[:] = base
        server.requests.clear()
        if isinstance(server, fakes.FakeDlsps):
            server.instances.clear()
        return server

    server.reset = reset
    return server.start()


@pytest.fixture(scope="session")
def _uav_server():
    server = _shared(fakes.FakeDlsps())
    yield server
    server.stop()


@pytest.fixture(scope="session")
def _mediamtx_server():
    server = _shared(fakes.FakeServer())
    yield server
    server.stop()


@pytest.fixture
def uav(gs_main, monkeypatch, _uav_server):
    """A fake UAV host (DL Streamer Pipeline Server behind nginx); the backend talks to it instead of https://<host>."""
    monkeypatch.setattr(gs_main, "_remote_base", lambda host: _uav_server.url)
    return _uav_server.reset()


@pytest.fixture
def mediamtx(gs_main, monkeypatch, _mediamtx_server):
    """A fake mediamtx control API."""
    monkeypatch.setattr(gs_main, "MEDIAMTX_API_BASE", _mediamtx_server.url)
    return _mediamtx_server.reset()


@pytest.fixture(scope="session")
def refused_port():
    """A local TCP port that refuses connections: bound but never listening, so no other process can take it meanwhile."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        yield sock.getsockname()[1]


@pytest.fixture(scope="session")
def refused_url(refused_port):
    return f"http://127.0.0.1:{refused_port}"


@pytest.fixture
def patch_asyncio(monkeypatch):
    """patch_asyncio(module, sleep=...) replaces asyncio attributes as seen by one backend module, never the real asyncio module."""

    def install(module, **overrides):
        monkeypatch.setattr(module, "asyncio", _AsyncioWith(**overrides))

    return install
