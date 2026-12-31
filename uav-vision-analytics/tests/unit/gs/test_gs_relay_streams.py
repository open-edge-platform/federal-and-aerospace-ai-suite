# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The H.264 relay (mediamtx) and the metrics streams the dashboard proxies."""

import json

import pytest

from lib import gs

gs.load()
import uav_naming  # noqa: E402

HOST = "10.0.0.5"


PATCH_PATH = r"/v3/config/paths/patch/.+"
ADD_PATH = r"/v3/config/paths/add/.+"
GET_PATH = r"/v3/paths/get/.+"


def params(camera="uav-front-camera"):
    return {"host": HOST, "camera": camera}


def relay_name(camera="uav-front-camera"):
    return f"relay-{uav_naming.host_tag(HOST)}-{camera}"


# ── relay path ────────────────────────────────────────────────────────────────


def test_relay_path_is_created_when_it_does_not_exist_yet(client, mediamtx):
    created = []
    mediamtx.add("PATCH", PATCH_PATH, (404, {}))
    mediamtx.add("POST", ADD_PATH, lambda path, q, body: created.append((path, body)) or (200, {}))
    response = client.post("/api/relay-path", params=params())
    name = relay_name()
    assert response.status_code == 200 and response.json() == {"path": name}
    assert [m for m, *_ in mediamtx.requests] == ["PATCH", "POST"]
    path, body = created[0]
    assert path == f"/v3/config/paths/add/{name}"
    assert body == {
        "source": f"rtsp://{HOST}:8555/uav-front-camera",
        "sourceOnDemand": True,
        "rtspTransport": "tcp",
        "sourceOnDemandStartTimeout": "60s",
        "sourceOnDemandCloseAfter": "60s",
    }


def test_relay_path_is_patched_when_it_exists(client, mediamtx):
    mediamtx.add("PATCH", PATCH_PATH, (200, {}))
    assert client.post("/api/relay-path", params=params()).status_code == 200
    assert [(m, p) for m, p, *_ in mediamtx.requests] == [("PATCH", f"/v3/config/paths/patch/{relay_name()}")]


def test_the_relay_source_uses_the_remote_rtsp_port(client, mediamtx, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "REMOTE_RTSP_PORT", 9555)
    mediamtx.add("PATCH", PATCH_PATH, (200, {}))
    client.post("/api/relay-path", params=params("cam"))
    assert mediamtx.requests[0][3]["source"] == f"rtsp://{HOST}:9555/cam"


def test_two_uavs_with_the_same_camera_get_separate_relay_paths(client, mediamtx):
    mediamtx.add("PATCH", PATCH_PATH, (200, {}))
    first = client.post("/api/relay-path", params={"host": "10.0.0.5", "camera": "front"}).json()["path"]
    second = client.post("/api/relay-path", params={"host": "10.0.0.6", "camera": "front"}).json()["path"]
    assert first != second


@pytest.mark.parametrize("patch,add", [(500, None), (404, 400), (404, 500)])
def test_relay_path_when_mediamtx_refuses_is_a_502(client, mediamtx, patch, add):
    mediamtx.add("PATCH", PATCH_PATH, (patch, {}))
    mediamtx.add("POST", ADD_PATH, (add or 200, {}))
    assert client.post("/api/relay-path", params=params()).status_code == 502


# ── relay status ──────────────────────────────────────────────────────────────


def test_status_of_a_path_that_was_never_configured_is_not_an_error(client, mediamtx):
    mediamtx.add("GET", GET_PATH, (404, {}))
    data = client.get("/api/relay-status", params=params()).json()
    assert (data["exists"], data["ready"], data["path"]) == (False, False, relay_name())


@pytest.mark.parametrize("ready", [True, False])
def test_status_reports_whether_the_stream_is_ready(client, mediamtx, ready):
    mediamtx.add("GET", GET_PATH, (200, {"ready": ready}))
    data = client.get("/api/relay-status", params=params()).json()
    assert data["exists"] is True and data["ready"] is ready


@pytest.mark.parametrize("reply", [(500, {}), (200, b"not json")], ids=["error", "not-json"])
def test_status_when_mediamtx_fails_is_a_502(client, mediamtx, reply):
    mediamtx.add("GET", GET_PATH, reply)
    assert client.get("/api/relay-status", params=params()).status_code == 502


@pytest.mark.parametrize(
    "method,path,detail",
    [("POST", "/api/relay-path", "Cannot configure local mediamtx relay"), ("GET", "/api/relay-status", "Cannot reach local mediamtx")],
)
def test_an_unreachable_mediamtx_is_a_502(client, gs_main, monkeypatch, refused_url, method, path, detail):
    monkeypatch.setattr(gs_main, "MEDIAMTX_API_BASE", refused_url)
    response = client.request(method, path, params=params())
    assert response.status_code == 502 and response.json()["detail"].startswith(detail)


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


def test_the_local_metrics_stream_is_relayed_from_the_ground_stations_own_manager(client, gs_main, monkeypatch, uav):
    uav.add("GET", r"/metrics/stream", (200, FRAME))
    monkeypatch.setattr(gs_main, "LOCAL_METRICS_MANAGER_BASE", uav.url)
    response = client.get("/api/local-metrics-stream")
    assert response.content == FRAME and response.headers["content-type"].startswith("text/event-stream")


# ── captions stream ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "path,params", [("/api/captions-stream", {"topic": "uav/caption/a"}), ("/api/captions-stream-multi", {"topics": "uav/caption/a,uav/caption/b"})]
)
def test_captions_stream_without_a_broker_is_a_502_naming_the_broker(client, gs_main, monkeypatch, refused_port, path, params):
    monkeypatch.setattr(gs_main, "REMOTE_MQTT_PORT", refused_port)
    response = client.get(path, params={"host": "127.0.0.1", **params})
    assert response.status_code == 502 and f"Cannot reach MQTT broker at 127.0.0.1:{refused_port}" in response.json()["detail"]
