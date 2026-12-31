# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Sessions, and what the backend accepts as input."""

import asyncio
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from lib import gs


def boot_id(client):
    return client.get("/api/sessions").json()["boot_id"]


def connect(client, host="10.0.0.5", **extra):
    return client.post("/api/sessions", json={"host": host, "boot_id": boot_id(client), **extra})


# ── sessions ──────────────────────────────────────────────────────────────────


def test_a_fresh_backend_has_no_sessions_and_a_boot_id(client):
    data = client.get("/api/sessions").json()
    assert data["sessions"] == [] and data["active_host"] is None and len(data["boot_id"]) == 32


def test_the_boot_id_is_stable_while_the_backend_runs(client):
    assert boot_id(client) == boot_id(client)


def test_connecting_registers_the_host_and_makes_it_active(client):
    assert connect(client, label="Alpha").json() == {"ok": True}
    data = client.get("/api/sessions").json()
    assert data["active_host"] == "10.0.0.5"
    assert data["sessions"][0]["host"] == "10.0.0.5" and data["sessions"][0]["label"] == "Alpha"
    assert data["sessions"][0]["connected_at"]


@pytest.mark.parametrize("stale", [{"boot_id": "old"}, {}], ids=["stale", "missing"])
def test_a_stale_or_missing_boot_id_is_rejected_so_a_redeploy_starts_clean(client, stale):
    """A browser that saved sessions before a redeploy must not silently re-register them."""
    response = client.post("/api/sessions", json={"host": "10.0.0.5", **stale})
    assert response.status_code == 409
    assert response.json()["error"] == "boot_id_mismatch" and response.json()["boot_id"] == boot_id(client)
    assert client.get("/api/sessions").json()["sessions"] == []


def test_connecting_again_keeps_the_original_time_and_label(client):
    connect(client, label="Alpha")
    first = client.get("/api/sessions").json()["sessions"][0]
    connect(client)
    second = client.get("/api/sessions").json()["sessions"][0]
    assert second["connected_at"] == first["connected_at"] and second["label"] == "Alpha"
    connect(client, label="Renamed")
    assert client.get("/api/sessions").json()["sessions"][0]["label"] == "Renamed"


def test_active_false_registers_without_switching_the_tab(client):
    connect(client, "10.0.0.5")
    client.post("/api/sessions?active=false", json={"host": "10.0.0.6", "boot_id": boot_id(client)})
    data = client.get("/api/sessions").json()
    assert {s["host"] for s in data["sessions"]} == {"10.0.0.5", "10.0.0.6"} and data["active_host"] == "10.0.0.5"


def test_deleting_the_active_session_activates_another_one(client):
    connect(client, "10.0.0.5")
    connect(client, "10.0.0.6")
    assert client.get("/api/sessions").json()["active_host"] == "10.0.0.6"
    assert client.request("DELETE", "/api/sessions", json={"host": "10.0.0.6"}).json() == {"ok": True}
    data = client.get("/api/sessions").json()
    assert data["active_host"] == "10.0.0.5" and len(data["sessions"]) == 1
    client.request("DELETE", "/api/sessions", json={"host": "10.0.0.5"})
    assert client.get("/api/sessions").json() == {"sessions": [], "active_host": None, "boot_id": boot_id(client)}


def test_deleting_an_unknown_host_is_harmless(client):
    assert client.request("DELETE", "/api/sessions", json={"host": "10.9.9.9"}).status_code == 200


def test_runtime_config_tells_the_browser_where_the_relay_is(client, gs_main):
    data = client.get("/api/runtime-config").json()
    assert data == {
        "defaultHost": gs_main.DEFAULT_REMOTE_HOST,
        "remoteHttpsPort": gs_main.REMOTE_HTTPS_PORT,
        "mediamtxWebrtcHost": gs_main.MEDIAMTX_WEBRTC_HOST,
        "mediamtxWebrtcPort": gs_main.MEDIAMTX_WEBRTC_PORT,
    }


# ── input validation (the host ends up in URLs; the camera in a path) ─────────

GOOD_HOSTS = ["10.0.0.5", "uav1", "uav-1.example.com", "a", "A1.b2", "192.168.100.200"]
BAD_HOSTS = [
    "",
    " ",
    "10.0.0.5/evil",
    "a b",
    "host;rm",
    "a@b",
    "http://x",
    "-bad",
    "bad-",
    "a..b",
    "x" * 300,
    "10.0.0.5:443",
    "a%2fb",
    "[::1]",
    "a\nb",
    "a\n",
    "a.",
]
CAMERAS = ["uav-front-camera", "front_camera", "a", "x" * 48]
BAD_CAMERAS = ["", "a b", "a/b", "a.b", "x" * 49, "../x", "a;b", "a%00"]


@pytest.mark.parametrize("host", GOOD_HOSTS)
def test_valid_hosts_are_accepted(client, uav, host):
    assert client.get("/api/detect-pipelines", params={"host": host}).status_code == 200


@pytest.mark.parametrize("host", BAD_HOSTS)
def test_hostile_hosts_are_rejected_with_422(client, host):
    for path in ("/api/detect-pipelines", "/api/metrics-stream", "/api/pipeline-info?camera=a", "/api/relay-status?camera=a"):
        sep = "&" if "?" in path else "?"
        response = client.get(path + sep + "host=" + quote(host, safe=""))
        assert response.status_code == 422, f"{path} accepted host {host!r}"


@pytest.mark.parametrize("camera", BAD_CAMERAS)
def test_hostile_camera_names_are_rejected(client, camera):
    for path in ("/api/pipeline-info", "/api/relay-status"):
        assert client.get(path, params={"host": "10.0.0.5", "camera": camera}).status_code == 422
    assert client.post("/api/relay-path", params={"host": "10.0.0.5", "camera": camera}).status_code == 422


@pytest.mark.parametrize("params", [{"host": "10.0.0.5"}, {"camera": "a"}], ids=["no-camera", "no-host"])
def test_pipeline_info_needs_the_host_and_the_camera(client, params):
    assert client.get("/api/pipeline-info", params=params).status_code == 422


@pytest.mark.parametrize(
    "body",
    [{"host": ""}, {"host": "a b"}, {"host": "x" * 254}, {"host": "10.0.0.5", "label": "x" * 65}, None],
    ids=["empty-host", "host-with-space", "host-too-long", "label-too-long", "empty-body"],
)
def test_session_bodies_are_validated(client, body):
    """The boot id is valid, so only the body's shape can fail the request."""
    payload = {} if body is None else {**body, "boot_id": boot_id(client)}
    assert client.post("/api/sessions", json=payload).status_code == 422


def test_deleting_a_session_validates_the_host(client):
    assert client.request("DELETE", "/api/sessions", json={"host": "a/b"}).status_code == 422


@pytest.mark.parametrize("topic", ["uav/caption/front", "uav/caption/a_b-1", "uav/caption/" + "x" * 48])
def test_caption_topics_that_are_valid(client, gs_main, monkeypatch, refused_port, topic):
    """A valid topic gets as far as the broker: unreachable here, so a 502 rather than a validation error."""
    monkeypatch.setattr(gs_main, "REMOTE_MQTT_PORT", refused_port)
    assert client.get("/api/captions-stream", params={"host": "127.0.0.1", "topic": topic}).status_code == 502


@pytest.mark.parametrize("topic", ["#", "uav/#", "uav/caption/", "uav/other/x", "uav/caption/a/b", "uav/caption/" + "x" * 49, "+"])
def test_caption_topics_that_could_read_more_than_one_camera_are_rejected(client, topic):
    assert client.get("/api/captions-stream", params={"host": "10.0.0.5", "topic": topic}).status_code == 422
    assert client.get("/api/captions-stream-multi", params={"host": "10.0.0.5", "topics": topic}).status_code == 400


@pytest.mark.parametrize(
    "path,params,status",
    [
        ("/api/captions-stream-multi", {"host": "10.0.0.5", "topics": ""}, 400),
        ("/api/captions-stream-multi", {"host": "10.0.0.5", "topics": "uav/caption/a,#"}, 400),
        ("/api/metrics-stream-multi", {"hosts": ""}, 400),
        ("/api/metrics-stream-multi", {"hosts": "10.0.0.5,a b"}, 400),
        ("/api/metrics-stream-multi", {}, 422),
    ],
    ids=["empty-topics", "mixed-topics", "empty-hosts", "mixed-hosts", "no-hosts"],
)
def test_multi_endpoints_reject_empty_and_mixed_lists(client, path, params, status):
    assert client.get(path, params=params).status_code == status


def test_the_keep_warm_loop_lives_exactly_as_long_as_the_server(gs_main, monkeypatch):
    """Started by the lifespan, held (not garbage collected) while serving, cancelled on shutdown."""
    events = []

    async def loop():
        events.append("started")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            events.append("cancelled")
            raise

    monkeypatch.setattr(gs_main, "_sessions_keepwarm_loop", loop)
    monkeypatch.chdir(gs.BACKEND)
    with TestClient(gs_main.app) as running:
        assert running.get("/api/sessions").status_code == 200
        assert events == ["started"]
    assert events == ["started", "cancelled"]
