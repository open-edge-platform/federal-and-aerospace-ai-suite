# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The running ground station (make up / make up-vss): dashboard, API, input checks, streams, search.

Read-only except /api/relay-path, which creates (idempotently) relay paths of the camera `uav-test-relay` on TEST-NET hosts.
Sessions are never created or deleted: a shared dashboard may hold other users' hosts.
"""

import http.client
import json
import os
import re
import time
from urllib.parse import urlparse

import pytest

from lib import repo, stack

pytestmark = pytest.mark.needs_docker
BAD_HOSTS = ["a b", "http://evil", "1.2.3.4/../x", ";ls", "$(id)", "a" * 300]
BAD_NAMES = ["../x", "a b", "a;b", "x" * 49, "a/b", "$(id)"]
OTHER_HOSTS = ("192.0.2.10", "192.0.2.11")  # TEST-NET-1: never a real vehicle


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


def _raw_get_status(base: str, path: str) -> int:
    """Status of a GET whose path is sent byte for byte (requests would collapse the '..' segments first)."""
    url = urlparse(base)
    connection = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=15)
    try:
        connection.request("GET", path)
        return connection.getresponse().status
    finally:
        connection.close()


@pytest.mark.parametrize(
    "path",
    ["/main.py", "/.env", "/backend/main.py", "/static/../main.py", "/../../etc/passwd", "/static/%2e%2e/main.py", "/requirements.txt", "/Dockerfile"],
)
def test_source_and_secret_files_are_not_served(gs_url, path):
    assert _raw_get_status(gs_url, path) in (400, 404)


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


def test_the_relay_sidecar_is_running_and_answers(gs, gs_url):
    running, _ = stack.container_state("uav-gs-mediamtx")
    assert running
    reply = get(gs, gs_url, "/api/relay-status", host=OTHER_HOSTS[0], camera="uav-test-never-viewed")
    assert reply.status_code == 200, f"the backend cannot reach the mediamtx API: {reply.status_code} {reply.text}"
    assert reply.json()["exists"] is False


def test_every_service_the_ground_station_guide_names_is_running_and_not_unhealthy(gs_url):
    """The guide lists the viewer, the relay and (with search) the 8 uav-gs-vss-* containers."""
    names = ["uav-gs-backend", "uav-gs-mediamtx"]
    problems = []
    for name in names:
        running, health = stack.container_state(name)
        if not running or health in ("unhealthy", "starting"):
            problems.append(f"{name}: running={running} health={health}")
    assert not problems, problems


def test_with_search_on_exactly_the_documented_vss_containers_run_healthy(search_on):
    listed = stack.docker("ps", "--filter", "name=uav-gs-vss-", "--format", "{{.Names}}").stdout.split()
    assert len(listed) == 8, listed
    bad = [n for n in listed if stack.container_state(n)[1] in ("unhealthy", "starting")]
    assert not bad, bad


def test_the_backend_container_runs_as_a_non_root_user(gs_url):
    result = stack.docker("exec", "uav-gs-backend", "id", "-u")
    assert result.returncode == 0 and result.stdout.strip() != "0", result.stdout


# ── sessions ──────────────────────────────────────────────────────────────────


def test_the_sessions_list_has_hosts_and_an_active_host(gs, gs_url):
    data = get(gs, gs_url, "/api/sessions").json()
    assert isinstance(data["sessions"], list) and "active_host" in data and data["boot_id"]
    for session in data["sessions"]:
        assert {"host", "connected_at"} <= set(session)


# ── cameras and streams of a Vision Analytics host ────────────────────────────


def test_detect_pipelines_of_a_reachable_host(gs, gs_url, host_ip, dlsps):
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


def test_pipeline_info_of_a_camera_that_does_not_stream(gs, gs_url, host_ip, dlsps):
    data = get(gs, gs_url, "/api/pipeline-info", host=host_ip, camera="uav-test-none").json()
    assert data["reachable"] is True and data["state"] is None and data["rtsp_available"] is False and data["captioning"] is False


def test_pipeline_info_and_relay_need_host_and_camera(gs, gs_url, host_ip):
    assert get(gs, gs_url, "/api/pipeline-info", host=host_ip).status_code == 422
    assert gs.post(gs_url + "/api/relay-path", params={"host": host_ip}, timeout=15).status_code == 422


def test_a_relay_path_is_created_and_is_the_same_the_second_time(gs, gs_url):
    host = OTHER_HOSTS[0]
    first = gs.post(gs_url + "/api/relay-path", params={"host": host, "camera": "uav-test-relay"}, timeout=30)
    second = gs.post(gs_url + "/api/relay-path", params={"host": host, "camera": "uav-test-relay"}, timeout=30)
    assert first.status_code == second.status_code == 200
    assert first.json()["path"] == second.json()["path"]
    assert first.json()["path"].startswith("relay-") and first.json()["path"].endswith("-uav-test-relay")
    status = get(gs, gs_url, "/api/relay-status", host=host, camera="uav-test-relay").json()
    assert status["exists"] is True and status["path"] == first.json()["path"]


def test_two_hosts_never_share_a_relay_path(gs, gs_url):
    paths = {gs.post(gs_url + "/api/relay-path", params={"host": h, "camera": "uav-test-relay"}, timeout=30).json()["path"] for h in OTHER_HOSTS}
    assert len(paths) == 2


@pytest.mark.parametrize("topic", ["other/x", "a b", "uav/caption/", "uav/caption/../x", "uav/caption/a/b", "#"])
def test_caption_topics_are_limited_to_the_caption_namespace(gs, gs_url, host_ip, topic):
    assert get(gs, gs_url, "/api/captions-stream", host=host_ip, topic=topic).status_code == 422
    assert get(gs, gs_url, "/api/captions-stream-multi", host=host_ip, topics=topic).status_code in (400, 422)


# ── server-sent events ────────────────────────────────────────────────────────


def _first_event(gs, url, params=None, timeout=20, accept=lambda event: True):
    """The first `data:` event of the stream that `accept` takes, or None once `timeout` seconds have passed."""
    deadline = time.monotonic() + timeout
    with gs.get(url, params=params, stream=True, timeout=timeout) as reply:
        assert reply.status_code == 200 and reply.headers["Content-Type"].startswith("text/event-stream")
        for line in reply.iter_lines(decode_unicode=True):
            if line and line.startswith("data:") and accept(event := json.loads(line[5:])):
                return event
            if time.monotonic() > deadline:
                break
    return None


# what the dashboard's utilization panel always shows; GPU and NPU metrics depend on the host
HOST_METRICS = {"cpu_usage_user", "mem_used_percent"}
GS_METRICS_MANAGER = "uav-gs-metrics-manager"
# read the metrics manager's own stream from inside its container (it publishes no host port)
_MANAGER_NAMES = """
import json, time, urllib.request
deadline = time.time() + 30
with urllib.request.urlopen("http://localhost:9090/metrics/stream", timeout=35) as stream:
    for line in stream:
        if line.startswith(b"data:"):
            names = {m.get("name") for m in json.loads(line[5:]).get("metrics", [])}
            if names or time.time() > deadline:
                print(" ".join(sorted(names)))
                break
"""


def _has_host_metrics(event) -> bool:
    return HOST_METRICS <= {m.get("name") for m in event.get("metrics", [])}


def test_the_local_metrics_stream_relays_the_metrics_manager_samples(gs, gs_url):
    event = _first_event(gs, gs_url + "/api/local-metrics-stream", timeout=30)
    assert event is not None, "no event within 30 s"
    assert isinstance(event["timestamp"], int) and event["timestamp"] > 0 and isinstance(event["metrics"], list), event


def test_the_local_metrics_stream_delivers_cpu_and_memory_usage(gs, gs_url):
    """The first samples after the metrics manager starts may still be empty; a full one follows within seconds."""
    event = _first_event(gs, gs_url + "/api/local-metrics-stream", timeout=30, accept=_has_host_metrics)
    if event is None:
        own = stack.docker_exec(GS_METRICS_MANAGER, "/opt/venv/bin/python", "-c", _MANAGER_NAMES, timeout=60)
        if own.returncode == 0 and not HOST_METRICS & set(own.stdout.split()):
            pytest.skip(f"intel/metrics-manager publishes no CPU or memory metrics on this host (docker logs {GS_METRICS_MANAGER})")
        pytest.fail(f"no sample with {sorted(HOST_METRICS)} within 30 s; the metrics manager itself publishes: {own.stdout.strip() or own.stderr.strip()}")
    assert isinstance(event["timestamp"], int) and event["timestamp"] > 0


def test_the_metrics_stream_of_a_vision_analytics_host_delivers_events(gs, gs_url, host_ip, dlsps):
    event = _first_event(gs, gs_url + "/api/metrics-stream", {"host": host_ip}, timeout=40)
    assert event is not None


# ── PDF summary ──────────────────────────────────────────────────────────────


def test_the_summary_pdf_is_a_pdf(gs, gs_url, host_ip, dlsps):
    reply = get(gs, gs_url, "/api/summary.pdf", host=host_ip, cameras="uav-front-camera")
    assert (
        reply.status_code == 200
        and reply.headers["Content-Type"] == "application/pdf"
        and reply.content.startswith(b"%PDF-")
        and reply.content.rstrip().endswith(b"%%EOF")
    )


def test_the_summary_needs_a_host_and_cameras(gs, gs_url):
    assert gs.post(gs_url + "/api/summary", json={}, timeout=15).status_code == 422
    assert get(gs, gs_url, "/api/summary.pdf").status_code == 422


# ── natural-language search (make up-vss) ─────────────────────────────────────


# valid requests, so a 404 comes from the disabled feature and not from input validation
SEARCH_ROUTES = [
    ("GET", "/api/search/sources", {}),
    ("POST", "/api/search", {"json": {"query": "a vehicle"}}),
    ("GET", "/api/search-video", {"params": {"path": "bucket/clip.mp4"}}),
    ("GET", "/api/search-frame", {"params": {"video_id": "v1", "timestamp": 1}}),
]
VSS_CONTAINERS = ("uav-gs-vss-pipeline-manager", "uav-gs-vss-video-search", "uav-gs-vss-dataprep", "uav-gs-vss-embedding")


def _expected_mode() -> str | None:
    """UAV_TEST_GS_MODE=basic (make up) or vss (make up-vss); unset means whichever mode is running."""
    mode = os.environ.get("UAV_TEST_GS_MODE", "").strip().lower() or None
    assert mode in (None, "basic", "vss"), f"UAV_TEST_GS_MODE={mode!r}: use basic or vss"
    return mode


def test_the_search_routes_follow_the_deployment_mode(gs, gs_url):
    """make up: search is off and its routes are 404. make up-vss: search is on, VSS answers and its containers run."""
    status = get(gs, gs_url, "/api/search/status").json()
    expected = _expected_mode()
    if expected:
        assert status["enabled"] is (expected == "vss"), f"UAV_TEST_GS_MODE={expected} but the ground station reports {status}"
    if status["enabled"]:
        assert status["reachable"] is True and status["search_enabled"] is True, status
        stopped = [name for name in VSS_CONTAINERS if not stack.container_state(name)[0]]
        assert not stopped, f"search is enabled but these VSS containers are not running: {stopped}"
    else:
        assert status == {**status, "reachable": False, "search_enabled": False}, status
        codes = {route: gs.request(method, gs_url + route, timeout=15, **request).status_code for method, route, request in SEARCH_ROUTES}
        assert set(codes.values()) == {404}, codes


def test_the_video_search_containers_run_the_vss_tag_of_the_checkout(search_on):
    """A .env written before a VSS tag change would test the old images."""
    tag = repo.env_example(repo.GS)["VSS_TAG"]
    running = {name: stack.docker("inspect", "-f", "{{.Config.Image}}", name).stdout.strip() for name in VSS_CONTAINERS}
    wrong = {name: image for name, image in running.items() if not image.endswith(f":{tag}")}
    assert not wrong, f"the checkout ships VSS {tag}, but {wrong}: set VSS_TAG in .env and make up-vss"


@pytest.fixture
def search_on(gs, gs_url):
    status = get(gs, gs_url, "/api/search/status").json()
    if not status.get("enabled"):
        if _expected_mode() == "vss":
            pytest.fail(f"UAV_TEST_GS_MODE=vss but video search is not enabled: {status}")
        pytest.skip("video search is not enabled (make up-vss, or UAV_TEST_GS_MODE=vss to require it)")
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
