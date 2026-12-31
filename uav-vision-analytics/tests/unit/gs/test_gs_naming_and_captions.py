# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Host-qualified stream names (several UAVs, same camera names) and the caption history."""

import asyncio
import json
import types
from collections import deque

import pytest

from lib import gs

gs.load()  # puts backend/ on sys.path
import caption_log  # noqa: E402
import uav_naming as naming  # noqa: E402

# ── host tags and stream names ────────────────────────────────────────────────


def test_the_host_tag_is_a_readable_slug_plus_a_digest():
    tag = naming.host_tag("10.2.3.4")
    assert tag.startswith("10-2-3-4-") and len(tag.rsplit("-", 1)[1]) == 8


def test_hosts_that_slug_the_same_still_get_different_tags():
    """'10.2.3.4' and '10-2-3-4' must never share VSS streams."""
    assert naming.host_tag("10.2.3.4") != naming.host_tag("10-2-3-4")


def test_the_tag_is_stable_case_insensitive_and_bounded():
    assert naming.host_tag("UAV1.Example.com") == naming.host_tag("uav1.example.com") == naming.host_tag(" uav1.example.com ")
    assert len(naming.host_tag("a" * 253)) <= 24 + 1 + 8
    assert naming.host_tag("").startswith("host-")


def test_stream_names_have_the_managed_shape_and_split_back_into_the_camera():
    name = naming.stream_name("10.0.0.5", "uav-front-camera")
    assert naming.MANAGED_NAME.fullmatch(name) and naming.is_managed_name(name)
    assert naming.camera_of(name) == "uav-front-camera"
    assert name.startswith("uav-10-0-0-5-") and name.endswith("--uav-front-camera")


def test_two_uavs_with_the_same_camera_name_get_different_streams():
    assert naming.stream_name("10.0.0.5", "uav-front-camera") != naming.stream_name("10.0.0.6", "uav-front-camera")


def test_ownership_of_a_stream_name_needs_no_registry():
    mine = naming.stream_name("10.0.0.5", "cam")
    assert naming.owns(mine, "10.0.0.5") and not naming.owns(mine, "10.0.0.6")
    assert not naming.owns("", "10.0.0.5") and not naming.owns(None, "10.0.0.5")


def test_legacy_names_are_recognised_but_have_no_host():
    assert naming.is_managed_name("uav-front-camera") and naming.LEGACY_NAME.fullmatch("uav-front-camera")
    assert naming.camera_of("uav-front-camera") is None
    assert not naming.is_managed_name("my-own-stream") and not naming.is_managed_name("") and not naming.is_managed_name(None)


def test_the_registry_registers_looks_up_and_unregisters_a_stream():
    naming.register("n1", "10.0.0.5", "cam")
    assert naming.info_for("n1") == ("10.0.0.5", "cam") and naming.stream_names_for_host("10.0.0.5") == {"n1"}
    naming.unregister("n1")
    assert naming.info_for("n1") is None
    naming.unregister("never-registered")


def test_replacing_a_hosts_registry_drops_cameras_that_are_gone_and_keeps_legacy_claims():
    gone, kept = naming.stream_name("10.0.0.5", "gone"), naming.stream_name("10.0.0.5", "kept")
    other = naming.stream_name("10.0.0.6", "cam")
    naming.register(gone, "10.0.0.5", "gone")
    naming.register(other, "10.0.0.6", "cam")
    naming.register("uav-legacy", "10.0.0.5", "uav-legacy")
    naming.replace_host_registry("10.0.0.5", {kept: "kept"})
    assert naming.info_for(gone) is None and naming.info_for(kept) == ("10.0.0.5", "kept")
    assert naming.info_for(other) == ("10.0.0.6", "cam"), "another host's entries must stay"
    assert naming.info_for("uav-legacy") == ("10.0.0.5", "uav-legacy"), "legacy claims are not touched"


def test_the_search_sources_combine_known_and_registered_cameras_until_a_host_is_forgotten():
    naming.note_known("10.0.0.5", ["b", "a"])
    naming.register(naming.stream_name("10.0.0.6", "z"), "10.0.0.6", "z")
    assert naming.hosts_and_cameras() == {"10.0.0.5": ["a", "b"], "10.0.0.6": ["z"]}
    naming.note_known("10.0.0.5", [])
    assert "10.0.0.5" not in naming.hosts_and_cameras()
    naming.note_known("10.0.0.5", ["a"])
    naming.forget_host("10.0.0.5")
    assert "10.0.0.5" not in naming.hosts_and_cameras()


# ── caption history ───────────────────────────────────────────────────────────


class FakeMqtt:
    instances = []

    def __init__(self, *_a, **_k):
        self.stopped = self.disconnected = False
        self.subscribed = []
        FakeMqtt.instances.append(self)

    def reconnect_delay_set(self, **_k):
        pass

    def connect_async(self, host, port, keepalive):
        self.target = (host, port, keepalive)

    def loop_start(self):
        pass

    def loop_stop(self):
        self.stopped = True

    def disconnect(self):
        self.disconnected = True

    def subscribe(self, topic):
        self.subscribed.append(topic)


@pytest.fixture
def captions(monkeypatch):
    FakeMqtt.instances = []
    monkeypatch.setattr(caption_log.mqtt, "Client", FakeMqtt)
    monkeypatch.setattr(caption_log, "CAPTION_BUFFER_SIZE", 50)
    return caption_log


def message(payload):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return types.SimpleNamespace(payload=body)


def test_a_subscriber_connects_to_the_uav_broker_and_subscribes_on_connect(captions):
    async def scenario():
        await captions.note_active("10.0.0.5", "front", "uav/caption/front")
        sub = captions._subscribers[("10.0.0.5", "front")]
        client = FakeMqtt.instances[0]
        assert client.target == ("10.0.0.5", captions.REMOTE_MQTT_PORT, 30)
        sub._on_connect(client, None, None, 0)
        assert client.subscribed == ["uav/caption/front"]
        sub._on_connect(client, None, None, 5)
        assert client.subscribed == ["uav/caption/front"], "no subscription after a refused connection"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "payload,captions_read",
    [
        ({"metadata": {"result": "A car on the road"}, "metrics": {}}, ["A car on the road"]),
        ({"metadata": {"caption": "c"}}, ["c"]),
        ({"metadata": {"text": "t"}}, ["t"]),
        ({"caption": "flat"}, ["flat"]),
        ({"text": "flat2"}, ["flat2"]),
        ({"message": "m"}, ["m"]),
        # no caption in the message: ignored
        (b"not json", []),
        (b"\xff\xfe", []),
        ({"metadata": {}}, []),
        ({"other": 1}, []),
        ([1, 2], []),
        ("text only", []),
        ({"metadata": {"result": ""}}, []),
    ],
)
def test_the_caption_is_read_from_every_known_payload_shape(captions, payload, captions_read):
    async def scenario():
        await captions.note_active("h", "c", "uav/caption/c")
        captions._subscribers[("h", "c")]._on_message(None, None, message(payload))
        await asyncio.sleep(0)
        assert [e.text for e in captions.get_captions("h", "c", 0)] == captions_read

    asyncio.run(scenario())


def test_captions_are_returned_oldest_first_and_filtered_by_time(captions):
    async def scenario():
        await captions.note_active("h", "c", "t")
        buffer = captions._subscribers[("h", "c")].buffer
        for ts, text in ((100.0, "old"), (200.0, "mid"), (300.0, "new")):
            buffer.append(captions.CaptionEntry(ts=ts, text=text, raw={}))
        assert [e.text for e in captions.get_captions("h", "c", 0)] == ["old", "mid", "new"]
        assert [e.text for e in captions.get_captions("h", "c", 200.0)] == ["mid", "new"]
        assert captions.get_captions("h", "other", 0) == [] and captions.get_captions("x", "c", 0) == []

    asyncio.run(scenario())


def test_the_buffer_keeps_only_the_newest_captions(captions):
    async def scenario():
        await captions.note_active("h", "c", "t")
        sub = captions._subscribers[("h", "c")]
        for i in range(80):
            sub._on_message(None, None, message({"caption": f"c{i}"}))
        await asyncio.sleep(0)
        texts = [e.text for e in captions.get_captions("h", "c", 0)]
        assert len(texts) == 50 and texts[0] == "c30" and texts[-1] == "c79"
        assert isinstance(sub.buffer, deque) and sub.buffer.maxlen == 50

    asyncio.run(scenario())


def test_noting_the_same_camera_again_keeps_the_subscriber_but_a_new_topic_replaces_it(captions):
    async def scenario():
        await captions.note_active("h", "c", "uav/caption/a")
        first = captions._subscribers[("h", "c")]
        await captions.note_active("h", "c", "uav/caption/a")
        assert captions._subscribers[("h", "c")] is first and len(FakeMqtt.instances) == 1
        await captions.note_active("h", "c", "uav/caption/b")
        assert captions._subscribers[("h", "c")] is not first and FakeMqtt.instances[0].stopped
        assert captions._subscribers[("h", "c")].topic == "uav/caption/b"

    asyncio.run(scenario())


def test_known_cameras_of_a_host_are_sorted(captions):
    async def scenario():
        for camera in ("zeta", "alpha"):
            await captions.note_active("h", camera, f"uav/caption/{camera}")
        await captions.note_active("other", "x", "t")
        assert captions.known_cameras("h") == ["alpha", "zeta"] and captions.known_cameras("none") == []

    asyncio.run(scenario())


def test_idle_subscribers_are_dropped_and_disconnected_and_the_cleanup_ends(captions, monkeypatch):
    monkeypatch.setattr(captions, "GC_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(captions, "IDLE_TTL_SECONDS", -1.0)

    async def scenario():
        await captions.note_active("h", "c", "t")
        await asyncio.wait_for(captions._gc_task, 1)
        assert captions._subscribers == {} and FakeMqtt.instances[0].stopped and FakeMqtt.instances[0].disconnected

    asyncio.run(scenario())


def test_active_subscribers_survive_the_cleanup(captions, monkeypatch):
    monkeypatch.setattr(captions, "GC_INTERVAL_SECONDS", 0)

    async def scenario():
        await captions.note_active("h", "c", "t")
        for _ in range(20):  # twenty cleanup rounds
            await asyncio.sleep(0)
        assert ("h", "c") in captions._subscribers and not captions._gc_task.done()
        assert not FakeMqtt.instances[0].stopped

    asyncio.run(scenario())


def test_only_one_cleanup_task_runs_and_a_finished_one_is_restarted(captions):
    async def scenario():
        await captions.note_active("h", "a", "t")
        first = captions._gc_task
        await captions.note_active("h", "b", "t")
        assert captions._gc_task is first
        first.cancel()
        await asyncio.sleep(0)
        await captions.note_active("h", "a", "t")
        assert captions._gc_task is not first and not captions._gc_task.done()

    asyncio.run(scenario())
