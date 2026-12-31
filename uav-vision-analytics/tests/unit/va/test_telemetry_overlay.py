# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""What the telemetry overlays read and what they draw (the gvapython script the guides tell users to edit)."""

import importlib.util
import sys
import types

import pytest

from lib import repo


class Roi:
    def __init__(self, x, y, w, h, label):
        self.x, self.y, self.w, self.h, self.label, self.confidence = x, y, w, h, label, None


class Frame:
    def __init__(self):
        self.regions = []

    def add_region(self, x, y, w, h, label):
        roi = Roi(x, y, w, h, label)
        self.regions.append(roi)
        return roi


def _load(name, filename, monkeypatch, extra_modules):
    """Import a gvapython script with stand-ins for the modules only the pipeline server has; every test gets a fresh `latest_data`."""
    for key, module in {"gstgva": types.SimpleNamespace(VideoFrame=Frame), **extra_modules}.items():
        monkeypatch.setitem(sys.modules, key, module)
    spec = importlib.util.spec_from_file_location(name, repo.VA / "gvapython" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def pymav(monkeypatch):
    mavutil = types.SimpleNamespace(mavlink_connection=lambda *_a, **_k: None)
    module = _load("overlay_pymavlink", "telemetry-overlay-pymavlink.py", monkeypatch, {"pymavlink": types.SimpleNamespace(mavutil=mavutil)})
    module.mavutil = mavutil
    return module


class FakeMqttClient:
    def __init__(self, *_a, **_k):
        self.subscribed, self.connected_to, self.disconnected = [], None, False

    def subscribe(self, topic):
        self.subscribed.append(topic)

    def connect(self, host, port, keepalive=60):
        self.connected_to = (host, port, keepalive)

    def loop_forever(self):
        pass

    def disconnect(self):
        self.disconnected = True


def _load_sdk(monkeypatch, **env):
    """The SDK overlay reads MQTT_HOST, MQTT_PORT and UAV_ID when the pipeline server imports it."""
    for key in ("MQTT_HOST", "MQTT_PORT", "UAV_ID"):
        if key in env:
            monkeypatch.setenv(key, env[key])
        else:
            monkeypatch.delenv(key, raising=False)
    client = types.SimpleNamespace(Client=FakeMqttClient)
    mqtt = types.SimpleNamespace(client=client)
    return _load(
        "overlay_uavsdk", "telemetry-overlay-uavsdk.py", monkeypatch, {"paho": types.SimpleNamespace(mqtt=mqtt), "paho.mqtt": mqtt, "paho.mqtt.client": client}
    )


@pytest.fixture
def sdk(monkeypatch):
    return _load_sdk(monkeypatch)


# fixture of the overlay script -> (its receiver thread class, its default overlay name)
OVERLAYS = {"pymav": ("MavlinkReceiver", "PyMAVLink Telemetry Overlay"), "sdk": ("MqttReceiver", "SDK Telemetry Overlay")}


# ── what is drawn ─────────────────────────────────────────────────────────────


@pytest.fixture(params=OVERLAYS)
def overlay_module(request, monkeypatch):
    """Each overlay script with its receiver thread kept from starting; the module records the threads it would start."""
    receiver, default_name = OVERLAYS[request.param]
    module = request.getfixturevalue(request.param)
    module.started, module.default_name = [], default_name
    monkeypatch.setattr(getattr(module, receiver), "start", lambda self: module.started.append(self))
    return module


def test_one_text_line_per_field_in_the_upper_left_corner(overlay_module):
    overlay_module.latest_data.update(altitude=12.34, speed=3.456, heading=89.99, latitude=47.3977419, longitude=8.5455938, satellites=11)
    frame = Frame()
    assert overlay_module.DrawDynamicText("front-camera-NPU").process_frame(frame) is True
    assert [r.label for r in frame.regions] == [
        "Name  : front-camera-NPU",
        "Frame : 1",
        "ALT   : 12.3 m",
        "SPD   : 3.5 m/s",
        "HDG   : 90.0",
        "LAT   : 47.3977419",
        "LON   : 8.5455938",
        "SATS  : 11",
    ]
    assert [(r.x, r.y) for r in frame.regions] == [(10, 20 + 22 * i) for i in range(8)]
    assert all((r.w, r.h, r.confidence) == (1, 1, 1.0) for r in frame.regions)


def test_before_any_telemetry_the_fields_show_zero(overlay_module):
    frame = Frame()
    overlay_module.DrawDynamicText("x").process_frame(frame)
    assert [r.label for r in frame.regions[2:]] == ["ALT   : 0.0 m", "SPD   : 0.0 m/s", "HDG   : 0.0", "LAT   : 0.0000000", "LON   : 0.0000000", "SATS  : 0"]


def test_the_frame_counter_counts_frames_of_its_own_stream(overlay_module):
    first, second = overlay_module.DrawDynamicText("a"), overlay_module.DrawDynamicText("b")
    labels = []
    for overlay in (first, first, second, first):
        frame = Frame()
        overlay.process_frame(frame)
        labels.append(frame.regions[1].label)
    assert labels == ["Frame : 1", "Frame : 2", "Frame : 1", "Frame : 3"]


def test_the_overlay_name_defaults_and_is_the_label_argument(overlay_module):
    assert overlay_module.DrawDynamicText().name == overlay_module.default_name
    assert overlay_module.DrawDynamicText("front-camera-NPU").name == "front-camera-NPU"


def test_the_receiver_runs_in_a_daemon_thread_so_the_pipeline_can_stop(overlay_module):
    overlay_module.DrawDynamicText()
    assert len(overlay_module.started) == 1 and overlay_module.started[0].daemon is True


# ── pymavlink mode: MAVLink messages ──────────────────────────────────────────


def _run_receiver(module, messages):
    """Feed messages through MavlinkReceiver.run() and return latest_data."""
    receiver = module.MavlinkReceiver()
    script = iter(messages)

    class Master:
        def wait_heartbeat(self):
            pass

        def recv_match(self, blocking=True, timeout=None):
            try:
                return next(script)
            except StopIteration:
                receiver.running = False
                return None

    module.mavutil.mavlink_connection = lambda *_a, **_k: Master()
    receiver.run()
    return module.latest_data


def _mav(kind, **fields):
    return types.SimpleNamespace(get_type=lambda: kind, **fields)


@pytest.mark.parametrize(
    "message,expected",
    [
        (_mav("GLOBAL_POSITION_INT", relative_alt=12500, hdg=9000), {"altitude": 12.5, "heading": 90.0}),
        (_mav("GLOBAL_POSITION_INT", relative_alt=-1500, hdg=0), {"altitude": -1.5, "heading": 0.0}),
        (_mav("VFR_HUD", groundspeed=3.5), {"speed": 3.5}),
        (
            _mav("GPS_RAW_INT", lat=473977419, lon=-85455938, alt=500000, fix_type=3, satellites_visible=10),
            {"latitude": 47.3977419, "longitude": -8.5455938, "gps_altitude": 500.0, "gps_fix": 3, "satellites": 10},
        ),
    ],
    ids=["position", "below-home", "speed", "gps"],
)
def test_mavlink_messages_set_their_fields_and_leave_the_others(pymav, message, expected):
    before = dict(pymav.latest_data)
    data = _run_receiver(pymav, [message])
    assert data == {**before, **expected}


def test_other_mavlink_messages_and_timeouts_change_nothing(pymav):
    before = dict(pymav.latest_data)
    assert _run_receiver(pymav, [None, _mav("ATTITUDE", roll=1.0), None, _mav("HEARTBEAT")]) == before


def test_the_latest_mavlink_message_wins(pymav):
    data = _run_receiver(pymav, [_mav("VFR_HUD", groundspeed=1.0), _mav("VFR_HUD", groundspeed=2.0)])
    assert data["speed"] == 2.0


def test_stop_ends_the_mavlink_receiver_loop_before_any_read(pymav):
    receiver = pymav.MavlinkReceiver()
    receiver.stop()
    pymav.mavutil.mavlink_connection = lambda *_a, **_k: types.SimpleNamespace(
        wait_heartbeat=lambda: None, recv_match=lambda **_k: pytest.fail("read after stop")
    )
    receiver.run()


def test_the_mavlink_receiver_listens_where_the_router_broadcasts(pymav):
    seen = []
    pymav.mavutil.mavlink_connection = lambda conn, **_k: (
        seen.append(conn) or types.SimpleNamespace(wait_heartbeat=lambda: None, recv_match=lambda **_k: setattr(receiver, "running", False))
    )
    receiver = pymav.MavlinkReceiver()
    receiver.run()
    assert seen == ["udp:0.0.0.0:14541"]


# ── the customization guide ───────────────────────────────────────────────────


def test_the_customization_guide_names_only_what_the_pymavlink_script_has():
    guide = (repo.VA / "docs/user-guide/uav-vision-analytics/how-to-customize/telemetry-overlay/customize-telemetry-overlay.md").read_text(encoding="utf-8")
    source = (repo.VA / "gvapython/telemetry-overlay-pymavlink.py").read_text(encoding="utf-8")
    for name in ("latest_data", "MavlinkReceiver", "DrawDynamicText", "process_frame", "add_region", "GLOBAL_POSITION_INT", "VFR_HUD", "GPS_RAW_INT"):
        assert name in guide, f"guide does not mention {name}"
        assert name in source, f"{name} is gone from the overlay script but the guide still describes it"


# ── SDK mode: MQTT messages ───────────────────────────────────────────────────


class Message:
    def __init__(self, topic, payload):
        self.topic, self.payload = topic, payload if isinstance(payload, bytes) else payload.encode()


def _on_message(sdk, kind, payload):
    receiver = sdk.MqttReceiver()
    receiver._on_message(receiver.client, None, Message(f"uav/uav-1/telemetry/{kind}", payload))
    return sdk.latest_data


@pytest.mark.parametrize(
    "kind,payload,expected",
    [
        (
            "position",
            '{"relative_altitude_m": 12.5, "latitude_deg": 47.1, "longitude_deg": 8.2, "absolute_altitude_m": 500.0}',
            {"altitude": 12.5, "latitude": 47.1, "longitude": 8.2, "gps_altitude": 500.0},
        ),
        ("attitude", '{"yaw_deg": 271.5, "roll_deg": 3}', {"heading": 271.5}),
        ("velocity", '{"north_m_s": 3, "east_m_s": 4, "down_m_s": 0}', {"speed": 5.0}),
        ("velocity", '{"north_m_s": 0, "east_m_s": 0, "down_m_s": -2}', {"speed": 2.0}),
        ("gps", '{"fix_type": 3, "num_satellites": 14}', {"gps_fix": 3, "satellites": 14}),
        ("position", "{}", {"altitude": 0.0, "latitude": 0.0, "longitude": 0.0, "gps_altitude": 0.0}),
    ],
    ids=["position", "attitude", "velocity", "velocity-climb", "gps", "missing-fields"],
)
def test_sdk_messages_set_their_fields_and_leave_the_others(sdk, kind, payload, expected):
    sdk.latest_data.update(altitude=99.0, heading=99.0, speed=99.0, satellites=99)
    before = dict(sdk.latest_data)
    assert _on_message(sdk, kind, payload) == {**before, **expected}


@pytest.mark.parametrize(
    "kind,payload",
    [
        ("position", "not json"),
        ("position", b"\xff\xfe"),
        ("position", ""),
        ("position", "null"),
        ("position", "[1, 2]"),
        ("position", "42"),
        ("battery", '{"percent": 50}'),
    ],
    ids=["not-json", "not-utf8", "empty", "json-null", "json-list", "json-number", "unknown-kind"],
)
def test_a_message_that_is_not_a_json_object_or_of_an_unknown_kind_changes_nothing(sdk, kind, payload):
    before = dict(sdk.latest_data)
    assert _on_message(sdk, kind, payload) == before


def test_a_null_field_does_not_break_the_overlay(sdk, monkeypatch):
    monkeypatch.setattr(sdk.MqttReceiver, "start", lambda self: None)
    _on_message(sdk, "position", '{"relative_altitude_m": null}')
    assert sdk.DrawDynamicText().process_frame(Frame()) is True


def test_the_receiver_subscribes_to_the_telemetry_of_its_vehicle_when_connected(monkeypatch):
    module = _load_sdk(monkeypatch, UAV_ID="uav-9")
    receiver = module.MqttReceiver()
    receiver._on_connect(receiver.client, None, {}, 0)
    assert receiver.client.subscribed == ["uav/uav-9/telemetry/#"]


def test_a_refused_connection_subscribes_to_nothing(sdk, capsys):
    receiver = sdk.MqttReceiver()
    receiver._on_connect(receiver.client, None, {}, 5)
    assert receiver.client.subscribed == [] and "return code 5" in capsys.readouterr().out


@pytest.mark.parametrize(
    "env,expected", [({}, ("host.docker.internal", 1883)), ({"MQTT_HOST": "broker", "MQTT_PORT": "1884"}, ("broker", 1884))], ids=["default", "env"]
)
def test_the_mqtt_receiver_connects_to_the_broker_from_the_environment_and_stop_disconnects(monkeypatch, env, expected):
    module = _load_sdk(monkeypatch, **env)
    receiver = module.MqttReceiver()
    receiver.run()
    assert receiver.client.connected_to == (*expected, 60)
    receiver.stop()
    assert receiver.client.disconnected
