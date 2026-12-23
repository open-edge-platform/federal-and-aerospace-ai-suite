# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GS-12: which live feeds the ground station asks VSS to index, pause, resume or recreate."""
import pytest

from lib import gs

gs.load()
import uav_naming  # noqa: E402
import vss_live_sync as sync  # noqa: E402
import vss_search  # noqa: E402

HOST = "10.0.0.5"
NOW = 10_000.0


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    uav_naming._registry.clear()
    uav_naming._known.clear()
    sync._hosts.clear()
    sync._recreated_at.clear()
    sync._last_running.clear()
    monkeypatch.setattr(sync, "_rtsp_port", 8555)
    sync._hosts[HOST] = sync._new_host_state()
    yield
    uav_naming._registry.clear()
    sync._hosts.clear()


def detected(*cameras, reachable=True):
    return {"reachable": reachable, "cameras": [{"camera": c} for c in cameras]}


def stream(camera, state="running", host=HOST, url=None, name=None):
    name = name or uav_naming.stream_name(host, camera)
    return {"stream_name": name, "state": state, "stream_url": url or f"rtsp://{host}:8555/{camera}", "stream_id": f"id-{camera}"}


def plan(cams, streams=(), now=NOW, reachable=True):
    return sync._plan_host(HOST, detected(*cams, reachable=reachable), list(streams), now)


def actions(result):
    return sorted((kind, name) for kind, name, _camera, _stream in result["start"])


def test_a_new_camera_is_registered_as_a_host_qualified_stream_pulling_the_remote_rtsp_url():
    result = plan(["uav-front-camera"])
    name = uav_naming.stream_name(HOST, "uav-front-camera")
    assert result["start"] == [("register", name, "uav-front-camera", None)] and result["wanted"] == {name: "uav-front-camera"}
    assert result["delete"] == [] and result["pause"] == [] and result["error"] is None


def test_the_registry_is_updated_before_anything_is_sent(monkeypatch):
    plan(["a", "b"])
    assert uav_naming.info_for(uav_naming.stream_name(HOST, "a")) == (HOST, "a")
    assert uav_naming.stream_names_for_host(HOST) == {uav_naming.stream_name(HOST, c) for c in ("a", "b")}


def test_a_running_feed_needs_nothing():
    result = plan(["a"], [stream("a")])
    assert result["start"] == [] and result["delete"] == [] and result["pause"] == []


def test_a_paused_feed_is_resumed():
    paused = stream("a", "paused")
    assert plan(["a"], [paused])["start"] == [("resume", paused["stream_name"], "a", paused)]


def test_a_feed_that_moved_to_another_url_is_deleted_and_registered_again():
    old = stream("a", url="rtsp://10.0.0.5:9999/a")
    result = plan(["a"], [old])
    assert result["delete"] == [old] and actions(result) == [("register", old["stream_name"])]


@pytest.mark.parametrize("state", ["error", "stopped"])
def test_a_failed_feed_is_recreated_but_not_on_every_pass(state):
    failed = stream("a", state)
    first = plan(["a"], [failed])
    assert first["delete"] == [failed] and len(first["start"]) == 1
    sync._recreated_at[failed["stream_name"]] = NOW - 10
    assert plan(["a"], [failed], now=NOW)["start"] == [], "inside the back-off an unreachable source must not be recreated"
    sync._recreated_at[failed["stream_name"]] = NOW - sync.RECREATE_BACKOFF_SECONDS - 1
    assert len(plan(["a"], [failed], now=NOW)["start"]) == 1


@pytest.mark.parametrize("state", list(sync.ACTIVE_STATES))
def test_a_feed_of_a_camera_that_stopped_is_paused_so_it_frees_its_slot(state):
    gone = stream("gone", state)
    assert plan(["a"], [gone, stream("a")])["pause"] == [gone]


@pytest.mark.parametrize("state", list(sync.IDLE_STATES))
def test_a_stopped_camera_whose_feed_is_already_idle_is_left_alone(state):
    assert plan(["a"], [stream("gone", state), stream("a")])["pause"] == []


def test_streams_of_other_hosts_and_foreign_streams_are_never_touched():
    other_host = stream("a", host="10.0.0.6")
    foreign = {"stream_name": "someone-elses-stream", "state": "running", "stream_url": "rtsp://x/y"}
    result = plan([], [other_host, foreign])
    assert result["pause"] == [] and result["delete"] == [] and result["owned"] == {}


def test_a_legacy_stream_is_adopted_by_the_first_host_that_sees_it():
    legacy = {"stream_name": "uav-front-camera", "state": "running", "stream_url": "rtsp://x/y"}
    result = plan([], [legacy])
    assert "uav-front-camera" in result["owned"] and uav_naming.info_for("uav-front-camera") == (HOST, "uav-front-camera")
    assert result["pause"] == [legacy], "its camera is not detected any more, so it is paused"
    sync._hosts["10.0.0.6"] = sync._new_host_state()
    assert sync._plan_host("10.0.0.6", detected(), [legacy], NOW)["owned"] == {}, "a second host must not also claim it"


def test_an_unreachable_host_keeps_its_feeds_for_a_while_then_pauses_them():
    running = stream("a")
    first = plan([], [running], reachable=False)
    assert first["pause"] == [] and "not reachable" in first["error"]
    later = plan([], [running], now=NOW + sync.UNREACHABLE_PAUSE_SECONDS + 1, reachable=False)
    assert later["pause"] == [running]


def test_an_unreachable_host_does_not_pause_feeds_that_are_already_idle():
    idle = stream("a", "paused")
    plan([], [idle], reachable=False)
    assert plan([], [idle], now=NOW + 999, reachable=False)["pause"] == []


def test_coming_back_resets_the_unreachable_timer():
    plan([], [], reachable=False)
    assert sync._hosts[HOST]["unreachable_since"] == NOW
    plan(["a"])
    assert sync._hosts[HOST]["unreachable_since"] is None


def test_detected_cameras_are_deduplicated_and_sorted():
    result = sync._plan_host(HOST, {"reachable": True, "cameras": [{"camera": "b"}, {"camera": "a"}, {"camera": "b"}, {"nocamera": 1}, "junk"]},
                             [], NOW)
    assert list(result["wanted"].values()) == ["a", "b"]


# ── how a feed is shown ───────────────────────────────────────────────────────

def test_a_starting_feed_that_ran_a_moment_ago_is_still_shown_as_running():
    """VSS re-opens a live stream every few segments and reports 'starting' for that moment."""
    name = uav_naming.stream_name(HOST, "a")
    uav_naming.register(name, HOST, "a")
    assert sync._summary({"stream_name": name, "state": "running"}, HOST)["state"] == "running"
    assert sync._summary({"stream_name": name, "state": "starting"}, HOST)["state"] == "running"
    sync._last_running[name] -= sync.RESTART_GRACE_SECONDS + 1
    assert sync._summary({"stream_name": name, "state": "starting"}, HOST)["state"] == "starting"


def test_a_feed_never_seen_running_is_starting_unless_it_already_has_embeddings():
    assert sync._summary({"stream_name": "uav-x--c", "state": "starting"}, HOST)["state"] == "starting"
    assert sync._summary({"stream_name": "uav-y--c", "state": "starting", "stats": {"embeddings_created": 5}}, HOST)["state"] == "running"


def test_the_summary_names_the_camera_and_counts_embeddings():
    name = uav_naming.stream_name(HOST, "uav-front-camera")
    summary = sync._summary({"stream_name": name, "state": "running", "stream_id": "i", "stats": {"embeddings_created": 7}}, HOST)
    assert summary["camera"] == "uav-front-camera" and summary["embeddings_created"] == 7 and summary["stream_id"] == "i"


# ── HTTP ──────────────────────────────────────────────────────────────────────

def test_live_sync_is_off_unless_search_is_enabled(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", False)
    assert client.get("/api/search/live-sync").status_code == 404
    assert client.post("/api/search/live-sync", json={"host": HOST}).status_code == 404
    assert client.request("DELETE", "/api/search/live-sync", json={"host": HOST}).status_code == 404


@pytest.mark.parametrize("host", ["a b", "a/b", "", "a;b", "x" * 254])
def test_live_sync_rejects_bad_hosts(client, monkeypatch, host):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    assert client.post("/api/search/live-sync", json={"host": host}).status_code == 422


def test_status_describes_capacity_and_tracked_hosts(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    data = client.get("/api/search/live-sync").json()
    assert data["enabled"] is True and data["capacity"]["limit"] == sync.LIVE_STREAM_MAX and HOST in data["hosts"]
    assert data["interval_seconds"] == sync.SYNC_INTERVAL_SECONDS


def test_the_stream_limit_equals_the_dataprep_limit_in_compose():
    """VSS dataprep refuses more live streams than MM_DATAPREP_LIVE_STREAM_MAX_CONCURRENT (HTTP 503)."""
    from lib import repo
    compose = (repo.GS / "docker-compose-vss.yml").read_text(encoding="utf-8")
    env = repo.env_keys(repo.GS / ".env.example")
    assert "MM_DATAPREP_LIVE_STREAM_MAX_CONCURRENT: ${VSS_LIVE_STREAM_MAX_CONCURRENT:-8}" in compose
    assert "VSS_LIVE_STREAM_MAX_CONCURRENT=${VSS_LIVE_STREAM_MAX_CONCURRENT:-8}" in (repo.GS / "docker-compose.yml").read_text(encoding="utf-8")
    assert env["VSS_LIVE_STREAM_MAX_CONCURRENT"] == "8" == str(sync.LIVE_STREAM_MAX)
