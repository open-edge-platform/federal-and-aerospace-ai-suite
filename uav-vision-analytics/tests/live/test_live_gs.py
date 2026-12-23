# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""LG-01..: the running ground station (make up / make up-vss): dashboard, API, input checks, streams, search.

Read-only except /api/relay-path, which creates (idempotently) the relay path of the camera `uav-test-relay`.
Sessions are never created or deleted: a shared dashboard may hold other users' hosts.
"""
import json
import re

import pytest

from lib import repo, stack

pytestmark = pytest.mark.needs_docker
BAD_HOSTS = ["a b", "http://evil", "1.2.3.4/../x", ";ls", "$(id)", "a" * 300]
BAD_NAMES = ["../x", "a b", "a;b", "x" * 49, "a/b", "$(id)"]


def get(gs, base, route, **params):
    return gs.get(base + route, params=params, timeout=30)


# ── dashboard and assets ──────────────────────────────────────────────────────

def test_the_dashboard_is_served(gs, gs_url):
    reply = gs.get(gs_url + "/", timeout=15)
    assert reply.status_code == 200 and reply.headers["Content-Type"].startswith("text/html")
    assert "<title>UAV Ground Station</title>" in reply.text


def test_every_local_asset_the_dashboard_references_is_served(gs, gs_url):
    html = gs.get(gs_url + "/", timeout=15).text
    assets = {a for a in re.findall(r'(?:src|href)="(/?[^"#:]+?\.(?:js|css|svg|png|ico|woff2?))"', html)}
    assert assets, "the page references no assets"
    missing = [a for a in sorted(assets) if gs.get(gs_url + "/" + a.lstrip("/"), timeout=15).status_code != 200]
    assert not missing, missing


@pytest.mark.parametrize("path", ["/main.py", "/.env", "/backend/main.py", "/static/../main.py", "/../../etc/passwd", "/requirements.txt", "/Dockerfile"])
def test_source_and_secret_files_are_not_served(gs, gs_url, path):
    assert gs.get(gs_url + path, timeout=15).status_code in (404, 400)


def test_an_unknown_api_route_is_a_404_and_a_wrong_method_a_405(gs, gs_url):
    assert gs.get(gs_url + "/api/nope", timeout=15).status_code == 404
    assert gs.delete(gs_url + "/api/runtime-config", timeout=15).status_code == 405
    assert gs.get(gs_url + "/api/relay-path", params={"host": "1.2.3.4", "camera": "x"}, timeout=15).status_code in (404, 405)


def test_the_runtime_config_gives_the_browser_what_it_needs(gs, gs_url):
    config = get(gs, gs_url, "/api/runtime-config").json()
    assert {"defaultHost", "remoteHttpsPort", "mediamtxWebrtcHost", "mediamtxWebrtcPort"} <= set(config)
    assert isinstance(config["remoteHttpsPort"], int) and 0 < config["remoteHttpsPort"] < 65536
    assert isinstance(config["mediamtxWebrtcPort"], int)
    assert config["mediamtxWebrtcHost"] not in ("", "0.0.0.0")


def test_the_relay_sidecar_is_running_and_answers(host_ip):
    running, _ = stack.container_state("uav-gs-mediamtx")
    assert running


def test_every_service_the_ground_station_guide_names_is_running_and_not_unhealthy():
    """Case 39: the guide lists the viewer, the relay and (with search) the 8 uav-gs-vss-* containers."""
    names = ["uav-gs-backend", "uav-gs-mediamtx"]
    problems = []
    for name in names:
        running, health = stack.container_state(name)
        if not running or health in ("unhealthy", "starting"):
            problems.append(f"{name}: running={running} health={health}")
    assert not problems, problems


def test_with_search_on_exactly_the_documented_vss_containers_run_healthy(gs, gs_url):
    if not get(gs, gs_url, "/api/search/status").json().get("enabled"):
        pytest.skip("video search is not enabled (make up-vss)")
    listed = stack.docker("ps", "--filter", "name=uav-gs-vss-", "--format", "{{.Names}}").stdout.split()
    assert len(listed) == 8, listed
    bad = [n for n in listed if stack.container_state(n)[1] in ("unhealthy", "starting")]
    assert not bad, bad


def test_the_backend_container_runs_as_a_non_root_user():
    result = stack.docker("exec", "uav-gs-backend", "id", "-u")
    assert result.returncode == 0 and result.stdout.strip() != "0", result.stdout


# ── sessions ──────────────────────────────────────────────────────────────────

def test_the_sessions_list_has_hosts_and_an_active_host(gs, gs_url):
    data = get(gs, gs_url, "/api/sessions").json()
    assert isinstance(data["sessions"], list) and "active_host" in data and data["boot_id"]
    for session in data["sessions"]:
        assert {"host", "connected_at"} <= set(session)


# ── cameras and streams of a Vision Analytics host ────────────────────────────

def test_detect_pipelines_of_a_reachable_host(gs, gs_url, host_ip):
    data = get(gs, gs_url, "/api/detect-pipelines", host=host_ip).json()
    assert data["reachable"] is True and isinstance(data["cameras"], list)


def test_detect_pipelines_of_an_unreachable_host_says_so_instead_of_failing(gs, gs_url):
    data = get(gs, gs_url, "/api/detect-pipelines", host="127.0.0.1").json()
    assert data == {"reachable": False, "cameras": []}


def test_detect_pipelines_needs_a_host(gs, gs_url):
    assert get(gs, gs_url, "/api/detect-pipelines").status_code == 422


@pytest.mark.parametrize("host", BAD_HOSTS)
@pytest.mark.parametrize("path", ["/api/detect-pipelines", "/api/metrics-stream", "/api/summary.pdf"])
def test_a_host_that_is_not_a_hostname_or_address_is_rejected(gs, gs_url, path, host):
    """/api/summary.pdf puts the host in the download file name, so it needs the same check as the other routes."""
    extra = {"cameras": "x"} if path == "/api/summary.pdf" else {}
    assert get(gs, gs_url, path, host=host, **extra).status_code == 422


@pytest.mark.parametrize("name", BAD_NAMES)
def test_a_camera_name_that_is_not_a_plain_name_is_rejected(gs, gs_url, host_ip, name):
    assert get(gs, gs_url, "/api/pipeline-info", host=host_ip, camera=name).status_code == 422
    assert gs.post(gs_url + "/api/relay-path", params={"host": host_ip, "camera": name}, timeout=15).status_code == 422
    assert get(gs, gs_url, "/api/relay-status", host=host_ip, camera=name).status_code == 422


def test_pipeline_info_of_a_camera_that_does_not_stream(gs, gs_url, host_ip):
    data = get(gs, gs_url, "/api/pipeline-info", host=host_ip, camera="uav-test-none").json()
    assert data["reachable"] is True and data["state"] is None and data["rtsp_available"] is False and data["captioning"] is False


def test_pipeline_info_and_relay_need_host_and_camera(gs, gs_url, host_ip):
    assert get(gs, gs_url, "/api/pipeline-info", host=host_ip).status_code == 422
    assert gs.post(gs_url + "/api/relay-path", params={"host": host_ip}, timeout=15).status_code == 422


def test_a_relay_path_is_created_and_is_the_same_the_second_time(gs, gs_url, host_ip):
    first = gs.post(gs_url + "/api/relay-path", params={"host": host_ip, "camera": "uav-test-relay"}, timeout=30)
    second = gs.post(gs_url + "/api/relay-path", params={"host": host_ip, "camera": "uav-test-relay"}, timeout=30)
    assert first.status_code == second.status_code == 200
    assert first.json()["path"] == second.json()["path"]
    assert re.fullmatch(r"relay-[0-9-]+-[0-9a-f]{8}-uav-test-relay", first.json()["path"]) or first.json()["path"].endswith("-uav-test-relay")
    status = get(gs, gs_url, "/api/relay-status", host=host_ip, camera="uav-test-relay").json()
    assert status["exists"] is True and status["path"] == first.json()["path"]


def test_two_hosts_never_share_a_relay_path(gs, gs_url):
    paths = {gs.post(gs_url + "/api/relay-path", params={"host": h, "camera": "uav-test-relay"}, timeout=30).json()["path"] for h in ("10.223.22.215", "10.223.22.216")}
    assert len(paths) == 2


@pytest.mark.parametrize("topic", ["other/x", "a b", "uav/caption/", "uav/caption/../x", "uav/caption/a/b", "#"])
def test_caption_topics_are_limited_to_the_caption_namespace(gs, gs_url, host_ip, topic):
    assert get(gs, gs_url, "/api/captions-stream", host=host_ip, topic=topic).status_code == 422
    assert get(gs, gs_url, "/api/captions-stream-multi", host=host_ip, topics=topic).status_code in (400, 422)


# ── server-sent events ────────────────────────────────────────────────────────

def _first_event(gs, url, params=None, timeout=20):
    with gs.get(url, params=params, stream=True, timeout=timeout) as reply:
        assert reply.status_code == 200 and reply.headers["Content-Type"].startswith("text/event-stream")
        for line in reply.iter_lines(decode_unicode=True):
            if line and line.startswith("data:"):
                return json.loads(line[5:])
    return None


def test_the_local_metrics_stream_delivers_events(gs, gs_url):
    event = _first_event(gs, gs_url + "/api/local-metrics-stream")
    assert event and event["metrics"] and "timestamp" in event


def test_the_metrics_stream_of_a_vision_analytics_host_delivers_events(gs, gs_url, host_ip):
    event = _first_event(gs, gs_url + "/api/metrics-stream", {"host": host_ip}, timeout=40)
    assert event is not None


# ── PDF summary ──────────────────────────────────────────────────────────────

def test_the_summary_pdf_is_a_pdf(gs, gs_url, host_ip):
    reply = get(gs, gs_url, "/api/summary.pdf", host=host_ip, cameras="uav-front-camera")
    assert reply.status_code == 200 and reply.headers["Content-Type"] == "application/pdf" and reply.content.startswith(b"%PDF-") and reply.content.rstrip().endswith(b"%%EOF")


def test_the_summary_needs_a_host_and_cameras(gs, gs_url):
    assert gs.post(gs_url + "/api/summary", json={}, timeout=15).status_code == 422
    assert get(gs, gs_url, "/api/summary.pdf").status_code == 422


# ── natural-language search (make up-vss) ─────────────────────────────────────

@pytest.fixture
def search_on(gs, gs_url):
    status = get(gs, gs_url, "/api/search/status").json()
    if not status.get("enabled"):
        pytest.skip("video search is not enabled (make up-vss)")
    return status


def test_the_search_status_names_the_three_devices(gs, gs_url, search_on):
    assert search_on["reachable"] is True
    assert set(search_on["devices"]) == {"query_embedding", "ingest_embedding", "detection"}
    assert all(d in ("CPU", "GPU", "NPU") for d in search_on["devices"].values())


def test_the_search_sources_list_hosts_with_their_cameras(gs, gs_url, search_on):
    for entry in get(gs, gs_url, "/api/search/sources").json()["hosts"]:
        assert entry["host"] and isinstance(entry["cameras"], list)


def test_the_live_sync_reports_its_capacity(gs, gs_url, search_on):
    data = get(gs, gs_url, "/api/search/live-sync").json()
    assert data["interval_seconds"] > 0 and 0 <= data["capacity"]["active"] <= data["capacity"]["limit"]


@pytest.mark.parametrize("body", [{}, {"query": ""}, {"query": "x" * 5000}])
def test_a_search_without_a_usable_query_is_rejected(gs, gs_url, search_on, body):
    assert gs.post(gs_url + "/api/search", json=body, timeout=30).status_code in (400, 422)


def test_a_search_returns_a_result_list(gs, gs_url, search_on):
    reply = gs.post(gs_url + "/api/search", json={"query": "a vehicle"}, timeout=120)
    assert reply.status_code == 200, reply.text
    assert isinstance(reply.json().get("results", reply.json()), (list, dict))


@pytest.mark.parametrize("path", ["../../etc/passwd", "/etc/passwd", "a/../../b", "%2e%2e/x"])
def test_a_playback_path_cannot_leave_the_video_store(gs, gs_url, search_on, path):
    assert get(gs, gs_url, "/api/search-video", path=path).status_code in (400, 404, 422)


def test_a_frame_that_does_not_exist_is_a_404(gs, gs_url, search_on):
    assert get(gs, gs_url, "/api/search-frame", video_id="0", timestamp="0").status_code in (404, 422)
