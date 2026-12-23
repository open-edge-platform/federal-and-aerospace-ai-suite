# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Fixtures for the ground-station tests: the real FastAPI app, with fake UAV host, mediamtx and VSS servers."""
import pytest

from lib import fakes, gs


@pytest.fixture(scope="session")
def gs_main():
    pytest.importorskip("fastapi")
    return gs.load()


@pytest.fixture
def client(gs_main, monkeypatch):
    """TestClient without startup events (the keep-warm loop would try to reach real hosts)."""
    from fastapi.testclient import TestClient

    monkeypatch.chdir(gs.BACKEND)           # StaticFiles(directory="static") is relative to the working directory
    gs_main._sessions.clear()
    monkeypatch.setattr(gs_main, "_active_host", None)
    noted = []

    async def note_active(host, camera, topic):
        noted.append((host, camera, topic))

    monkeypatch.setattr(gs_main.caption_log, "note_active", note_active)
    test_client = TestClient(gs_main.app)
    test_client.noted = noted
    yield test_client
    gs_main._sessions.clear()


@pytest.fixture
def uav(gs_main, monkeypatch):
    """A fake UAV host (DL Streamer Pipeline Server behind nginx); the backend talks to it instead of https://<host>."""
    server = fakes.FakeDlsps().start()
    monkeypatch.setattr(gs_main, "_remote_base", lambda host: server.url)
    yield server
    server.stop()


@pytest.fixture
def mediamtx(gs_main, monkeypatch):
    server = fakes.FakeServer().start()
    monkeypatch.setattr(gs_main, "MEDIAMTX_API_BASE", server.url)
    yield server
    server.stop()
