# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The pipeline manager starts and stops the cameras of the cameras file (against a fake DLSPS)."""

import copy
import os
import queue
import signal
import subprocess
import sys
import types

import pytest
import requests
import yaml

from lib import fakes, va

m = va.manager()
cc = va.camera_config()
BUILD_PLAN = cc.build_plan

CAMERAS = """\
version: 1
cameras:
  - id: front_camera
    detection: {device: npu}
    captioning: {enabled: true, device: gpu}
  - id: back_camera
    detection: {device: cpu}
"""
ONE_CPU_CAMERA = "cameras:\n  - id: a\n    detection: {device: cpu}\n"
BAD_ID = "cameras:\n  - id: A\n"


class Dlsps(fakes.FakeServer):
    """A small stateful DL Streamer Pipeline Server: start returns an id, status follows `state_for`, delete aborts."""

    def __init__(self):
        super().__init__()
        self.reset()
        self.add("POST", r"/pipelines/user_defined_pipelines/(?P<name>[^/]+)", self._start)
        self.add("GET", r"/pipelines/status", lambda *_: (200, [{"id": i, "state": d["state"], "avg_fps": 25.0} for i, d in self.instances.items()]))
        self.add("GET", r"/pipelines/[^/]+/status", self._state)
        self.add("GET", r"/pipelines/[^/]+", self._detail)
        self.add("DELETE", r"/pipelines/[^/]+", self._delete)

    def reset(self):
        self.instances = {}
        self.start_status = {}  # pipeline name -> (http status, body) to answer the start with
        self.state_for = {}  # pipeline name -> state after start, or a list of states for the successive starts (default RUNNING)
        self.counter = 0
        self.requests = []

    def _start(self, path, _query, body):
        name = path.rsplit("/", 1)[1]
        if name in self.start_status:
            return self.start_status[name]
        state = self.state_for.get(name, "RUNNING")
        if isinstance(state, list):
            state = state.pop(0) if len(state) > 1 else state[0]
        self.counter += 1
        instance_id = f"id{self.counter}"
        self.instances[instance_id] = {"state": state, "name": name, "request": body}
        return 200, instance_id

    def _state(self, path, *_):
        instance = self.instances.get(path.split("/")[2])
        return (200, {"state": instance["state"]}) if instance else (404, {})

    def _detail(self, path, *_):
        instance = self.instances.get(path.rsplit("/", 1)[1])
        if not instance:
            return 404, {}
        return 200, {"request": {"pipeline": {"name": "user_defined_pipelines", "version": instance["name"]}, **instance["request"]}}

    def _delete(self, path, *_):
        instance = self.instances.get(path.rsplit("/", 1)[1])
        if instance:
            instance["state"] = "ABORTED"
        return 200, {}

    def run(self, plan, state="RUNNING", instance_id=None, request=None):
        """Register an instance as if an earlier manager had started `plan`."""
        self.instances[instance_id or f"id-{plan.camera_id}"] = {"state": state, "name": plan.pipeline, "request": request or plan.request}

    def posted(self):
        return [(p.rsplit("/", 1)[1], b) for method, p, _q, b in self.requests if method == "POST"]

    def deleted(self):
        return [p.rsplit("/", 1)[1] for method, p, _q, _b in self.requests if method == "DELETE"]

    def status_polls(self):
        return [p for method, p, _q, _b in self.requests if method == "GET" and p.endswith("/status") and p != "/pipelines/status"]


class Clock:
    """Stands in for the manager's `time` module: sleep() only advances the clock, so timeouts and retry delays take no real time."""

    def __init__(self):
        self.now, self.sleeps, self._interrupt = 1000.0, [], False

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds
        if self._interrupt:
            self._interrupt = False
            raise KeyboardInterrupt

    def interrupt_next_sleep(self):
        """Ctrl+C while the manager waits; the clean-up sleeps after it are not interrupted."""
        self._interrupt = True


@pytest.fixture(scope="module")
def dlsps():
    server = Dlsps().start()
    yield server
    server.stop()


@pytest.fixture
def server(dlsps):
    dlsps.reset()
    return dlsps


def refuse(*_a, **_k):
    raise requests.ConnectionError("refused")


def refuse_counted(calls):
    """A requests function that records each call in `calls` and cannot connect."""
    return lambda *a, **k: calls.append(1) or refuse()


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(m, "time", fake)
    return fake


@pytest.fixture(autouse=True)
def manager_on_fake_server(monkeypatch, tmp_path, server, clock, build_plan_overrides, standalone_pipelines):
    """Point the manager at the fake server and at a private lock file, fake its clock, and skip the file checks (the files live in the container)."""
    base = server.url
    monkeypatch.setattr(m, "PIPELINE_SERVER_URL", base)
    monkeypatch.setattr(m, "PIPELINE_BASE_URL", f"{base}/pipelines/user_defined_pipelines")
    monkeypatch.setattr(m, "PIPELINE_DELETE_URL", f"{base}/pipelines/{{instance_id}}")
    monkeypatch.setattr(m, "PIPELINE_STATUS_URL", f"{base}/pipelines/{{instance_id}}/status")
    monkeypatch.setattr(m, "PIPELINE_INFO_URL", f"{base}/pipelines/{{instance_id}}")
    monkeypatch.setattr(m, "ALL_STATUS_URL", f"{base}/pipelines/status")
    monkeypatch.setattr(m, "LOCK_FILE", str(tmp_path / "manager.lock"))
    # few status polls per wait: every poll is a real HTTP round trip to the fake server
    for name, value in dict(START_READY_TIMEOUT=3, STOP_WAIT_TIMEOUT=3, START_ATTEMPTS=3, RTSP_PROBE_RETRIES=1).items():
        monkeypatch.setattr(m, name, value)
    build_plan_overrides(check_files=False)
    monkeypatch.setenv("NPU_DEVICE", "/dev/accel/accel0")
    handlers = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    m.running_instances.clear()
    yield
    m.running_instances.clear()
    leaked = [s for s, handler in handlers.items() if signal.getsignal(s) != handler]
    for number, handler in handlers.items():
        signal.signal(number, handler)
    assert not leaked, f"the test left the manager's handler installed for {leaked}"


@pytest.fixture
def cameras_file(tmp_path):
    f = tmp_path / "cameras.yaml"
    f.write_text(CAMERAS)
    return f


def plans(text=CAMERAS):
    return BUILD_PLAN(cc.parse_config(yaml.safe_load(text)), check_files=False)


def touch_later(path):
    """Give the file a newer modification time (a rewrite within one clock tick keeps the old one on some file systems)."""
    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 10**9))


# ── configuration reload ──────────────────────────────────────────────────────


def test_a_forced_refresh_loads_the_file_and_reports_the_enabled_cameras(cameras_file, capsys):
    active = m.ActiveConfig(str(cameras_file))
    assert active.refresh(force=True) is True
    assert [p.camera_id for p in active.plans] == ["front_camera", "back_camera"]
    assert "2 camera(s) enabled" in capsys.readouterr().out


def test_an_unchanged_file_is_not_reloaded_and_a_quiet_reload_prints_nothing(cameras_file, capsys):
    active = m.ActiveConfig(str(cameras_file))
    active.refresh(force=True)
    capsys.readouterr()
    assert active.refresh() is False
    assert active.refresh(force=True, quiet=True) is False, "same plan again: nothing changed"
    assert capsys.readouterr().out == ""


def test_an_edited_file_is_picked_up_by_the_next_refresh(cameras_file):
    active = m.ActiveConfig(str(cameras_file))
    active.refresh(force=True)
    cameras_file.write_text(CAMERAS + "  - id: bottom_camera\n")
    touch_later(cameras_file)
    assert active.refresh() is True
    assert len(active.plans) == 3


@pytest.mark.parametrize(
    "broken",
    [
        "cameras: [",
        BAD_ID,
        "cameras:\n  - id: a\n    device: /dev/video0\n    detection: {device: cpu}\n",
        None,
        b"cameras:\n  - id: a\n    captioning: {prompt: caf\xe9}\n",
    ],
    ids=["yaml", "rule", "pipeline-the-server-lacks", "deleted", "not-utf8"],
)
def test_a_broken_edit_never_replaces_a_working_configuration(cameras_file, capsys, broken):
    active = m.ActiveConfig(str(cameras_file))
    active.refresh(force=True)
    good = list(active.plans)
    if broken is None:
        cameras_file.unlink()
    elif isinstance(broken, bytes):
        cameras_file.write_bytes(broken)
    else:
        cameras_file.write_text(broken)
    assert active.refresh(force=True) is False
    assert active.plans == good
    assert "keeping the previous configuration" in capsys.readouterr().out


def test_a_broken_file_at_the_start_leaves_nothing_to_start(cameras_file, capsys):
    cameras_file.write_text(BAD_ID)
    active = m.ActiveConfig(str(cameras_file))
    assert active.refresh(force=True) is False and active.plans == []
    assert "nothing to start" in capsys.readouterr().out


def test_a_missing_file_has_no_modification_time(tmp_path):
    assert m.ActiveConfig(str(tmp_path / "missing.yaml"))._stamp() is None


def test_a_missing_live_camera_is_left_out_with_a_warning(cameras_file, monkeypatch, capsys, resources, build_plan_overrides):
    cameras_file.write_text("cameras:\n  - id: a\n  - id: cam\n    device: /dev/video9\n")
    monkeypatch.setattr(cc, "_device_problem", lambda d: f"camera device {d} not found")
    build_plan_overrides(resources_dir=str(resources))
    active = m.ActiveConfig(str(cameras_file))
    active.refresh(force=True)
    assert [p.camera_id for p in active.plans] == ["a"]
    assert "WARNING cameras[cam]: camera device /dev/video9 not found; left out until the next arming" in capsys.readouterr().out


# ── start ─────────────────────────────────────────────────────────────────────


def test_cameras_start_one_after_the_other_in_file_order(server):
    m.start_cameras(plans())
    assert [name for name, _ in server.posted()] == ["uav_object_detection_npu_gpu", "uav_object_detection_cpu"]
    assert m.running_instances == {"front_camera": "id1", "back_camera": "id2"}


def test_the_second_camera_is_not_started_before_the_first_is_running(server):
    """Starting several VLM pipelines at once made their GPU loads collide and crashed the pipeline server."""
    m.start_cameras(plans())
    order = [method for method, path, _q, _b in server.requests if method == "POST" or path.endswith("/status")]
    assert order == ["POST", "GET", "POST", "GET"], order


def test_the_request_sent_is_the_one_the_parser_built(server):
    expected = plans()
    m.start_cameras(expected)
    assert [body for _, body in server.posted()] == [p.request for p in expected]


def test_a_rejected_request_is_not_retried_and_the_next_camera_still_starts(server, capsys):
    server.start_status["uav_object_detection_npu_gpu"] = (400, "invalid parameter")
    m.start_cameras(plans())
    names = [n for n, _ in server.posted()]
    assert names == ["uav_object_detection_npu_gpu", "uav_object_detection_cpu"], "a bad request must not be retried"
    assert set(m.running_instances) == {"back_camera"}
    assert "not retried" in capsys.readouterr().out


@pytest.mark.parametrize("state", ["ERROR", "ABORTED", "QUEUED"], ids=["error", "aborted", "never-running"])
def test_a_pipeline_that_does_not_run_is_deleted_and_retried_with_growing_delays_then_given_up(server, clock, capsys, state):
    server.state_for["uav_object_detection_cpu"] = state
    m.start_cameras(plans(ONE_CPU_CAMERA))
    assert [n for n, _ in server.posted()] == ["uav_object_detection_cpu"] * m.START_ATTEMPTS
    assert server.deleted() == ["id1", "id2", "id3"], "a failed instance must be removed before the retry"
    assert [s for s in clock.sleeps if s != 1] == [m.START_RETRY_DELAY * a for a in range(1, m.START_ATTEMPTS)]
    assert m.running_instances == {}
    assert "Giving up on camera 'a' after 3 attempts" in capsys.readouterr().out


def test_a_pipeline_that_runs_at_a_later_attempt_is_kept(server, capsys):
    server.state_for["uav_object_detection_cpu"] = ["ERROR", "RUNNING"]
    m.start_cameras(plans(ONE_CPU_CAMERA))
    assert len(server.posted()) == 2 and server.deleted() == ["id1"]
    assert m.running_instances == {"a": "id2"}
    assert "Retrying camera 'a' in" in capsys.readouterr().out


def test_a_failed_instance_has_stopped_before_the_retry_reuses_its_stream_path(server):
    """The stream path stays registered until the deleted instance has stopped; a retry before that fails at once."""
    server.state_for["uav_object_detection_cpu"] = ["ERROR", "RUNNING"]
    m.start_cameras(plans(ONE_CPU_CAMERA))
    calls = [(method, path) for method, path, _q, _b in server.requests]
    deleted = calls.index(("DELETE", "/pipelines/id1"))
    assert calls[deleted + 1] == ("GET", "/pipelines/id1/status"), calls
    assert calls.index(("POST", "/pipelines/user_defined_pipelines/uav_object_detection_cpu"), deleted) > deleted + 1


def test_a_pipeline_that_is_queued_first_is_waited_for(server, clock):
    server.state_for["uav_object_detection_cpu"] = "QUEUED"
    plan = plans(ONE_CPU_CAMERA)[0]

    def run_soon(seconds):
        clock.now += seconds
        server.instances["id1"]["state"] = "RUNNING"

    clock.sleep = run_soon
    assert m._start_one(plan) is True and m.running_instances == {"a": "id1"} and server.deleted() == []


def test_a_server_that_is_not_reachable_does_not_crash_the_manager(monkeypatch, capsys):
    monkeypatch.setattr(m.requests, "post", refuse)
    m.start_cameras(plans())
    assert m.running_instances == {}
    out = capsys.readouterr().out
    assert "Failed to start camera 'front_camera'" in out and "Failed to start camera 'back_camera'" in out


MIXED = """\
cameras:
  - {id: video_npu, detection: {device: npu}}
  - {id: live_npu, device: /dev/video0, detection: {device: npu}, captioning: {enabled: true, device: gpu}}
  - {id: video_gpu, detection: {device: gpu}, captioning: {enabled: true, device: cpu}}
"""


@pytest.mark.parametrize(
    "npu_device,started",
    [(None, ["video_gpu"]), ("/dev/null", ["video_gpu"]), ("/dev/accel/accel0", ["video_npu", "live_npu", "video_gpu"])],
    ids=["unset", "null-device", "npu"],
)
def test_npu_cameras_are_skipped_on_a_machine_without_an_npu(server, monkeypatch, capsys, npu_device, started):
    if npu_device is None:
        monkeypatch.delenv("NPU_DEVICE")
    else:
        monkeypatch.setenv("NPU_DEVICE", npu_device)
    m.start_cameras(plans(MIXED))
    assert list(m.running_instances) == started
    assert ("NPU_DEVICE not available" in capsys.readouterr().out) is (len(started) == 1)


def test_an_rtsp_camera_starts_only_when_its_source_can_be_read(server, monkeypatch, capsys):
    text = "cameras:\n  - {id: up, rtsp: 'rtsp://h/up', detection: {device: cpu}}\n  - {id: down, rtsp: 'rtsp://h/down', detection: {device: cpu}}\n"
    probed = []
    monkeypatch.setattr(m, "rtsp_available", lambda url: probed.append(url) or url.endswith("/up"))
    m.start_cameras(plans(text))
    assert probed == ["rtsp://h/up", "rtsp://h/down"] and list(m.running_instances) == ["up"]
    assert "its RTSP source rtsp://h/down is not available" in capsys.readouterr().out


def test_a_file_or_live_camera_is_never_probed(server, monkeypatch):
    monkeypatch.setattr(m, "rtsp_available", lambda url: pytest.fail(f"probed {url}"))
    m.start_cameras(plans(MIXED))
    assert len(m.running_instances) == 3


# ── stop ──────────────────────────────────────────────────────────────────────


def test_stop_deletes_every_started_pipeline_waits_for_it_and_forgets_them(server, clock):
    m.start_cameras(plans())
    started = set(m.running_instances.values())
    clock.sleeps.clear()
    m.stop_cameras()
    assert set(server.deleted()) == started and m.running_instances == {}
    assert all(i["state"] == "ABORTED" for i in server.instances.values())
    assert clock.sleeps == [m.STREAM_RELEASE_DELAY], "the stream paths are released some seconds after the stop"


def test_stop_without_running_cameras_deletes_nothing_and_does_not_wait(server, clock, capsys):
    m.stop_cameras()
    assert server.deleted() == [] and clock.sleeps == [] and "nothing to stop" in capsys.readouterr().out


def test_start_after_stop_starts_fresh_instances(server):
    m.start_cameras(plans())
    m.stop_cameras()
    m.start_cameras(plans())
    assert len(server.instances) == 4 and m.running_instances == {"front_camera": "id3", "back_camera": "id4"}


def test_a_stop_that_cannot_reach_the_server_is_reported_and_the_rest_still_stopped(monkeypatch, capsys):
    m.running_instances.update({"a": "id1", "b": "id2"})
    calls = []

    def delete(url, timeout):
        calls.append(url)
        if url.endswith("id1"):
            refuse()
        return types.SimpleNamespace(status_code=200)

    monkeypatch.setattr(m.requests, "delete", delete)
    monkeypatch.setattr(m, "_wait_until_stopped", lambda _i: False)
    m.stop_cameras()
    out = capsys.readouterr().out
    assert [c.rsplit("/", 1)[1] for c in calls] == ["id1", "id2"]
    assert "Failed to stop camera 'a'" in out and "Camera 'b' did not report stopped" in out
    assert m.running_instances == {"a": "id1"}, "a pipeline that could not be stopped stays tracked for the next stop"


def test_arming_first_stops_a_pipeline_an_earlier_stop_could_not_reach(server, clock):
    """It still holds its stream path: the new instance on that path would otherwise fail."""
    server.instances["left"] = {"state": "RUNNING"}
    m.running_instances.update({"front_camera": "left"})
    m.start_cameras(plans())
    assert server.deleted()[0] == "left"
    assert "left" not in m.running_instances.values() and set(m.running_instances) == {"front_camera", "back_camera"}


# ── arm trigger: MAVLink ──────────────────────────────────────────────────────


def heartbeat(type_, autopilot, base_mode=0, sysid=1):
    return types.SimpleNamespace(type=type_, autopilot=autopilot, base_mode=base_mode, get_srcSystem=lambda: sysid, get_srcComponent=lambda: 1)


MAVUTIL = types.SimpleNamespace(mavlink=types.SimpleNamespace(MAV_TYPE_GCS=6, MAV_AUTOPILOT_INVALID=8, MAV_MODE_FLAG_SAFETY_ARMED=128))
VEHICLE_DISARMED, VEHICLE_ARMED = heartbeat(2, 12, 0), heartbeat(2, 12, 128)
GCS_ARMED_BIT = heartbeat(6, 8, 128, sysid=255)
GIMBAL = heartbeat(26, 8, 128)


@pytest.mark.parametrize(
    "msg,expected",
    [(VEHICLE_ARMED, True), (VEHICLE_DISARMED, True), (GCS_ARMED_BIT, False), (GIMBAL, False), (heartbeat(6, 12), False)],
    ids=["vehicle-armed", "vehicle-disarmed", "gcs", "gimbal", "gcs-type-with-autopilot"],
)
def test_only_the_vehicles_autopilot_counts_as_a_heartbeat(msg, expected):
    """QGroundControl sends heartbeats with the armed bit; reacting to them restarts the pipelines in a loop."""
    assert m._is_vehicle_heartbeat(msg, MAVUTIL) is expected


class Active:
    """Stands in for ActiveConfig: records the refreshes; a refresh that is not forced reports a change when `changed`."""

    def __init__(self, plans_, changed=False):
        self.plans, self.changed, self.forced, self.polled = plans_, changed, 0, 0

    def refresh(self, force=False, quiet=False):
        if force:
            self.forced += 1
            return False
        self.polled += 1
        return self.changed


@pytest.fixture
def recorded(monkeypatch):
    calls = []
    monkeypatch.setattr(m, "start_cameras", lambda p: calls.append(("start", len(p))))
    monkeypatch.setattr(m, "stop_cameras", lambda: calls.append(("stop",)))
    monkeypatch.setattr(m, "print_stream_urls", lambda p: None)
    monkeypatch.setattr(m.signal, "signal", lambda *a: None)
    return calls


def _vehicle(monkeypatch, *script):
    """Install a pymavlink whose connection hands out `script`, then behaves like Ctrl+C."""
    iterator = iter(script)

    class Master:
        def recv_match(self, **_kw):
            try:
                return next(iterator)
            except StopIteration:
                raise KeyboardInterrupt from None

    module = types.ModuleType("pymavlink")
    module.mavutil = types.SimpleNamespace(mavlink=MAVUTIL.mavlink, mavlink_connection=lambda s: Master())
    monkeypatch.setitem(sys.modules, "pymavlink", module)
    monkeypatch.setitem(sys.modules, "pymavlink.mavutil", module.mavutil)


START, STOP = ("start", 1), ("stop",)


@pytest.mark.parametrize(
    "script,expected",
    [
        ([VEHICLE_DISARMED, VEHICLE_DISARMED, VEHICLE_ARMED, VEHICLE_ARMED, VEHICLE_DISARMED], [STOP, START, STOP]),
        ([VEHICLE_ARMED, VEHICLE_ARMED, VEHICLE_ARMED], [START]),
        ([VEHICLE_DISARMED, GCS_ARMED_BIT, GCS_ARMED_BIT, VEHICLE_DISARMED], [STOP]),
        ([GCS_ARMED_BIT, VEHICLE_DISARMED, VEHICLE_ARMED], [START]),
        ([VEHICLE_DISARMED, heartbeat(2, 12, 128, sysid=2), heartbeat(2, 12, 128, sysid=2)], []),
        ([VEHICLE_DISARMED, None, VEHICLE_ARMED, None, VEHICLE_DISARMED], [START, STOP]),
    ],
    ids=["arm-disarm", "already-armed", "gcs-armed-bit", "gcs-before-vehicle", "other-system", "timeouts"],
)
def test_vehicle_heartbeats_start_and_stop_the_cameras_and_exit_stops_them(monkeypatch, recorded, script, expected):
    """The first vehicle heartbeat only identifies the vehicle; every change of its armed bit after that acts once; Ctrl+C stops the cameras."""
    _vehicle(monkeypatch, *script)
    m.monitor_vehicle(Active(["p"]))
    assert recorded == expected + [STOP]


def test_the_file_is_read_again_at_every_mavlink_arming(monkeypatch, recorded):
    _vehicle(monkeypatch, VEHICLE_DISARMED, VEHICLE_ARMED, VEHICLE_DISARMED, VEHICLE_ARMED)
    active = Active(["p"])
    m.monitor_vehicle(active)
    assert active.forced == 2


@pytest.mark.parametrize("armed,reported", [(True, True), (False, False)], ids=["armed", "disarmed"])
def test_a_config_change_over_mavlink_is_reported_only_while_armed(monkeypatch, recorded, capsys, armed, reported):
    beat = VEHICLE_ARMED if armed else VEHICLE_DISARMED
    _vehicle(monkeypatch, VEHICLE_DISARMED, beat, beat)
    active = Active(["p"], changed=True)
    m.monitor_vehicle(active)
    assert active.polled == 1
    assert ("applies the next time the vehicle is armed" in capsys.readouterr().out) is reported


# ── arm trigger: the SDK's MQTT status topic ──────────────────────────────────


class FakeMqtt:
    def __init__(self, registry):
        registry.append(self)
        self.subscribed, self.started, self.stopped, self.connected = [], False, False, None

    def connect(self, host, port, keepalive):
        self.connected = (host, port, keepalive)

    def loop_start(self):
        self.started = True

    def loop_stop(self):
        self.stopped = True

    def subscribe(self, topic):
        self.subscribed.append(topic)


class ScriptedQueue:
    """Stands in for queue.Queue: get() plays the script (queue.Empty = a 1 s timeout), then ends the loop like Ctrl+C; put() is recorded."""

    def __init__(self, script, put):
        self.items, self.put = list(script), put.append

    def get(self, timeout=None):
        if not self.items:
            raise KeyboardInterrupt
        item = self.items.pop(0)
        if item is queue.Empty:
            raise queue.Empty
        return item


@pytest.fixture
def sdk(monkeypatch, recorded):
    """Runs monitor_mqtt() against a fake paho client: sdk.run(script) returns the client."""
    state = types.SimpleNamespace(clients=[], put=[], calls=recorded)
    client_module = types.ModuleType("paho.mqtt.client")
    client_module.Client = lambda: FakeMqtt(state.clients)
    monkeypatch.setitem(sys.modules, "paho", types.ModuleType("paho"))
    monkeypatch.setitem(sys.modules, "paho.mqtt", types.SimpleNamespace(client=client_module))
    monkeypatch.setitem(sys.modules, "paho.mqtt.client", client_module)
    monkeypatch.setenv("UAV_ID", "uav-7")
    monkeypatch.delenv("MQTT_ARM_TOPIC", raising=False)

    def run(script=(), active=None):
        monkeypatch.setattr(m, "queue", types.SimpleNamespace(Queue=lambda: ScriptedQueue(script, state.put), Empty=queue.Empty))
        m.monitor_mqtt(active or Active(["p"]))
        return state.clients[-1]

    state.run = run
    return state


def test_the_sdk_status_topic_arms_and_disarms_the_cameras(sdk):
    client = sdk.run([False, True, True, False])
    assert sdk.calls == [STOP, START, STOP, STOP], "a repeated armed message must not start the cameras twice; Ctrl+C stops them"
    assert client.started and client.stopped and client.connected == (m.MQTT_BROKER, m.MQTT_PORT, 60)


@pytest.mark.parametrize("override,topic", [(None, "uav/uav-7/telemetry/status"), ("custom/arm", "custom/arm")], ids=["default", "MQTT_ARM_TOPIC"])
def test_the_arm_topic_defaults_to_the_status_of_this_uav_and_can_be_overridden(sdk, monkeypatch, override, topic):
    if override:
        monkeypatch.setenv("MQTT_ARM_TOPIC", override)
    client = sdk.run()
    client.on_connect(client, None, {}, 0)
    assert client.subscribed == [topic]


@pytest.mark.parametrize(
    "payload,queued",
    [(b'{"armed": true}', [True]), (b'{"armed": false}', [False]), (b"nonsense", []), (b'{"other": 1}', [])],
    ids=["armed", "disarmed", "not-json", "no-armed-field"],
)
def test_only_a_usable_status_message_reaches_the_arm_queue(sdk, payload, queued):
    client = sdk.run()
    client.on_message(client, None, types.SimpleNamespace(payload=payload))
    assert sdk.put == queued


@pytest.mark.parametrize("first,reported", [(True, True), (False, False)], ids=["armed", "disarmed"])
def test_a_config_change_over_mqtt_is_reported_only_while_armed(sdk, capsys, first, reported):
    sdk.run([first, queue.Empty], Active(["p"], changed=True))
    assert ("applies the next time the vehicle is armed" in capsys.readouterr().out) is reported


@pytest.mark.parametrize(
    "payload,expected",
    [
        (b'{"armed": true}', True),
        (b'{"armed": false}', False),
        (b'{"armed": 0}', False),
        ('{"armed": true}', True),
        (b'{"other": 1}', None),
        (b"[1]", None),
        (b"nope", None),
        (b"\xff", None),
        (None, None),
        (b'{"armed": "false"}', None),
        (b'{"armed": null}', None),
        (b'{"armed": 2}', None),
    ],
)
def test_an_arm_payload_gives_the_armed_state_or_none_when_unusable(payload, expected):
    assert m.armed_from_payload(payload) is expected


# ── signals and the command line ──────────────────────────────────────────────


def test_signal_handlers_turn_sigterm_and_sigint_into_one_clean_shutdown(monkeypatch):
    registered = {}
    monkeypatch.setattr(m.signal, "signal", lambda number, handler: registered.__setitem__(number, handler))
    m._install_signal_handlers()
    assert set(registered) == {signal.SIGTERM, signal.SIGINT}
    for number, handler in registered.items():
        with pytest.raises(KeyboardInterrupt):
            handler(number, None)


def test_the_shutdown_ignores_further_signals_and_stops_the_cameras(monkeypatch, recorded):
    ignored = {}
    monkeypatch.setattr(m.signal, "signal", lambda number, handler: ignored.__setitem__(number, handler))
    m._shutdown()
    assert recorded == [STOP]
    assert ignored == {signal.SIGINT: signal.SIG_IGN, signal.SIGTERM: signal.SIG_IGN}


def run_main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["pipeline_manager.py", *args])
    monkeypatch.setattr(m, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(m.signal, "signal", lambda *a: None)
    return m.main()


@pytest.fixture
def running_manager():
    """The single-instance lock held as by a manager that is already running."""
    lock = m._single_instance_lock()
    assert lock is not None
    yield lock
    lock.close()


def test_start_now_starts_without_a_vehicle_stops_on_ctrl_c_and_frees_the_lock(monkeypatch, server, clock, cameras_file):
    clock.interrupt_next_sleep()
    assert run_main(monkeypatch, "--start-now", "--config", str(cameras_file)) == 0
    assert len(server.posted()) == 2
    assert sorted(server.deleted()) == ["id1", "id2"], "Ctrl+C must stop the cameras it started"
    again = m._single_instance_lock()
    assert again is not None, "a finished or crashed manager must not block the next one"
    again.close()


def test_ctrl_c_while_the_cameras_start_stops_every_camera_already_started(monkeypatch, server, clock, cameras_file):
    """SIGTERM can arrive before the last camera reports RUNNING; the cameras posted so far must not be left streaming."""
    real, waited = m._wait_until_running, []

    def interrupted_at_the_second_camera(name, instance_id):
        waited.append(name)
        if len(waited) == 2:
            raise KeyboardInterrupt
        return real(name, instance_id)

    monkeypatch.setattr(m, "_wait_until_running", interrupted_at_the_second_camera)
    assert run_main(monkeypatch, "--start-now", "--config", str(cameras_file)) == 0
    assert sorted(server.deleted()) == ["id1", "id2"]


def test_a_second_manager_refuses_to_start_and_leaves_the_running_cameras_alone(monkeypatch, server, cameras_file, capsys, running_manager):
    """A second manager POSTs the same stream paths and the pipeline server aborts the running pipelines."""
    assert run_main(monkeypatch, "--start-now", "--config", str(cameras_file)) == 3
    assert server.requests == []
    assert "Another pipeline manager" in capsys.readouterr().out


def test_status_works_while_a_manager_runs(monkeypatch, cameras_file, running_manager):
    assert run_main(monkeypatch, "--status", "--config", str(cameras_file)) == 0


@pytest.mark.skipif(os.geteuid() == 0, reason="root can open a read-only file")
def test_a_lock_file_that_cannot_be_opened_is_reported_not_a_traceback(monkeypatch, server, cameras_file, tmp_path):
    """A lock file left by another user (e.g. root or the container user in a shared /tmp) must give a message and an exit code."""
    lock = tmp_path / "manager.lock"
    lock.write_text("")
    lock.chmod(0o444)
    assert run_main(monkeypatch, "--start-now", "--config", str(cameras_file)) != 0
    assert server.requests == []


def test_an_unusable_file_ends_with_exit_2_and_starts_nothing(monkeypatch, server, cameras_file, capsys):
    cameras_file.write_text("cameras: []\n")
    assert run_main(monkeypatch, "--start-now", "--config", str(cameras_file)) == 2
    assert server.posted() == [] and "No usable camera configuration" in capsys.readouterr().out


@pytest.mark.parametrize("source", ["mavlink", "mqtt"])
def test_main_waits_for_the_vehicle_over_mavlink_or_mqtt_as_configured(monkeypatch, cameras_file, recorded, source):
    started = []
    monkeypatch.setattr(m, "monitor_vehicle", lambda active: started.append(("mavlink", len(active.plans))))
    monkeypatch.setattr(m, "monitor_mqtt", lambda active: started.append(("mqtt", len(active.plans))))
    monkeypatch.setattr(m, "ARM_SOURCE", source)
    assert run_main(monkeypatch, "--config", str(cameras_file)) == 0
    assert started == [(source, 2)] and recorded == [], "nothing starts before the vehicle is armed"


# ── --status ──────────────────────────────────────────────────────────────────


def _status(monkeypatch, capsys, cameras_file):
    """Run --status; return the exit code and the table as {camera: row cells}."""
    code = run_main(monkeypatch, "--status", "--config", str(cameras_file))
    lines = capsys.readouterr().out.splitlines()
    rows = {}
    for line in lines[1:]:
        cells = [c for c in line.split("  ") if c.strip()]
        if not line.startswith("WARNING"):
            rows[cells[0].strip()] = [c.strip() for c in cells[1:]]
    return code, rows, lines


def test_status_compares_the_file_with_what_runs(monkeypatch, server, cameras_file, capsys):
    for p in plans():
        server.run(p)
    code, rows, _ = _status(monkeypatch, capsys, cameras_file)
    assert code == 0
    assert rows == {
        "front_camera": ["uav_object_detection_npu_gpu", "uav_object_detection_npu_gpu", "RUNNING", "25.0", "yes"],
        "back_camera": ["uav_object_detection_cpu", "uav_object_detection_cpu", "RUNNING", "25.0", "yes"],
    }


def _with_tokens(request):
    request["parameters"]["captioner_max_new_tokens"] = 999


def _with_overlay_off(request):
    request["destination"]["frame"]["overlay"] = False


@pytest.mark.parametrize(
    "edit_request,pipeline",
    [(_with_tokens, None), (_with_overlay_off, None), (None, "uav_object_detection_cpu_gpu")],
    ids=["parameter", "overlay", "pipeline"],
)
def test_status_says_when_a_running_pipeline_differs_from_the_file(monkeypatch, server, cameras_file, capsys, edit_request, pipeline):
    front, _back = plans()
    request = copy.deepcopy(front.request)
    if edit_request:
        edit_request(request)
    server.run(types.SimpleNamespace(camera_id=front.camera_id, pipeline=pipeline or front.pipeline, request=request))
    _code, rows, _ = _status(monkeypatch, capsys, cameras_file)
    assert rows["front_camera"][-1] == "NO: restart to apply the file"
    assert rows["back_camera"][1:] == ["-", "not running", "-", "-"]


@pytest.mark.parametrize("state,running", [("RUNNING", True), ("QUEUED", True), ("ERROR", False), ("ABORTED", False), ("COMPLETED", False)])
def test_status_counts_running_and_queued_pipelines_only(monkeypatch, server, cameras_file, capsys, state, running):
    server.run(plans()[1], state=state)
    _code, rows, _ = _status(monkeypatch, capsys, cameras_file)
    assert rows["back_camera"][2] == (state if running else "not running")


def test_status_uses_the_pipeline_version_not_the_group_name(monkeypatch, server, cameras_file, capsys):
    """DLSPS reports request.pipeline.name = 'user_defined_pipelines' for every pipeline; the version is the real name."""
    server.run(plans()[1])
    _code, rows, lines = _status(monkeypatch, capsys, cameras_file)
    assert rows["back_camera"][1] == "uav_object_detection_cpu"
    assert "user_defined_pipelines" not in "\n".join(lines)


@pytest.mark.parametrize(
    "text,message",
    [(CAMERAS, "cannot reach the pipeline server"), (BAD_ID, "has errors")],
    ids=["server-down", "bad-file"],
)
def test_status_fails_without_a_server_or_with_a_bad_file(monkeypatch, cameras_file, capsys, text, message):
    monkeypatch.setattr(m.requests, "get", refuse)
    cameras_file.write_text(text)
    assert run_main(monkeypatch, "--status", "--config", str(cameras_file)) == 1
    assert message in capsys.readouterr().out


def test_status_skips_a_pipeline_whose_details_cannot_be_read(monkeypatch, cameras_file, capsys):
    def get(url, timeout):
        if url.endswith("/pipelines/status"):
            return types.SimpleNamespace(json=lambda: [{"id": "x", "state": "RUNNING"}])
        refuse()

    monkeypatch.setattr(m.requests, "get", get)
    code, rows, _ = _status(monkeypatch, capsys, cameras_file)
    assert code == 0 and {r[2] for r in rows.values()} == {"not running"}


def test_status_prints_the_cameras_that_could_not_be_planned_as_warnings(monkeypatch, server, cameras_file, capsys):
    def with_warning(config, **kw):
        kw["unavailable"].append("cameras[live]: camera device /dev/video9 not found")
        return BUILD_PLAN(config, **{**kw, "check_files": False})

    monkeypatch.setattr(cc, "build_plan", with_warning)
    code, _rows, lines = _status(monkeypatch, capsys, cameras_file)
    assert code == 0 and lines[-1] == "WARNING cameras[live]: camera device /dev/video9 not found"


def test_stream_urls_are_printed_for_started_cameras_only(monkeypatch, capsys):
    monkeypatch.setattr(m, "HOST_IP", "10.1.2.3")
    monkeypatch.setattr(m, "RTSP_PORT", "8555")
    m.running_instances["front_camera"] = "id1"
    m.print_stream_urls(plans())
    out = capsys.readouterr().out
    assert "rtsp://10.1.2.3:8555/uav-front-camera" in out and "MQTT captions: uav/caption/front_camera" in out
    assert "back-camera" not in out


# ── waiting for DLSPS ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("state", ["ERROR", "ABORTED"])
def test_a_pipeline_that_fails_while_starting_is_reported(server, capsys, state):
    server.instances["bad"] = {"state": state, "name": "x", "request": {}}
    assert m._wait_until_running("front", "bad") is False
    assert f"failed to start (state {state})" in capsys.readouterr().out


def test_a_pipeline_whose_status_cannot_be_read_never_reaches_running(monkeypatch, clock, capsys):
    calls = []
    monkeypatch.setattr(m.requests, "get", refuse_counted(calls))
    assert m._wait_until_running("front", "id1") is False
    assert len(calls) == m.START_READY_TIMEOUT and clock.sleeps == [1] * m.START_READY_TIMEOUT
    assert "not RUNNING after 3s (last state None)" in capsys.readouterr().out


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.mark.parametrize(
    "reply",
    [
        Reply(200, {"state": "ABORTED"}),
        Reply(200, {"state": "COMPLETED"}),
        Reply(200, {"state": "ERROR"}),
        Reply(404),
    ],
    ids=["aborted", "completed", "error", "gone"],
)
def test_a_stopped_instance_is_reported_stopped_at_once(monkeypatch, clock, reply):
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: reply)
    assert m._wait_until_stopped("i") is True
    assert clock.sleeps == []


@pytest.mark.parametrize(
    "get",
    [lambda: Reply(200, {"state": "RUNNING"}), lambda: Reply(200, ValueError("not json")), lambda: Reply(503), refuse],
    ids=["still-running", "unreadable", "server-busy", "unreachable"],
)
def test_an_instance_that_does_not_stop_is_polled_until_the_deadline(monkeypatch, clock, get):
    calls = []
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: calls.append(1) or get())
    assert m._wait_until_stopped("i") is False
    assert len(calls) == m.STOP_WAIT_TIMEOUT and clock.now == 1000 + m.STOP_WAIT_TIMEOUT


def test_a_delete_that_cannot_reach_the_server_does_not_raise(monkeypatch):
    monkeypatch.setattr(m.requests, "delete", refuse)
    assert m._delete("i") is None


# ── RTSP source probe ─────────────────────────────────────────────────────────


def probe_result(code, out=b""):
    return subprocess.CompletedProcess([], code, stdout=out, stderr=b"")


def test_a_stream_with_a_video_track_is_available(monkeypatch):
    commands = []
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, **k: commands.append((cmd, k["timeout"])) or probe_result(0, b"codec_type=video\n"))
    assert m.rtsp_available("rtsp://h/x") is True
    (cmd, timeout), *_ = commands
    assert len(commands) == 1 and cmd[0] == "ffprobe" and cmd[-1] == "rtsp://h/x"
    assert cmd[cmd.index("-rtsp_transport") + 1] == "tcp" and cmd[cmd.index("-timeout") + 1] == str(m.RTSP_PROBE_TIMEOUT * 1_000_000)
    assert timeout > m.RTSP_PROBE_TIMEOUT, "the process timeout must leave ffprobe time to give up by itself"


def test_an_unreadable_stream_is_probed_again_and_then_reported_missing(monkeypatch, clock):
    monkeypatch.setattr(m, "RTSP_PROBE_RETRIES", 3)
    calls = []
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: calls.append(1) or probe_result(1))
    assert m.rtsp_available("rtsp://h/x") is False and len(calls) == 3
    assert clock.sleeps == [2, 2]


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("ffprobe", 1), FileNotFoundError("ffprobe")], ids=["timeout", "no-ffprobe"])
def test_a_probe_that_cannot_run_counts_as_unavailable(monkeypatch, capsys, error):
    def fail(*_a, **_k):
        raise error

    monkeypatch.setattr(m.subprocess, "run", fail)
    assert m.rtsp_available("rtsp://h/x") is False
    assert "Error probing rtsp://h/x" in capsys.readouterr().out


def test_a_probe_that_succeeds_without_a_video_track_is_unavailable(monkeypatch):
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: probe_result(0, b"nothing"))
    assert m.rtsp_available("rtsp://h/x") is False
