# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Pipelines through the REST API: lifecycle, RTSP output, the request contract, bad input, devices, captions.

Every pipeline started here streams to uav-test-* and is deleted after the test (cleanup_pipelines).
"""

import re
import time

import pytest

from lib import stack, va
from live.helpers import assert_refused, caption_text, end_state, frames_flow, plan_request, start_running, unique_path, vlm_device

pytestmark = pytest.mark.needs_docker
CPU = "uav_object_detection_cpu"
HEX32 = re.compile(r"^[0-9a-f]{32}$")
UNKNOWN_ID = "0" * 32
ACTIVE = ("RUNNING", "QUEUED", "STARTING")


@pytest.fixture
def running(cleanup_pipelines):
    """A running CPU detection pipeline: (client, instance id, stream path)."""
    stream = unique_path()
    instance = start_running(cleanup_pipelines, CPU, stack.pipeline_body(path=stream))
    return cleanup_pipelines, instance, stream


# ── lifecycle ─────────────────────────────────────────────────────────────────


def test_start_returns_a_32_char_hex_instance_id(running):
    _, instance, _ = running
    assert HEX32.match(instance), instance


def test_a_started_pipeline_runs_and_processes_frames(running):
    dlsps, instance, _ = running
    state = frames_flow(dlsps, instance)
    assert state, f"no frames processed within 30 s: {dlsps.state(instance)}"
    assert state["avg_fps"] > 1, state


def test_the_instance_echoes_the_request_it_was_started_with(running):
    dlsps, instance, stream = running
    info = dlsps.instance(instance)
    assert info["request"]["pipeline"]["version"] == CPU
    assert info["request"]["destination"]["frame"]["path"] == stream
    assert info["request"]["parameters"]["video"] == "uav_sample_front.avi"
    assert "gvadetect device=CPU" in info["launch_command"]


def test_the_stream_is_h264_on_the_nginx_rtsp_port(running, host_ip):
    if not stack.have("ffprobe"):
        pytest.skip("ffprobe is not installed")
    _, _, stream = running
    video = stack.wait_for_stream(f"rtsp://{host_ip}:8555/{stream}")
    assert video["codec_name"] == "h264" and video["width"] >= 640, video


def test_a_stopped_pipeline_ends_and_its_stream_goes_away(running, host_ip):
    dlsps, instance, stream = running
    assert dlsps.stop(instance).status_code == 200
    state = dlsps.wait_state(instance, {"ABORTED", "COMPLETED", "ERROR"}, 30)
    assert state and state["state"] == "ABORTED", state
    if stack.have("ffprobe"):
        assert stack.wait_for(lambda: stack.rtsp_probe(f"rtsp://{host_ip}:8555/{stream}", timeout=5) is None, 20, 2), "the stream is still served"


def test_a_stopped_pipeline_is_not_counted_as_active_and_a_second_delete_is_not_a_server_error(running):
    dlsps, instance, _ = running
    assert dlsps.stop(instance).status_code == 200
    assert dlsps.wait_state(instance, {"ABORTED"}, 30), dlsps.state(instance)
    assert instance not in [s["id"] for s in dlsps.status() if s["state"] in ACTIVE]
    again = dlsps.delete(f"/pipelines/{instance}")
    assert again.status_code < 500, f"a second DELETE answered {again.status_code}: {again.text}"
    assert dlsps.state(instance)["state"] == "ABORTED"


def test_two_pipelines_run_side_by_side_on_different_paths(cleanup_pipelines):
    ids = [start_running(cleanup_pipelines, CPU, stack.pipeline_body(path=unique_path())) for _ in range(2)]
    assert len(set(ids)) == 2
    assert all(cleanup_pipelines.state(i)["state"] == "RUNNING" for i in ids)


def test_a_second_start_on_a_used_stream_path_never_runs(cleanup_pipelines):
    """Two cameras must never share a path: camera_config rejects duplicates, and the pipeline server does not run both."""
    stream = unique_path()
    start_running(cleanup_pipelines, CPU, stack.pipeline_body(path=stream))
    second = cleanup_pipelines.start(CPU, stack.pipeline_body(path=stream))
    if second.status_code != 200:
        assert second.status_code >= 400
        return
    end = cleanup_pipelines.wait_state(second.json(), {"ERROR", "ABORTED"}, 60)
    assert end and end["state"] == "ERROR", end


def test_an_unknown_instance_is_a_client_error_for_status_and_delete(dlsps):
    assert dlsps.delete(f"/pipelines/{UNKNOWN_ID}").status_code == 400
    assert dlsps.delete("/pipelines/not-an-id").status_code in (400, 404)
    assert dlsps.get(f"/pipelines/{UNKNOWN_ID}/status").status_code in (400, 404)


def test_deleting_by_pipeline_name_and_number_is_not_the_way_and_nothing_stops(running):
    """uav-manage-pipelines skill: DELETE uses the instance id, not /pipelines/{name}/{id}."""
    dlsps, instance, _ = running
    assert dlsps.delete(f"/pipelines/user_defined_pipelines/{CPU}/{instance}").status_code in (400, 404, 405)
    assert dlsps.state(instance)["state"] == "RUNNING"


def test_the_status_list_has_the_instance_with_its_state(running):
    dlsps, instance, _ = running
    entry = next(s for s in dlsps.status() if s["id"] == instance)
    assert entry["state"] == "RUNNING" and {"avg_fps", "elapsed_time", "start_time"} <= set(entry)


# ── the request contract ──────────────────────────────────────────────────────


def test_a_metadata_path_in_the_logs_folder_is_accepted(cleanup_pipelines):
    log = f"{stack.LOG_DIR}/{unique_path()}.jsonl"
    body = stack.pipeline_body(path=unique_path(), destination_extra={"metadata": {"type": "file", "path": log, "format": "json-lines"}})
    try:
        instance = start_running(cleanup_pipelines, CPU, body)
        cleanup_pipelines.stop(instance)
    finally:
        stack.docker_exec(stack.DLSPS_CONTAINER, "rm", "-f", log)


@pytest.mark.parametrize(
    "bad", ["/tmp/uav-test.jsonl", "/etc/passwd", f"{stack.RESOURCES}/../escape.jsonl", "relative.jsonl", "/home/pipeline-server/resourcesX/a.jsonl"]
)
def test_a_metadata_path_outside_the_resources_folder_is_rejected(cleanup_pipelines, bad):
    body = stack.pipeline_body(path=unique_path(), destination_extra={"metadata": {"type": "file", "path": bad, "format": "json-lines"}})
    reply = cleanup_pipelines.start(CPU, body)
    assert reply.status_code == 400, f"{bad}: {reply.status_code} {reply.text}"


def test_the_configured_pipelines_write_their_metadata_to_dev_null_by_default():
    for p in va.pipeline_config("config-pymavlink"):
        publishers = re.findall(r"gvametapublish[^!]*", p["pipeline"])
        assert publishers and all("file-path=/dev/null" in g for g in publishers), p["name"]


@pytest.mark.parametrize("frame", [{"type": "rtsp", "path": "bad path!", "encoding": "h264"}, {"type": "ftp", "path": "uav-test-type", "encoding": "h264"}])
def test_a_bad_stream_destination_is_rejected_with_400(cleanup_pipelines, frame):
    reply = cleanup_pipelines.start(CPU, {"destination": {"frame": frame}, "parameters": {"video": "uav_sample_front.avi"}})
    assert reply.status_code == 400, reply.text


def test_a_body_that_is_not_json_is_a_400(dlsps):
    reply = dlsps.http.post(f"{dlsps.base}/pipelines/user_defined_pipelines/{CPU}", data="{nope", headers={"Content-Type": "application/json"}, timeout=15)
    assert reply.status_code == 400


@pytest.mark.parametrize("name", ["uav_object_detection_tpu", "uav_camera_cpu"])
def test_an_unknown_pipeline_is_not_started(cleanup_pipelines, name):
    """uav_camera_cpu is documented but only shipped in config-pymavlink-realsense.json, so it is not registered."""
    before = {s["id"] for s in cleanup_pipelines.status()}
    reply = cleanup_pipelines.start(name, stack.pipeline_body(path=unique_path()))
    assert reply.status_code in (400, 404), f"{name}: {reply.status_code} {reply.text}"
    assert {s["id"] for s in cleanup_pipelines.status()} == before


@pytest.mark.parametrize(
    "name,value",
    [
        ("video", "../x.avi"),
        ("video", "a b.avi"),
        ("video", "x.avi;rm"),
        ("video", "x.avi ! fakesink"),
        ("overlay_label", "a;b"),
        ("overlay_label", "$(id)"),
        ("overlay_label", "x" * 49),
        ("detection_model", "/etc/passwd"),
        ("detection_model", "/tmp/m.xml"),
        ("detection_model", "m.xml"),
        ("detection_model", f"{stack.RESOURCES}/models/../../../etc/x.xml"),
        ("detection_model", f"{stack.RESOURCES}/models/a/../b.xml"),
        ("detection_model", f"{stack.RESOURCES}/models/x.onnx"),
        ("detection_instance_id", "UPPER CASE"),
        ("detection_instance_id", 5),
    ],
)
def test_a_parameter_that_breaks_its_schema_starts_nothing(cleanup_pipelines, name, value):
    """modify-pipelines guide: a value that does not match its pattern or type is rejected (500 'Unexpected error') and nothing starts."""
    assert_refused(cleanup_pipelines, CPU, stack.pipeline_body(path=unique_path(), extra={name: value}))


def test_a_missing_video_file_ends_the_pipeline_in_error_instead_of_hanging(cleanup_pipelines):
    state = end_state(cleanup_pipelines, CPU, stack.pipeline_body(path=unique_path(), video="uav_not_there.avi"))
    assert state in (None, "ERROR"), state


# ── devices ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("device", [pytest.param("gpu", marks=pytest.mark.needs_gpu), pytest.param("npu", marks=pytest.mark.needs_npu)])
def test_the_accelerator_pipeline_runs_on_its_device(cleanup_pipelines, device):
    pipeline = f"uav_object_detection_{device}"
    instance = start_running(cleanup_pipelines, pipeline, stack.pipeline_body(path=unique_path(), extra={"detection_instance_id": f"inst{device}_test"}))
    assert f"device={device.upper()}" in cleanup_pipelines.instance(instance)["launch_command"]
    assert frames_flow(cleanup_pipelines, instance), f"{pipeline} processes no frames: {cleanup_pipelines.state(instance)}"


# ── captioning (needs the VLM) ───────────────────────────────────────────────


@pytest.mark.heavy
@pytest.mark.needs_vlm
def test_a_caption_reaches_mqtt_on_the_requested_topic(cleanup_pipelines, host_ip):
    pipeline, body = plan_request("cpu", vlm_device(), tokens=30)
    body["parameters"]["mqtt_topic"] = topic = f"uav/caption/uav_test_{time.time_ns() % 10**8}"
    start_running(cleanup_pipelines, pipeline, body)
    message = stack.mqtt_first_message(host_ip, topic, timeout=120)
    assert message, f"no caption on {topic} within 120 s"
    assert caption_text(message[1]), f"empty caption: {message[1][:200]!r}"


@pytest.mark.parametrize("topic", ["other/topic", "uav/caption/a b", "uav/caption/", "uav/caption/a/b", "uav/#"])
def test_a_caption_topic_outside_the_caption_namespace_is_rejected(cleanup_pipelines, topic):
    """The schema refuses the request before any model is loaded, so no VLM is needed."""
    pipeline, body = plan_request("cpu", "cpu")
    body["parameters"]["mqtt_topic"] = topic
    assert_refused(cleanup_pipelines, pipeline, body)
