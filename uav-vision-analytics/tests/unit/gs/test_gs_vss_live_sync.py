# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Which live feeds the ground station asks VSS to index, pause, resume or recreate."""

import asyncio
import contextlib

import httpx
import pytest

from lib import gs, repo

gs.load()
import uav_naming  # noqa: E402
import vss_live_sync as sync  # noqa: E402
import vss_search  # noqa: E402

HOST = "10.0.0.5"
OTHER = "10.0.0.6"
NOW = 10_000.0


@pytest.fixture(autouse=True)
def tracked(monkeypatch):
    """HOST is tracked; RTSP is on port 8555."""
    monkeypatch.setattr(sync, "_rtsp_port", 8555)
    sync._hosts[HOST] = sync._new_host_state()


def detected(*cameras, reachable=True):
    return {"reachable": reachable, "cameras": [{"camera": c} for c in cameras]}


def feed(camera, state="running", url=None, host=HOST):
    """A VSS live stream as this app registers it for `camera` of `host`."""
    name = uav_naming.stream_name(host, camera)
    return {
        "stream_id": f"s-{camera}",
        "stream_name": name,
        "state": state,
        "tags": ["uav", host, camera, name],
        "stream_url": url or f"rtsp://{host}:8555/{camera}",
    }


def plan(cams, streams=(), now=NOW, reachable=True):
    return sync._plan_host(HOST, detected(*cams, reachable=reachable), list(streams), now)


def actions(result):
    return sorted((kind, name) for kind, name, _camera, _stream in result["start"])


# ── planning one host ─────────────────────────────────────────────────────────


def test_a_new_camera_is_registered_as_a_host_qualified_stream_pulling_the_remote_rtsp_url():
    result = plan(["uav-front-camera"])
    name = uav_naming.stream_name(HOST, "uav-front-camera")
    assert result["start"] == [("register", name, "uav-front-camera", None)] and result["wanted"] == {name: "uav-front-camera"}
    assert result["delete"] == [] and result["pause"] == [] and result["error"] is None


def test_the_registry_is_updated_before_anything_is_sent():
    plan(["a", "b"])
    assert uav_naming.info_for(uav_naming.stream_name(HOST, "a")) == (HOST, "a")
    assert uav_naming.stream_names_for_host(HOST) == {uav_naming.stream_name(HOST, c) for c in ("a", "b")}


@pytest.mark.parametrize("state", ["running", "starting", "reconnecting"])
def test_an_active_feed_needs_nothing(state):
    result = plan(["a"], [feed("a", state)])
    assert result["start"] == [] and result["delete"] == [] and result["pause"] == []


def test_a_paused_feed_is_resumed():
    paused = feed("a", "paused")
    assert plan(["a"], [paused])["start"] == [("resume", paused["stream_name"], "a", paused)]


@pytest.mark.parametrize("url", ["rtsp://10.0.0.5:9999/a", "rtsp://10.0.0.7:8555/a", "rtsp://10.0.0.5:8555/b"])
def test_a_feed_that_moved_to_another_url_is_deleted_and_registered_again(url):
    old = feed("a", url=url)
    result = plan(["a"], [old])
    assert result["delete"] == [old] and actions(result) == [("register", old["stream_name"])]


def test_a_trailing_slash_is_not_a_move():
    assert plan(["a"], [feed("a", url="rtsp://10.0.0.5:8555/a/")])["delete"] == []


@pytest.mark.parametrize("state", ["error", "stopped"])
def test_a_failed_feed_is_recreated_but_not_on_every_pass(state):
    failed = feed("a", state)
    first = plan(["a"], [failed])
    assert first["delete"] == [failed] and len(first["start"]) == 1
    sync._recreated_at[failed["stream_name"]] = NOW - 10
    assert plan(["a"], [failed], now=NOW)["start"] == [], "inside the back-off an unreachable source must not be recreated"
    sync._recreated_at[failed["stream_name"]] = NOW - sync.RECREATE_BACKOFF_SECONDS - 1
    assert len(plan(["a"], [failed], now=NOW)["start"]) == 1


def test_a_failed_feed_that_also_moved_is_recreated_at_once():
    failed = feed("a", "error", url="rtsp://10.0.0.5:9999/a")
    sync._recreated_at[failed["stream_name"]] = NOW - 1
    assert plan(["a"], [failed])["delete"] == [failed]


@pytest.mark.parametrize("state", sync.ACTIVE_STATES)
def test_a_feed_of_a_camera_that_stopped_is_paused_so_it_frees_its_slot(state):
    gone = feed("gone", state)
    assert plan(["a"], [gone, feed("a")])["pause"] == [gone]


@pytest.mark.parametrize("state", sync.IDLE_STATES)
def test_a_stopped_camera_whose_feed_is_already_idle_is_left_alone(state):
    assert plan(["a"], [feed("gone", state), feed("a")])["pause"] == []


def test_streams_of_other_hosts_and_foreign_streams_are_never_touched():
    other_host = feed("a", host=OTHER)
    foreign = {"stream_name": "someone-elses-stream", "state": "running", "stream_url": "rtsp://x/y"}
    nameless = {"state": "running", "stream_url": "rtsp://x/z"}
    result = plan([], [other_host, foreign, nameless])
    assert result["pause"] == [] and result["delete"] == [] and result["owned"] == {}


def test_a_legacy_stream_is_adopted_by_the_first_host_that_sees_it():
    legacy = {"stream_name": "uav-front-camera", "state": "running", "stream_url": "rtsp://x/y"}
    result = plan([], [legacy])
    assert "uav-front-camera" in result["owned"] and uav_naming.info_for("uav-front-camera") == (HOST, "uav-front-camera")
    assert result["pause"] == [legacy], "its camera is not detected any more, so it is paused"
    sync._hosts[OTHER] = sync._new_host_state()
    assert sync._plan_host(OTHER, detected(), [legacy], NOW)["owned"] == {}, "a second host must not also claim it"


def test_an_unreachable_host_keeps_its_feeds_for_a_while_then_pauses_them():
    running = feed("a")
    first = plan([], [running], reachable=False)
    assert first["pause"] == [] and first["error"] == f"UAV host {HOST} is not reachable" and first["start"] == []
    assert plan([], [running], now=NOW + sync.UNREACHABLE_PAUSE_SECONDS - 1, reachable=False)["pause"] == []
    assert plan([], [running], now=NOW + sync.UNREACHABLE_PAUSE_SECONDS, reachable=False)["pause"] == [running]


def test_an_unreachable_host_does_not_pause_feeds_that_are_already_idle():
    idle = feed("a", "paused")
    plan([], [idle], reachable=False)
    assert plan([], [idle], now=NOW + 999, reachable=False)["pause"] == []


def test_an_unreachable_host_keeps_its_registry_so_old_results_stay_attributed():
    plan(["a"])
    plan([], [], reachable=False)
    assert uav_naming.info_for(uav_naming.stream_name(HOST, "a")) == (HOST, "a")


def test_coming_back_resets_the_unreachable_timer():
    plan([], [], reachable=False)
    assert sync._hosts[HOST]["unreachable_since"] == NOW
    plan(["a"])
    assert sync._hosts[HOST]["unreachable_since"] is None


def test_detected_cameras_are_deduplicated_and_sorted():
    result = sync._plan_host(HOST, {"reachable": True, "cameras": [{"camera": "b"}, {"camera": "a"}, {"camera": "b"}, {"nocamera": 1}, "junk"]}, [], NOW)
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


@pytest.mark.parametrize(
    "name,camera",
    [
        (uav_naming.stream_name(HOST, "uav-front-camera"), "uav-front-camera"),  # host-qualified, not in the registry
        ("uav-legacy-cam", "uav-legacy-cam"),  # legacy: the stream name is the camera
        ("someone-elses", None),
        (None, None),
    ],
)
def test_the_summary_names_the_camera_and_counts_embeddings(name, camera):
    summary = sync._summary({"stream_name": name, "state": "paused", "stream_id": "i", "stats": {"embeddings_created": 7}, "last_error": "e"}, HOST)
    assert summary == {"camera": camera, "stream_name": name, "stream_id": "i", "state": "paused", "last_error": "e", "embeddings_created": 7}


# ── one reconciliation pass against a fake VSS ────────────────────────────────


class FakeVss:
    """The few stream calls of VSS: list, register, patch state, delete."""

    def __init__(self):
        self.streams = []
        self.calls = []
        self.fail = {}  # method -> exception to raise
        self.limit = None  # registering beyond this many answers "Maximum of N"

    async def __call__(self, client, method, url, **kwargs):
        self.calls.append((method, url, kwargs.get("json")))
        if method in self.fail:
            raise self.fail[method]
        if method == "GET":
            return {"streams": [dict(s) if isinstance(s, dict) else s for s in self.streams]}
        if method == "POST":
            if self.limit is not None and len(self.streams) >= self.limit:
                raise RuntimeError("POST /streams -> 400: Maximum of 1 live streams")
            body = kwargs["json"]
            self.streams.append(
                {
                    "stream_id": f"id{len(self.streams)}",
                    "stream_name": body["stream_name"],
                    "stream_url": body["stream_url"],
                    "state": "running",
                    "tags": body["tags"],
                }
            )
            return {}
        stream_id = url.rsplit("/", 1)[1]
        target = next(s for s in self.streams if isinstance(s, dict) and s["stream_id"] == stream_id)
        if method == "PATCH":
            target["state"] = kwargs["json"]["state"]
        else:
            self.streams.remove(target)
        return {}

    def verbs(self, method):
        return [c for c in self.calls if c[0] == method]

    def patched(self):
        return {url.rsplit("/", 1)[1]: body["state"] for _m, url, body in self.verbs("PATCH")}


@pytest.fixture
def vss(monkeypatch):
    fake = FakeVss()
    monkeypatch.setattr(sync, "_call", fake)
    return fake


@pytest.fixture
def no_vss_client(monkeypatch):
    """The VSS client is a placeholder: every VSS call goes through the patched `sync._call`."""

    @contextlib.asynccontextmanager
    async def placeholder(**_):
        yield None

    monkeypatch.setattr(vss_search, "_client", lambda **_: placeholder())


def detect_on_every_host(monkeypatch, *cameras):
    async def detector(_host):
        return detected(*cameras)

    monkeypatch.setattr(sync, "_detector", detector)


def reconcile(*cameras, reachable=True):
    """One reconciliation pass for HOST alone; returns its state."""
    asyncio.run(sync._reconcile(None, [HOST], [detected(*cameras, reachable=reachable)]))
    return sync._hosts[HOST]


def test_a_new_camera_is_registered_once_with_its_four_tags(vss):
    state = reconcile("front")
    post = vss.verbs("POST")
    name = uav_naming.stream_name(HOST, "front")
    assert len(post) == 1
    assert post[0][2] == {
        "stream_url": f"rtsp://{HOST}:8555/front",
        "stream_name": name,
        "sensor_id": name,
        "description": f"UAV {HOST} camera front feed (registered by uav-ground-station)",
        "tags": ["uav", HOST, "front", name],
    }
    assert [s["camera"] for s in state["streams"]] == ["front"] and state["last_error"] is None and state["last_sync"]
    assert sync._capacity["active"] == 1 and uav_naming.hosts_and_cameras() == {HOST: ["front"]}


def test_feeds_of_cameras_from_an_earlier_mode_stay_searchable_but_are_not_listed_or_counted(vss):
    """After switching from the standalone cameras (front/bottom/back) to the SDK ones, the old stopped feeds are not "live indexing"."""
    vss.streams = [feed("front", "paused"), feed("bottom", "error")]
    state = reconcile("nadir")
    assert [s["camera"] for s in state["streams"]] == ["nadir"]
    assert {s["stream_name"] for s in vss.streams} >= {uav_naming.stream_name(HOST, "front"), uav_naming.stream_name(HOST, "bottom")}, "nothing was deleted"
    assert uav_naming.hosts_and_cameras() == {HOST: ["bottom", "front", "nadir"]}, "their footage can still be searched by camera"


def test_a_second_pass_changes_nothing(vss):
    reconcile("front")
    vss.calls.clear()
    reconcile("front")
    assert [c for c in vss.calls if c[0] != "GET"] == []


def test_a_paused_feed_is_resumed_and_a_stopped_camera_is_paused(vss):
    vss.streams = [feed("front", "paused"), feed("gone", "running")]
    reconcile("front")
    assert vss.patched() == {"s-front": "running", "s-gone": "paused"}


def test_a_feed_that_moved_is_deleted_and_registered_again_in_its_own_slot(vss, monkeypatch):
    monkeypatch.setattr(sync, "LIVE_STREAM_MAX", 1)
    vss.streams = [feed("front", url=f"rtsp://{HOST}:9999/front")]
    state = reconcile("front")
    assert len(vss.verbs("DELETE")) == 1 and len(vss.verbs("POST")) == 1 and [s["state"] for s in state["streams"]] == ["running"]


def test_a_duplicate_stream_with_the_same_source_url_is_removed_before_slots_are_given_out(vss, monkeypatch):
    monkeypatch.setattr(sync, "LIVE_STREAM_MAX", 1)
    duplicate = {"stream_id": "dup", "stream_name": "manual-copy", "stream_url": f"rtsp://{HOST}:8555/front", "state": "running", "tags": []}
    vss.streams = [duplicate]
    reconcile("front")
    assert [c[1] for c in vss.verbs("DELETE")] == ["/streams/dup"]
    assert [s["stream_name"] for s in vss.streams] == [uav_naming.stream_name(HOST, "front")], "the canonical feed took the freed slot"


def test_an_adopted_legacy_stream_of_a_running_camera_is_paused_then_replaced(vss):
    legacy = {"stream_id": "old", "stream_name": "uav-front-camera", "stream_url": f"rtsp://{HOST}:8555/uav-front-camera", "state": "running", "tags": []}
    vss.streams = [legacy]
    reconcile("uav-front-camera")
    assert vss.patched() == {"old": "paused"} and [c[1] for c in vss.verbs("DELETE")] == ["/streams/old"]
    assert [s["stream_name"] for s in vss.streams] == [uav_naming.stream_name(HOST, "uav-front-camera")] and uav_naming.info_for("uav-front-camera") is None


def test_cameras_beyond_the_live_stream_limit_are_queued_not_failed(vss, monkeypatch):
    monkeypatch.setattr(sync, "LIVE_STREAM_MAX", 1)
    state = reconcile("a", "b")
    assert len(vss.verbs("POST")) == 1
    assert [(s["camera"], s["state"]) for s in state["streams"]] == [("a", "running"), ("b", "queued")] and state["last_error"] is None


def test_a_paused_feed_without_a_free_slot_is_shown_queued(vss, monkeypatch):
    monkeypatch.setattr(sync, "LIVE_STREAM_MAX", 1)
    vss.streams = [{"stream_id": "x", "stream_name": "someone-elses", "state": "running", "stream_url": "rtsp://x/y"}, feed("a", "paused")]
    state = reconcile("a")
    assert vss.verbs("PATCH") == [] and [(s["stream_id"], s["state"]) for s in state["streams"]] == [("s-a", "queued")]


def test_a_vss_limit_lower_than_ours_queues_the_rest(vss):
    vss.limit = 1
    state = reconcile("a", "b", "c")
    assert sorted(s["state"] for s in state["streams"]) == ["queued", "queued", "running"] and state["last_error"] is None
    assert len(vss.verbs("POST")) == 2, "after the first refusal no more registrations are tried in this pass"


def test_the_tab_being_viewed_gets_the_free_slots_first(vss, no_vss_client, monkeypatch):
    monkeypatch.setattr(sync, "LIVE_STREAM_MAX", 1)
    sync._hosts[OTHER] = sync._new_host_state()
    monkeypatch.setattr(sync, "_priority_host", OTHER)
    detect_on_every_host(monkeypatch, "a")
    asyncio.run(sync._run_once())
    assert [body["tags"][1] for _m, _u, body in vss.verbs("POST")] == [OTHER]
    assert [s["state"] for s in sync._hosts[HOST]["streams"]] == ["queued"]


def test_a_host_dropped_while_its_cameras_were_looked_up_is_skipped(vss):
    asyncio.run(sync._reconcile(None, [HOST, "10.0.0.99"], [detected("a"), detected("b")]))
    assert [body["tags"][1] for _m, _u, body in vss.verbs("POST")] == [HOST] and "10.0.0.99" not in sync._hosts


def test_a_failed_register_is_reported_and_does_not_stop_the_other_cameras(vss, monkeypatch):
    async def camera_a_fails(client, method, url, **kwargs):
        if method == "POST" and kwargs["json"]["tags"][2] == "a":
            raise RuntimeError("POST /streams -> 500: boom")
        return await vss(client, method, url, **kwargs)

    monkeypatch.setattr(sync, "_call", camera_a_fails)
    state = reconcile("a", "b")
    assert state["last_error"] == "POST /streams -> 500: boom"
    assert [s["stream_name"] for s in vss.streams] == [uav_naming.stream_name(HOST, "b")]


@pytest.mark.parametrize("verb", ["DELETE", "PATCH"])
def test_a_failed_delete_or_pause_is_reported(vss, verb):
    vss.streams = [feed("a", url=f"rtsp://{HOST}:9999/a"), feed("gone", "running")]
    vss.fail[verb] = httpx.ConnectError("vss down")
    state = reconcile("a")
    assert "vss down" in state["last_error"]


def test_the_last_error_is_bounded(vss):
    vss.fail["POST"] = RuntimeError("x" * 400)
    assert len(reconcile("a", "b")["last_error"]) == 500


@pytest.mark.parametrize(
    "tags,state,host_tracked,paused",
    [
        (["uav", "10.0.0.9", "front"], "running", False, True),
        (["uav", "10.0.0.9", "front"], "paused", False, False),  # already idle
        (["uav", "10.0.0.9", "front"], "running", True, False),  # its host is tracked: its own pass decides
        (["other", "10.0.0.9", "front"], "running", False, False),  # not tagged by this app
        (["uav", "10.0.0.8", "front"], "running", False, False),  # name not built for the tagged host
    ],
)
def test_a_feed_of_a_host_nobody_tracks_any_more_is_paused(vss, tags, state, host_tracked, paused):
    name = uav_naming.stream_name("10.0.0.9", "front")
    vss.streams = [{"stream_id": "orph", "stream_name": name, "state": state, "tags": tags, "stream_url": "rtsp://10.0.0.9:8555/front"}]
    if host_tracked:
        sync._hosts["10.0.0.9"] = sync._new_host_state()
        asyncio.run(sync._reconcile(None, [HOST, "10.0.0.9"], [detected(), detected(reachable=False)]))
    else:
        reconcile()
    assert vss.patched() == ({"orph": "paused"} if paused else {})


@pytest.mark.parametrize("spelling", ["UAV1", "Uav1", "uav1"])
def test_a_host_is_tracked_under_one_spelling_whatever_its_case(spelling):
    """Host names are case-insensitive: UAV1 and uav1 must not become two hosts that fight over the same stream names."""
    assert sync.LiveSyncRequest(host=spelling).host == "uav1"


def test_an_unreachable_host_is_reported_and_keeps_its_feeds_for_now(vss):
    vss.streams = [feed("a")]
    state = reconcile("a", reachable=False)
    assert "not reachable" in state["last_error"] and vss.verbs("PATCH") == []
    assert [s["state"] for s in state["streams"]] == ["running"]


# ── one pass of the loop ──────────────────────────────────────────────────────


def test_run_once_records_a_vss_failure_on_every_tracked_host(vss, no_vss_client, monkeypatch):
    vss.fail["GET"] = RuntimeError("GET /streams -> 503: unavailable")
    sync._hosts[OTHER] = sync._new_host_state()
    detect_on_every_host(monkeypatch, "a")
    before = sync._pass_count
    asyncio.run(sync._run_once())
    assert {h: s["last_error"] for h, s in sync._hosts.items()} == {HOST: "GET /streams -> 503: unavailable", OTHER: "GET /streams -> 503: unavailable"}
    assert sync._pass_count == before + 1


def test_run_once_with_no_tracked_host_does_nothing():
    sync._hosts.clear()
    before = sync._pass_count
    asyncio.run(sync._run_once())
    assert sync._pass_count == before


@pytest.mark.parametrize("error", [asyncio.TimeoutError(), httpx.ConnectError("down"), ValueError("bad json")])
def test_a_detector_that_times_out_or_fails_means_unreachable_not_an_error(monkeypatch, error):
    async def failing(host):
        raise error

    monkeypatch.setattr(sync, "_detector", failing)
    assert asyncio.run(sync._detect(HOST)) == {"reachable": False, "cameras": []}


def test_a_slow_detector_is_given_up_on(monkeypatch):
    async def slow(host):
        await asyncio.sleep(5)

    monkeypatch.setattr(sync, "_detector", slow)
    monkeypatch.setattr(sync, "DETECT_TIMEOUT_SECONDS", 0.01)
    assert asyncio.run(sync._detect(HOST)) == {"reachable": False, "cameras": []}


def test_detect_without_configuration_is_an_error(monkeypatch):
    monkeypatch.setattr(sync, "_detector", None)
    with pytest.raises(RuntimeError, match="not configured"):
        asyncio.run(sync._detect(HOST))


def test_the_backend_configures_live_sync_with_its_own_detection():
    assert sync._detector is gs.load()._detect_running_cameras


def test_a_host_never_synced_or_with_a_starting_feed_is_settling():
    assert sync._settling() is True
    sync._hosts[HOST].update(last_sync="now", streams=[{"state": "running"}])
    assert sync._settling() is False
    sync._hosts[HOST]["streams"] = [{"state": "starting"}]
    assert sync._settling() is True


def test_the_loop_survives_a_crashing_pass_and_keeps_going(monkeypatch, patch_asyncio):
    passes = []

    async def one_pass():
        passes.append(1)
        if len(passes) == 1:
            raise ValueError("bad pass")

    async def stop_after_two(_seconds):
        if len(passes) >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(sync, "_run_once", one_pass)
    patch_asyncio(sync, sleep=stop_after_two)
    monkeypatch.setattr(sync, "FAST_SYNC_SECONDS", 0.001)

    async def go():
        sync._kick.set()
        await sync._loop()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(go())
    assert len(passes) == 2


def test_only_one_loop_runs_however_often_a_tab_asks(monkeypatch):
    async def idle():
        await asyncio.Event().wait()

    monkeypatch.setattr(sync, "_loop", idle)

    async def go():
        sync._ensure_loop()
        first = sync._task
        sync._ensure_loop()
        same = sync._task is first
        first.cancel()
        return same

    assert asyncio.run(go()) is True


# ── the API ───────────────────────────────────────────────────────────────────


@pytest.fixture
def api(client, vss, no_vss_client, monkeypatch):
    """The live-sync routes with search on, no background loop and a VSS that needs no network."""
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    monkeypatch.setattr(sync, "_ensure_loop", lambda: None)
    monkeypatch.setattr(sync, "KICK_WAIT_SECONDS", 0)
    return client


def test_live_sync_is_off_unless_search_is_enabled(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", False)
    assert client.get("/api/search/live-sync").status_code == 404
    assert client.post("/api/search/live-sync", json={"host": HOST}).status_code == 404
    assert client.request("DELETE", "/api/search/live-sync", json={"host": HOST}).status_code == 404
    assert client.delete("/api/search/live-sync").status_code == 404


@pytest.mark.parametrize("body", [{}, {"host": ""}, {"host": "a b"}, {"host": "a/b"}, {"host": "a;b"}, {"host": "$(id)"}, {"host": "a\n"}, {"host": "x" * 254}])
def test_a_bad_host_is_refused(api, body):
    assert api.post("/api/search/live-sync", json=body).status_code == 422
    assert api.request("DELETE", "/api/search/live-sync", json=body).status_code == 422
    assert list(sync._hosts) == [HOST]


def test_the_status_lists_tracked_hosts_and_the_capacity(api):
    sync._hosts[HOST].update(last_sync="t", last_error="e", streams=[{"camera": "a"}])
    assert api.get("/api/search/live-sync").json() == {
        "enabled": True,
        "interval_seconds": sync.SYNC_INTERVAL_SECONDS,
        "capacity": {"limit": sync.LIVE_STREAM_MAX, "active": 0},
        "hosts": {HOST: {"host": HOST, "last_sync": "t", "last_error": "e", "streams": [{"camera": "a"}]}},
    }


def test_the_stream_limit_equals_the_dataprep_limit_in_compose():
    """VSS dataprep refuses more live streams than MM_DATAPREP_LIVE_STREAM_MAX_CONCURRENT (HTTP 503)."""
    compose = (repo.GS / "docker-compose-vss.yml").read_text(encoding="utf-8")
    env = repo.env_keys(repo.GS / ".env.example")
    assert "MM_DATAPREP_LIVE_STREAM_MAX_CONCURRENT: ${VSS_LIVE_STREAM_MAX_CONCURRENT:-8}" in compose
    assert "VSS_LIVE_STREAM_MAX_CONCURRENT=${VSS_LIVE_STREAM_MAX_CONCURRENT:-8}" in (repo.GS / "docker-compose.yml").read_text(encoding="utf-8")
    assert env["VSS_LIVE_STREAM_MAX_CONCURRENT"] == "8" == str(sync.LIVE_STREAM_MAX)


def test_starting_tracks_the_host_and_gives_its_tab_priority(api):
    reply = api.post("/api/search/live-sync", json={"host": "10.0.0.8"})
    assert reply.status_code == 200 and sync._priority_host == "10.0.0.8" and "10.0.0.8" in reply.json()["hosts"]


def test_starting_an_already_tracked_host_keeps_its_state(api):
    sync._hosts[HOST]["last_sync"] = "earlier"
    api.post("/api/search/live-sync", json={"host": HOST})
    assert sync._hosts[HOST]["last_sync"] == "earlier"


def test_a_background_tab_is_tracked_without_taking_the_priority(api):
    api.post("/api/search/live-sync", json={"host": "10.0.0.8"})
    api.post("/api/search/live-sync", json={"host": "10.0.0.9", "background": True})
    assert sync._priority_host == "10.0.0.8" and "10.0.0.9" in sync._hosts


def test_starting_answers_with_the_state_of_the_pass_it_triggered(api, monkeypatch):
    monkeypatch.setattr(sync, "KICK_WAIT_SECONDS", 5)

    async def one_pass():
        sync._hosts["10.0.0.8"]["last_sync"] = "after the pass"
        sync._pass_count += 1

    monkeypatch.setattr(sync, "_ensure_loop", lambda: asyncio.get_running_loop().create_task(one_pass()))
    assert api.post("/api/search/live-sync", json={"host": "10.0.0.8"}).json()["hosts"]["10.0.0.8"]["last_sync"] == "after the pass"


def test_stopping_a_host_pauses_its_running_feeds_and_forgets_it(api, vss):
    other = uav_naming.stream_name("10.0.0.9", "front")
    vss.streams = [
        feed("front"),
        feed("back", "paused"),
        feed("broken", "error"),
        {"stream_id": "o", "stream_name": other, "state": "running", "stream_url": "x", "tags": []},
        "junk",
    ]
    uav_naming.register(uav_naming.stream_name(HOST, "front"), HOST, "front")
    uav_naming.note_known(HOST, ["front"])
    sync._priority_host = HOST
    sync._kick.clear()
    reply = api.request("DELETE", "/api/search/live-sync", json={"host": HOST})
    assert reply.status_code == 200 and reply.json()["hosts"] == {} and sync._priority_host is None
    assert vss.patched() == {"s-front": "paused"}
    assert uav_naming.hosts_and_cameras() == {} and sync._kick.is_set(), "queued feeds of other hosts may take the freed slots"


def test_stopping_a_host_survives_a_vss_failure(api, vss):
    vss.fail["GET"] = httpx.ConnectError("vss down")
    assert api.request("DELETE", "/api/search/live-sync", json={"host": HOST}).status_code == 200
    assert HOST not in sync._hosts


def test_stopping_an_untracked_host_changes_nothing(api, vss):
    assert api.request("DELETE", "/api/search/live-sync", json={"host": "10.0.0.77"}).status_code == 200
    assert HOST in sync._hosts and vss.calls == []


def test_stopping_without_a_host_stops_tracking_every_host(api, vss):
    sync._hosts["10.0.0.9"] = sync._new_host_state()
    assert api.delete("/api/search/live-sync").status_code == 200
    assert sync._hosts == {} and len(vss.verbs("GET")) == 2


class _Reply:
    def __init__(self, status, body):
        self.status_code, self._body, self.text, self.headers = status, body, str(body), {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class _Client:
    def __init__(self, reply):
        self.reply = reply

    async def request(self, *_args, **_kwargs):
        return self.reply


@pytest.mark.parametrize("body,expected", [({"ok": 1}, {"ok": 1}), (ValueError("not json"), None)], ids=["json", "not-json"])
def test_a_vss_answer_is_its_json_or_none(body, expected):
    assert asyncio.run(sync._call(_Client(_Reply(200, body)), "GET", "/streams")) == expected


@pytest.mark.parametrize("status", [400, 404, 500, 503])
def test_a_vss_error_status_raises_with_the_method_url_and_status(status):
    with pytest.raises(RuntimeError, match=f"POST /streams -> {status}"):
        asyncio.run(sync._call(_Client(_Reply(status, {"detail": "no"})), "POST", "/streams"))


@pytest.mark.parametrize(
    "listing,expected",
    [
        ({"streams": [{"stream_id": "a"}, "junk", None]}, [{"stream_id": "a"}]),
        ({"streams": "not a list"}, []),
        (["not", "an", "object"], []),
        (None, []),
    ],
    ids=["mixed", "streams-not-a-list", "list", "empty-body"],
)
def test_a_streams_listing_of_any_shape_gives_only_its_stream_records(listing, expected):
    assert sync._stream_list(listing) == expected
