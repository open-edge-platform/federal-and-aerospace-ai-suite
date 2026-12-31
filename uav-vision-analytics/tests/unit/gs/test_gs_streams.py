# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The streams of the ground-station backend (metrics, captions), TLS settings, session keep-warm, pipeline lookups."""

import asyncio
import json
import types

import httpx
import pytest
from fastapi import HTTPException

from lib import gs

main = gs.load()


def mock_httpx(monkeypatch, handler):
    """Every httpx.AsyncClient the backend opens talks to `handler` instead of the network."""
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.pop("verify", None)
        kwargs.pop("trust_env", None)
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(main.httpx, "AsyncClient", factory)


async def take(response, count):
    """The first `count` events of a streaming response, then close it."""
    out = []
    try:
        async for chunk in response.body_iterator:
            out.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
            if len(out) >= count:
                break
    finally:
        await response.body_iterator.aclose()
    return out


# ── TLS to the UAV host ────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", ["", "false", "0", "no", "off", "nonsense"])
def test_certificates_of_the_uav_host_are_not_checked_unless_asked(monkeypatch, value, caplog):
    monkeypatch.setenv("REMOTE_TLS_VERIFY", value)
    assert main._remote_tls_verify() is False
    assert "not verified" in caplog.text


@pytest.mark.parametrize("value", ["1", "true", "YES", "On"])
def test_verification_uses_the_system_authorities_by_default(monkeypatch, value):
    monkeypatch.setenv("REMOTE_TLS_VERIFY", value)
    monkeypatch.delenv("REMOTE_TLS_CA_BUNDLE", raising=False)
    assert main._remote_tls_verify() is True


def test_verification_can_trust_a_bundle_of_the_uav_hosts(monkeypatch):
    seen = []
    monkeypatch.setenv("REMOTE_TLS_VERIFY", "true")
    monkeypatch.setenv("REMOTE_TLS_CA_BUNDLE", "/etc/uav/ca.pem")
    monkeypatch.setattr(main.ssl, "create_default_context", lambda cafile=None: seen.append(cafile) or "context")
    assert main._remote_tls_verify() == "context" and seen == ["/etc/uav/ca.pem"]


# ── destination.frame shapes ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "destination,path,expected",
    [
        ({"frame": {"path": "a"}}, "a", {"path": "a"}),
        ({"frame": {"path": "a"}}, "b", None),
        ({"frame": [{"path": "a", "type": "rtsp"}, {"path": "a", "type": "webrtc"}]}, "a", {"path": "a", "type": "rtsp"}),
        ({"frame": [{"path": "a"}, "junk", {"path": "b"}]}, "b", {"path": "b"}),
        ({"frame": [{"path": "a"}]}, "z", None),
        ({"frame": "text"}, "a", None),
        ({}, "a", None),
        ("not a dict", "a", None),
    ],
)
def test_the_matching_destination_frame_is_found_in_every_shape(destination, path, expected):
    assert main._dest_frame_for_path(destination, path) == expected


@pytest.mark.parametrize(
    "destination,expected",
    [
        ({"frame": {"path": "a"}}, ["a"]),
        ({"frame": [{"path": "a"}, "junk", {"path": "b"}]}, ["a", "b"]),
        ({"frame": 3}, []),
        (None, []),
    ],
)
def test_every_destination_path_is_listed_in_every_shape(destination, expected):
    assert main._dest_frame_paths(destination) == expected


# ── running pipelines of a host ────────────────────────────────────────────────


def dlsps_handler(routes):
    def handler(request):
        reply = routes.get(request.url.path)
        return httpx.Response(reply[0], json=reply[1]) if isinstance(reply, tuple) else httpx.Response(200, json=reply)

    return handler


def lookup(monkeypatch, routes, **kw):
    mock_httpx(monkeypatch, dlsps_handler(routes))

    async def go():
        async with httpx.AsyncClient(base_url="http://uav") as client:
            return await main._instances_with_requests(client, "http://uav", **{"running_only": False, **kw})

    return asyncio.run(go())


def test_running_instances_come_first_with_their_requests(monkeypatch):
    routes = {
        "/pipelines/status": [{"id": "old", "state": "ABORTED", "start_time": 1}, {"id": "live", "state": "RUNNING", "start_time": 5}],
        "/pipelines/live": {"request": {"pipeline": {"version": "p"}}},
        "/pipelines/old": {"request": {}},
    }
    found = lookup(monkeypatch, routes)
    assert [inst["id"] for inst, _ in found] == ["live", "old"] and found[0][1] == {"pipeline": {"version": "p"}}


def test_only_running_instances_can_be_asked_for(monkeypatch):
    routes = {"/pipelines/status": [{"id": "a", "state": "ABORTED"}, {"id": "b", "state": "RUNNING"}], "/pipelines/b": {"request": {}}}
    assert [i["id"] for i, _ in lookup(monkeypatch, routes, running_only=True)] == ["b"]


def test_a_status_that_is_not_a_list_has_no_instances(monkeypatch):
    assert lookup(monkeypatch, {"/pipelines/status": {"error": "x"}}) == []


def test_instances_without_an_id_or_without_details_are_left_out(monkeypatch):
    routes = {"/pipelines/status": [{"state": "RUNNING"}, {"id": "gone", "state": "RUNNING"}], "/pipelines/gone": (404, {})}
    assert lookup(monkeypatch, routes) == []


def test_a_status_error_is_raised_for_the_caller(monkeypatch):
    with pytest.raises(httpx.HTTPStatusError):
        lookup(monkeypatch, {"/pipelines/status": (500, {})})


# ── keeping the caption subscribers warm ───────────────────────────────────────


def test_every_connected_host_with_captions_is_kept_warm_and_a_down_host_is_skipped(monkeypatch, patch_asyncio):
    noted, sleeps = [], []
    main._sessions.update({"10.0.0.1": {}, "10.0.0.2": {}})
    monkeypatch.setattr(main, "_remote_base", lambda host: f"http://{host}")

    async def fake_instances(client, base, running_only=False):
        if "0.2" in base:
            raise httpx.ConnectError("down")
        return [({"id": "i"}, {})]

    monkeypatch.setattr(main, "_instances_with_requests", fake_instances)
    monkeypatch.setattr(
        main,
        "_cameras_from",
        lambda instances: [{"camera": "front", "captioning": True, "mqtt_topic": "uav/caption/front"}, {"camera": "back", "captioning": False}],
    )

    async def note(host, camera, topic):
        noted.append((host, camera, topic))

    async def stop_after_one(seconds):
        sleeps.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr(main.caption_log, "note_active", note)
    patch_asyncio(main, sleep=stop_after_one)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main._sessions_keepwarm_loop())
    assert noted == [("10.0.0.1", "front", "uav/caption/front")] and sleeps == [main._SESSION_KEEPWARM_INTERVAL_SECONDS]


def test_an_unexpected_error_does_not_end_the_keep_warm_loop(monkeypatch, caplog, patch_asyncio):
    main._sessions["10.0.0.1"] = {}
    rounds = []

    async def explode(client, base, running_only=False):
        raise KeyError("surprise")

    async def stop_on_second(seconds):
        rounds.append(1)
        if len(rounds) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(main, "_instances_with_requests", explode)
    patch_asyncio(main, sleep=stop_on_second)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main._sessions_keepwarm_loop())
    assert len(rounds) == 2 and "unexpected error in keep-warm loop" in caplog.text


# ── metrics streams ────────────────────────────────────────────────────────────


def sse(status=200, body=b"data: {}\n\n"):
    return lambda request: httpx.Response(status, content=body, headers={"content-type": "text/event-stream"})


def refuse(request):
    raise httpx.ConnectError("refused")


def multi_host_events(hosts, count):
    """The first `count` events of the several-hosts metrics stream, as JSON."""

    async def go():
        response = await main.metrics_stream_multi(hosts=hosts)
        return await asyncio.wait_for(take(response, count), 5)

    return [json.loads(event[len("data: ") :]) for event in asyncio.run(go())]


@pytest.mark.parametrize("endpoint", ["local", "single"])
@pytest.mark.parametrize(
    "upstream,expected",
    [
        (sse(200, b'data: {"cpu": 1}\n\n'), ['data: {"cpu": 1}']),
        (sse(503), ['event: error\ndata: {"status": 503}']),
        (refuse, ["event: error", "refused"]),
    ],
    ids=["relayed", "error-status", "unreachable"],
)
def test_a_metrics_stream_relays_the_events_or_reports_a_failure_as_an_event(monkeypatch, endpoint, upstream, expected):
    mock_httpx(monkeypatch, upstream)
    response = asyncio.run(main.local_metrics_stream() if endpoint == "local" else main.metrics_stream(host="10.0.0.1"))
    assert response.media_type == "text/event-stream"
    first = asyncio.run(take(response, 1))[0]
    assert all(part in first for part in expected)


def test_several_hosts_share_one_stream_and_every_event_names_its_host(monkeypatch):
    def handler(request):
        if request.url.host == "10.0.0.3":
            return httpx.Response(500)
        return httpx.Response(200, content=b'retry: 1\n\ndata: not json\n\ndata: {"cpu": 7}\n\n', headers={"content-type": "text/event-stream"})

    mock_httpx(monkeypatch, handler)
    monkeypatch.setattr(main, "METRICS_RECONNECT_DELAY_S", 0.01)
    monkeypatch.setattr(main, "_remote_base", lambda host: f"http://{host}")
    events = multi_host_events("10.0.0.1,10.0.0.3", 2)
    assert {"host": "10.0.0.1", "cpu": 7} in events and {"host": "10.0.0.3", "error": "status 500"} in events


def test_a_host_that_cannot_be_reached_is_reported_and_retried(monkeypatch):
    attempts = []

    def count_and_refuse(request):
        attempts.append(1)
        refuse(request)

    mock_httpx(monkeypatch, count_and_refuse)
    monkeypatch.setattr(main, "METRICS_RECONNECT_DELAY_S", 0.01)
    events = multi_host_events("10.0.0.1", 2)
    assert all(e["host"] == "10.0.0.1" and "refused" in e["error"] for e in events) and len(attempts) >= 2


def test_a_frame_that_is_not_an_object_does_not_end_the_host_stream(monkeypatch):
    mock_httpx(monkeypatch, sse(200, b'data: [1]\n\ndata: {"cpu": 7}\n\n'))
    monkeypatch.setattr(main, "METRICS_RECONNECT_DELAY_S", 0)
    assert multi_host_events("10.0.0.1", 1) == [{"cpu": 7, "host": "10.0.0.1"}]


@pytest.mark.parametrize(
    "hosts",
    [
        "",
        ",,",
        "a b",
        "http://evil",
        "1.2.3.4/../x",
        "10.0.0.1,-bad",
        "10.0.0.1\n",
    ],
)
def test_a_bad_host_list_is_refused(hosts):
    with pytest.raises(HTTPException) as caught:
        asyncio.run(main.metrics_stream_multi(hosts=hosts))
    assert caught.value.status_code == 400


# ── caption streams over MQTT ──────────────────────────────────────────────────


class FakeMqtt:
    """paho's MQTT client; `connect_error` set on the class makes every connect fail with it."""

    instances: list = []
    connect_error = None

    def __init__(self, *_a, **_k):
        FakeMqtt.instances.append(self)
        self.subscribed, self.events = [], []

    def connect(self, host, port, keepalive=60):
        if self.connect_error:
            raise self.connect_error
        self.events.append(("connect", host, port))

    def subscribe(self, topic):
        self.subscribed.append(topic)

    def loop_start(self):
        self.events.append("loop_start")

    def loop_stop(self):
        self.events.append("loop_stop")

    def disconnect(self):
        self.events.append("disconnect")


@pytest.fixture
def mqtt(monkeypatch):
    FakeMqtt.instances.clear()
    monkeypatch.setattr(main, "mqtt", types.SimpleNamespace(Client=FakeMqtt, CallbackAPIVersion=types.SimpleNamespace(VERSION2=2)))
    return FakeMqtt


def run_captions(stream, count, result_code=0, payloads=()):
    """Opens a caption stream, lets the broker accept (or refuse) the connection and deliver `payloads`; returns (client, first events)."""

    async def go():
        response = await stream
        client = FakeMqtt.instances[0]
        client.on_connect(client, None, {}, result_code)
        for payload in payloads:
            client.on_message(client, None, types.SimpleNamespace(topic="uav/caption/front", payload=payload))
        return client, await take(response, count)

    return asyncio.run(go())


def test_caption_messages_reach_the_browser_tagged_with_their_topic(mqtt):
    client, events = run_captions(
        main.captions_stream(host="10.0.0.1", topic="uav/caption/front"), 2, payloads=[b'{"text": "a car"}', b"\xff not utf-8", b"not json"]
    )
    assert events[0].startswith("event: connected") and json.loads(events[1][len("data: ") :]) == {"topic": "uav/caption/front", "payload": {"text": "a car"}}
    assert client.subscribed == ["uav/caption/front"] and client.events[-2:] == ["loop_stop", "disconnect"]


def test_several_topics_share_one_connection(mqtt):
    client, _ = run_captions(main.captions_stream_multi(host="10.0.0.1", topics="uav/caption/a,uav/caption/b"), 1)
    assert client.subscribed == ["uav/caption/a", "uav/caption/b"] and len(mqtt.instances) == 1


def test_a_refused_mqtt_connection_subscribes_to_nothing(mqtt, caplog):
    client, _ = run_captions(main.captions_stream(host="10.0.0.1", topic="uav/caption/front"), 1, result_code=5)
    assert client.subscribed == [] and "MQTT connect failed" in caplog.text


def test_an_unreachable_broker_is_a_502(mqtt, monkeypatch):
    monkeypatch.setattr(mqtt, "connect_error", OSError("no route"))
    with pytest.raises(HTTPException) as caught:
        asyncio.run(main.captions_stream(host="10.0.0.1", topic="uav/caption/front"))
    assert caught.value.status_code == 502 and "no route" in caught.value.detail


@pytest.mark.parametrize(
    "topics",
    [
        "",
        ",",
        "other/topic",
        "uav/caption/a,../x",
        "uav/caption/" + "x" * 60,
        "uav/caption/a\n",
    ],
)
def test_a_bad_topic_list_is_refused(mqtt, topics):
    with pytest.raises(HTTPException) as caught:
        asyncio.run(main.captions_stream_multi(host="10.0.0.1", topics=topics))
    assert caught.value.status_code == 400 and not mqtt.instances
