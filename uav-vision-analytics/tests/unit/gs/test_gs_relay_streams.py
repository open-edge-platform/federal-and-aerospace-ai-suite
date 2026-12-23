# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GS-05..07: the H.264 relay (mediamtx) and the metrics streams the dashboard proxies."""
import json

import pytest

from lib import fakes, gs

gs.load()
import uav_naming  # noqa: E402

HOST = "10.0.0.5"


def params(camera="uav-front-camera"):
    return {"host": HOST, "camera": camera}


# ── relay path ────────────────────────────────────────────────────────────────

def test_relay_path_is_created_when_it_does_not_exist_yet(client, mediamtx):
    created = []
    mediamtx.add("PATCH", r"/v3/config/paths/patch/.+", (404, {}))
    mediamtx.add("POST", r"/v3/config/paths/add/.+", lambda path, q, body: created.append((path, body)) or (200, {}))
    response = client.post("/api/relay-path", params=params())
    name = f"relay-{uav_naming.host_tag(HOST)}-uav-front-camera"
    assert response.status_code == 200 and response.json() == {"path": name}
    assert [m for m, *_ in mediamtx.requests] == ["PATCH", "POST"]
    path, body = created[0]
    assert path == f"/v3/config/paths/add/{name}"
    assert body == {"source": f"rtsp://{HOST}:8555/uav-front-camera", "sourceOnDemand": True, "rtspTransport": "tcp",
                    "sourceOnDemandStartTimeout": "60s", "sourceOnDemandCloseAfter": "60s"}


def test_relay_path_is_patched_when_it_exists(client, mediamtx):
    mediamtx.add("PATCH", r"/v3/config/paths/patch/.+", (200, {}))
    assert client.post("/api/relay-path", params=params()).status_code == 200
    assert [m for m, *_ in mediamtx.requests] == ["PATCH"]


def test_the_relay_pulls_over_tcp_on_demand_with_generous_timeouts(client, mediamtx):
    """The UAV's encoder is rebuilt on every connect and can take longer than mediamtx's 10 s default."""
    mediamtx.add("PATCH", r"/v3/config/paths/patch/.+", (200, {}))
    client.post("/api/relay-path", params=params())
    body = mediamtx.requests[0][3]
    assert body["rtspTransport"] == "tcp" and body["sourceOnDemand"] is True
    assert body["sourceOnDemandStartTimeout"] == body["sourceOnDemandCloseAfter"] == "60s"


def test_the_relay_source_uses_the_remote_rtsp_port(client, mediamtx, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "REMOTE_RTSP_PORT", 9555)
    mediamtx.add("PATCH", r"/v3/config/paths/patch/.+", (200, {}))
    client.post("/api/relay-path", params=params("cam"))
    assert mediamtx.requests[0][3]["source"] == f"rtsp://{HOST}:9555/cam"


def test_two_uavs_with_the_same_camera_get_separate_relay_paths(client, mediamtx):
    mediamtx.add("PATCH", r"/v3/config/paths/patch/.+", (200, {}))
    first = client.post("/api/relay-path", params={"host": "10.0.0.5", "camera": "front"}).json()["path"]
    second = client.post("/api/relay-path", params={"host": "10.0.0.6", "camera": "front"}).json()["path"]
    assert first != second


def test_relay_path_when_mediamtx_is_down_is_a_502(client, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "MEDIAMTX_API_BASE", "http://127.0.0.1:9")
    response = client.post("/api/relay-path", params=params())
    assert response.status_code == 502 and "Cannot configure local mediamtx relay" in response.json()["detail"]


def test_relay_path_when_mediamtx_refuses_is_a_502(client, mediamtx):
    mediamtx.add("PATCH", r"/v3/config/paths/patch/.+", (500, {}))
    assert client.post("/api/relay-path", params=params()).status_code == 502


# ── relay status ──────────────────────────────────────────────────────────────

def test_status_of_a_path_that_was_never_configured_is_not_an_error(client, mediamtx):
    mediamtx.add("GET", r"/v3/paths/get/.+", (404, {}))
    data = client.get("/api/relay-status", params=params()).json()
    assert data["exists"] is False and data["ready"] is False and data["path"].startswith("relay-")


@pytest.mark.parametrize("ready", [True, False])
def test_status_reports_whether_the_stream_is_ready(client, mediamtx, ready):
    mediamtx.add("GET", r"/v3/paths/get/.+", (200, {"ready": ready}))
    data = client.get("/api/relay-status", params=params()).json()
    assert data["exists"] is True and data["ready"] is ready


def test_status_when_mediamtx_is_down(client, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "MEDIAMTX_API_BASE", "http://127.0.0.1:9")
    assert client.get("/api/relay-status", params=params()).status_code == 502


# ── metrics streams ───────────────────────────────────────────────────────────

FRAME = b'data: {"timestamp": 1, "metrics": [{"name": "cpu_usage", "value": 12}]}\n\n'


def test_the_uav_metrics_stream_is_relayed_unchanged(client, uav):
    uav.add("GET", r"/metrics/stream", (200, FRAME))
    response = client.get("/api/metrics-stream", params={"host": HOST})
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
    assert response.content == FRAME


def test_an_upstream_error_becomes_an_error_event(client, uav):
    uav.add("GET", r"/metrics/stream", (502, b"bad"))
    text = client.get("/api/metrics-stream", params={"host": HOST}).text
    assert text.startswith("event: error") and json.loads(text.split("data: ", 1)[1])["status"] == 502


def test_an_unreachable_uav_becomes_an_error_event(client, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "_remote_base", lambda host: "http://127.0.0.1:9")
    assert client.get("/api/metrics-stream", params={"host": HOST}).text.startswith("event: error")


def test_the_local_metrics_stream_is_relayed_from_the_ground_stations_own_manager(client, gs_main, monkeypatch):
    server = fakes.FakeServer().start()
    server.add("GET", r"/metrics/stream", (200, FRAME))
    monkeypatch.setattr(gs_main, "LOCAL_METRICS_MANAGER_BASE", server.url)
    try:
        assert client.get("/api/local-metrics-stream").content == FRAME
    finally:
        server.stop()


def test_the_local_metrics_stream_reports_a_missing_manager(client, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "LOCAL_METRICS_MANAGER_BASE", "http://127.0.0.1:9")
    assert client.get("/api/local-metrics-stream").text.startswith("event: error")


# ── captions stream ───────────────────────────────────────────────────────────

def test_captions_stream_without_a_broker_is_a_502_naming_the_broker(client, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "REMOTE_MQTT_PORT", 9)
    response = client.get("/api/captions-stream-multi", params={"host": "127.0.0.1", "topics": "uav/caption/a,uav/caption/b"})
    assert response.status_code == 502 and "Cannot reach MQTT broker at 127.0.0.1:9" in response.json()["detail"]
