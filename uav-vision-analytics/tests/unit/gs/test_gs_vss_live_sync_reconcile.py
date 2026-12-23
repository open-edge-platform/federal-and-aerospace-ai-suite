# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GS-13: one reconciliation pass of the live feeds against a fake VSS (register, pause, resume, delete, queue, errors)."""
import asyncio
import contextlib

import httpx
import pytest

from lib import gs

gs.load()
import uav_naming  # noqa: E402
import vss_live_sync as sync  # noqa: E402
import vss_search  # noqa: E402

HOST = "10.0.0.5"


class FakeVss:
    """The few stream calls of VSS: list, register, patch state, delete."""

    def __init__(self, streams=None):
        self.streams = list(streams or [])
        self.calls = []
        self.fail = {}                 # (method) -> exception to raise
        self.limit = None              # registering beyond this many answers "Maximum of N"

    async def __call__(self, client, method, url, **kwargs):
        self.calls.append((method, url, kwargs.get("json")))
        if method in self.fail:
            raise self.fail[method]
        if method == "GET":
            return {"streams": [dict(s) for s in self.streams]}
        if method == "POST":
            if self.limit is not None and len(self.streams) >= self.limit:
                raise RuntimeError("POST /streams -> 400: Maximum of 1 live streams")
            body = kwargs["json"]
            self.streams.append({"stream_id": f"id{len(self.streams)}", "stream_name": body["stream_name"],
                                 "stream_url": body["stream_url"], "state": "running", "tags": body["tags"]})
            return {}
        stream_id = url.rsplit("/", 1)[1]
        target = next(s for s in self.streams if s["stream_id"] == stream_id)
        if method == "PATCH":
            target["state"] = kwargs["json"]["state"]
        else:
            self.streams.remove(target)
        return {}

    def verbs(self, method):
        return [c for c in self.calls if c[0] == method]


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


@pytest.fixture
def vss(monkeypatch):
    fake = FakeVss()
    monkeypatch.setattr(sync, "_call", fake)
    return fake


def detected(*cameras, reachable=True):
    return {"reachable": reachable, "cameras": [{"camera": c} for c in cameras]}


def reconcile(*cameras, reachable=True):
    asyncio.run(sync._reconcile(None, [HOST], [detected(*cameras, reachable=reachable)]))
    return sync._hosts[HOST]


def feed(camera, state="running", url=None, tags=None):
    name = uav_naming.stream_name(HOST, camera)
    return {"stream_id": f"s-{camera}", "stream_name": name, "state": state, "tags": tags or ["uav", HOST, camera, name],
            "stream_url": url or f"rtsp://{HOST}:8555/{camera}"}


def test_a_new_camera_is_registered_once_with_its_four_tags(vss):
    state = reconcile("front")
    post = vss.verbs("POST")
    assert len(post) == 1
    body = post[0][2]
    assert body["stream_url"] == f"rtsp://{HOST}:8555/front" and body["tags"][:3] == ["uav", HOST, "front"] and len(body["tags"]) == 4
    assert [s["camera"] for s in state["streams"]] == ["front"] and state["last_error"] is None and state["last_sync"]


def test_a_second_pass_changes_nothing(vss):
    reconcile("front")
    vss.calls.clear()
    reconcile("front")
    assert [c for c in vss.calls if c[0] != "GET"] == []


def test_a_paused_feed_is_resumed_and_a_stopped_camera_is_paused(vss):
    vss.streams = [feed("front", "paused"), feed("gone", "running")]
    reconcile("front")
    patches = {c[1].rsplit("/", 1)[1]: c[2]["state"] for c in vss.verbs("PATCH")}
    assert patches == {"s-front": "running", "s-gone": "paused"}


def test_a_feed_that_moved_is_deleted_and_registered_again(vss):
    vss.streams = [feed("front", url=f"rtsp://{HOST}:9999/front")]
    reconcile("front")
    assert len(vss.verbs("DELETE")) == 1 and len(vss.verbs("POST")) == 1


def test_a_duplicate_stream_with_the_same_source_url_is_removed_before_slots_are_given_out(vss, monkeypatch):
    monkeypatch.setattr(sync, "LIVE_STREAM_MAX", 1)
    duplicate = {"stream_id": "dup", "stream_name": "manual-copy", "stream_url": f"rtsp://{HOST}:8555/front", "state": "running", "tags": []}
    vss.streams = [duplicate]
    reconcile("front")
    assert [c[1] for c in vss.verbs("DELETE")] == ["/streams/dup"]
    assert [s["stream_name"] for s in vss.streams] == [uav_naming.stream_name(HOST, "front")], "the canonical feed took the freed slot"


def test_cameras_beyond_the_live_stream_limit_are_queued_not_failed(vss, monkeypatch):
    monkeypatch.setattr(sync, "LIVE_STREAM_MAX", 1)
    state = reconcile("a", "b")
    assert len(vss.verbs("POST")) == 1
    by_camera = {s["camera"]: s["state"] for s in state["streams"]}
    assert sorted(by_camera.values()) == ["queued", "running"] and state["last_error"] is None


def test_a_vss_limit_lower_than_ours_queues_the_rest(vss):
    vss.limit = 1
    state = reconcile("a", "b")
    assert sorted(s["state"] for s in state["streams"]) == ["queued", "running"] and state["last_error"] is None


def test_a_failed_register_is_reported_and_does_not_stop_the_other_cameras(vss, monkeypatch):
    original = vss.__call__

    async def flaky(client, method, url, **kwargs):
        if method == "POST" and kwargs["json"]["tags"][2] == "a":
            raise RuntimeError("POST /streams -> 500: boom")
        return await original(client, method, url, **kwargs)

    monkeypatch.setattr(sync, "_call", flaky)
    state = reconcile("a", "b")
    assert "boom" in state["last_error"]
    assert [s["stream_name"] for s in vss.streams] == [uav_naming.stream_name(HOST, "b")]


@pytest.mark.parametrize("verb", ["DELETE", "PATCH"])
def test_a_failed_delete_or_pause_is_reported(vss, verb):
    vss.streams = [feed("a", url=f"rtsp://{HOST}:9999/a"), feed("gone", "running")]
    vss.fail[verb] = httpx.ConnectError("vss down")
    state = reconcile("a")
    assert state["last_error"] and "vss down" in state["last_error"]


def test_a_feed_of_a_host_nobody_tracks_any_more_is_paused(vss):
    other = "10.0.0.9"
    name = uav_naming.stream_name(other, "front")
    vss.streams = [{"stream_id": "orph", "stream_name": name, "state": "running", "tags": ["uav", other, "front", name],
                    "stream_url": f"rtsp://{other}:8555/front"}]
    uav_naming.register(name, other, "front")
    reconcile()
    assert [(c[1], c[2]["state"]) for c in vss.verbs("PATCH")] == [("/streams/orph", "paused")]


def test_an_unreachable_host_is_reported_and_keeps_its_feeds_for_now(vss):
    vss.streams = [feed("a")]
    state = reconcile("a", reachable=False)
    assert "not reachable" in state["last_error"] and vss.verbs("PATCH") == []


def test_run_once_records_a_vss_failure_on_every_tracked_host(monkeypatch):
    async def down(client, method, url, **kwargs):
        raise RuntimeError("GET /streams -> 503: unavailable")

    async def detector(host):
        return detected("a")

    @contextlib.asynccontextmanager
    async def client(**_):
        yield None

    sync.configure(detector, 8555)
    monkeypatch.setattr(sync, "_call", down)
    monkeypatch.setattr(vss_search, "_client", lambda **kw: client())
    before = sync._pass_count
    asyncio.run(sync._run_once())
    assert "unavailable" in sync._hosts[HOST]["last_error"] and sync._pass_count == before + 1


def test_run_once_with_no_tracked_host_does_nothing(monkeypatch):
    sync._hosts.clear()
    before = sync._pass_count
    asyncio.run(sync._run_once())
    assert sync._pass_count == before


def test_the_detector_timing_out_means_unreachable_not_an_error(monkeypatch):
    async def slow(host):
        await asyncio.sleep(5)

    sync.configure(slow, 8555)
    monkeypatch.setattr(sync, "DETECT_TIMEOUT_SECONDS", 0.01)
    assert asyncio.run(sync._detect(HOST)) == {"reachable": False, "cameras": []}


def test_detect_without_configuration_is_an_error(monkeypatch):
    monkeypatch.setattr(sync, "_detector", None)
    with pytest.raises(RuntimeError):
        asyncio.run(sync._detect(HOST))
