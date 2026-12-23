# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""LP-01..: pipelines through the REST API: lifecycle, RTSP output, the rc3 request contract, bad input, captions.

Every pipeline started here streams to uav-test-* and is deleted after the test (cleanup_pipelines).
"""
import json
import re
import time

import pytest

from lib import stack, va

pytestmark = pytest.mark.needs_docker
CPU = "uav_object_detection_cpu"
HEX32 = re.compile(r"^[0-9a-f]{32}$")
_n = iter(range(10_000))


def path():
    return f"uav-test-{next(_n)}-{int(time.time()) % 100000}"


@pytest.fixture
def running(cleanup_pipelines):
    """A running CPU detection pipeline: (client, instance id, stream path)."""
    stream = path()
    reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=stream))
    assert reply.status_code == 200, reply.text
    instance = reply.json()
    assert cleanup_pipelines.wait_running(instance, 90), cleanup_pipelines.state(instance)
    return cleanup_pipelines, instance, stream


# ── lifecycle ─────────────────────────────────────────────────────────────────

def test_start_returns_a_32_char_hex_instance_id(running):
    _, instance, _ = running
    assert HEX32.match(instance), instance


def test_a_started_pipeline_runs_and_processes_frames(running):
    dlsps, instance, _ = running
    state = stack.wait_for(lambda: (s := dlsps.state(instance)) if dlsps.state(instance).get("frame_fps", 0) > 0 else None, 30, 1)
    assert state and state["state"] == "RUNNING" and state["avg_fps"] > 1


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
    video = stack.wait_for(lambda: stack.rtsp_probe(f"rtsp://{host_ip}:8555/{stream}", timeout=8), 40, 1)
    assert video and video["codec_name"] == "h264" and video["width"] >= 640


def test_a_stopped_pipeline_ends_and_its_stream_goes_away(running, host_ip):
    dlsps, instance, stream = running
    assert dlsps.stop(instance).status_code == 200
    state = dlsps.wait_state(instance, {"ABORTED", "COMPLETED", "ERROR"}, 30)
    assert state and state["state"] == "ABORTED"
    if stack.have("ffprobe"):
        assert stack.wait_for(lambda: stack.rtsp_probe(f"rtsp://{host_ip}:8555/{stream}", timeout=5) is None, 20, 2)


def test_a_stopped_pipeline_is_not_counted_as_active(running):
    dlsps, instance, _ = running
    dlsps.stop(instance)
    dlsps.wait_state(instance, {"ABORTED"}, 30)
    active = [s["id"] for s in dlsps.status() if s["state"] in ("RUNNING", "QUEUED", "STARTING")]
    assert instance not in active


def test_two_pipelines_run_side_by_side_on_different_paths(cleanup_pipelines):
    ids = []
    for _ in range(2):
        reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=path()))
        assert reply.status_code == 200, reply.text
        ids.append(reply.json())
    assert len(set(ids)) == 2
    for instance in ids:
        assert cleanup_pipelines.wait_running(instance, 90), cleanup_pipelines.state(instance)


def test_a_second_start_on_a_used_stream_path_ends_in_error(cleanup_pipelines):
    """DLSPS rc3 also aborts the pipeline that already streams there, so two cameras must never share a path
    (camera_config rejects duplicates) and nobody should POST a camera twice."""
    stream = path()
    first = cleanup_pipelines.start(CPU, stack.pipeline_body(path=stream)).json()
    assert cleanup_pipelines.wait_running(first, 90)
    second = cleanup_pipelines.start(CPU, stack.pipeline_body(path=stream))
    if second.status_code == 200:
        end = cleanup_pipelines.wait_state(second.json(), {"ERROR", "ABORTED"}, 60)
        assert end and end["state"] == "ERROR", end
    assert not [s for s in cleanup_pipelines.status() if s["state"] == "RUNNING" and s["id"] == second.text.strip('"')]


def test_deleting_an_unknown_instance_is_a_client_error(dlsps):
    assert dlsps.delete("/pipelines/" + "0" * 32).status_code == 400
    assert dlsps.delete("/pipelines/not-an-id").status_code in (400, 404)


def test_deleting_by_pipeline_name_and_number_is_not_the_way_and_nothing_stops(running):
    """uav-manage-pipelines skill: DELETE uses the instance id, not /pipelines/{name}/{id}."""
    dlsps, instance, _ = running
    assert dlsps.delete(f"/pipelines/user_defined_pipelines/{CPU}/{instance}").status_code in (400, 404, 405)
    assert dlsps.state(instance)["state"] == "RUNNING"


def test_the_status_list_has_the_instance_with_its_state(running):
    dlsps, instance, _ = running
    entry = next(s for s in dlsps.status() if s["id"] == instance)
    assert entry["state"] == "RUNNING" and {"avg_fps", "elapsed_time", "start_time"} <= set(entry)


# ── the request contract (rc3) ────────────────────────────────────────────────

def test_a_metadata_path_below_the_resources_folder_is_accepted(cleanup_pipelines):
    log = f"{stack.RESOURCES}/uav-test-meta.jsonl"
    body = stack.pipeline_body(path=path(), destination_extra={"metadata": {"type": "file", "path": log, "format": "json-lines"}})
    try:
        reply = cleanup_pipelines.start(CPU, body)
        assert reply.status_code == 200, reply.text
        assert cleanup_pipelines.wait_running(reply.json(), 90)
        cleanup_pipelines.stop(reply.json())
    finally:
        stack.docker_exec(stack.DLSPS_CONTAINER, "rm", "-f", log)


@pytest.mark.parametrize("bad", ["/tmp/uav-test.jsonl", "/etc/passwd", f"{stack.RESOURCES}/../escape.jsonl", "relative.jsonl", "/home/pipeline-server/resourcesX/a.jsonl"])
def test_a_metadata_path_outside_the_resources_folder_is_rejected(cleanup_pipelines, bad):
    body = stack.pipeline_body(path=path(), destination_extra={"metadata": {"type": "file", "path": bad, "format": "json-lines"}})
    reply = cleanup_pipelines.start(CPU, body)
    assert reply.status_code == 400, f"{bad}: {reply.status_code} {reply.text}"


def test_the_configured_pipelines_do_not_write_metadata_to_disk_by_default(dlsps):
    for p in va.pipeline_config("config-pymavlink"):
        assert "/dev/null" in json.dumps(p) or "metadata" not in json.dumps(p), p["name"]


@pytest.mark.parametrize("frame", [{"type": "rtsp", "path": "bad path!", "encoding": "h264"},
                                   {"type": "ftp", "path": "uav-test-type", "encoding": "h264"}])
def test_a_bad_stream_destination_is_rejected_with_400(cleanup_pipelines, frame):
    reply = cleanup_pipelines.start(CPU, {"destination": {"frame": frame}, "parameters": {"video": "uav_sample_front.avi"}})
    assert reply.status_code == 400, reply.text


def test_a_body_that_is_not_json_is_a_400(dlsps):
    reply = dlsps.http.post(f"{dlsps.base}/pipelines/user_defined_pipelines/{CPU}", data="{nope", headers={"Content-Type": "application/json"}, timeout=15)
    assert reply.status_code == 400


def test_an_unknown_pipeline_is_not_started(dlsps):
    reply = dlsps.start("uav_object_detection_tpu", stack.pipeline_body(path=path()))
    assert reply.status_code in (400, 404)


@pytest.mark.parametrize("name,value", [("video", "../x.avi"), ("video", "a b.avi"), ("video", "x.avi;rm"), ("overlay_label", "a;b"),
                                        ("overlay_label", "$(id)"), ("detection_model", "/etc/passwd"), ("detection_instance_id", "UPPER CASE")])
def test_a_parameter_that_breaks_its_pattern_starts_nothing(cleanup_pipelines, name, value):
    """DLSPS rc3 answers 500 'Unexpected error' for a failed pattern; what matters is that nothing starts."""
    before = {s["id"] for s in cleanup_pipelines.status()}
    body = stack.pipeline_body(path=path(), extra={name: value})
    reply = cleanup_pipelines.start(CPU, body)
    assert reply.status_code >= 400, f"{name}={value!r} was accepted: {reply.text}"
    assert {s["id"] for s in cleanup_pipelines.status()} == before


def test_a_missing_video_file_ends_the_pipeline_in_error_instead_of_hanging(cleanup_pipelines):
    reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=path(), video="uav_not_there.avi"))
    if reply.status_code != 200:
        assert reply.status_code >= 400
        return
    state = cleanup_pipelines.wait_state(reply.json(), {"ERROR", "ABORTED", "COMPLETED"}, 60)
    assert state and state["state"] == "ERROR", state


def test_a_second_pipeline_on_the_npu_name_is_known_even_without_an_npu(dlsps):
    assert "uav_object_detection_npu" in dlsps.pipeline_names()


# ── devices ──────────────────────────────────────────────────────────────────

@pytest.mark.needs_gpu
def test_the_gpu_pipeline_runs(cleanup_pipelines):
    reply = cleanup_pipelines.start("uav_object_detection_gpu", stack.pipeline_body(path=path(), extra={"detection_instance_id": "instgpu_test"}))
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(reply.json(), 90), "no RUNNING within 90 s"


@pytest.mark.needs_npu
def test_the_npu_pipeline_runs(cleanup_pipelines):
    reply = cleanup_pipelines.start("uav_object_detection_npu", stack.pipeline_body(path=path(), extra={"detection_instance_id": "instnpu_test"}))
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(reply.json(), 90), "no RUNNING within 90 s"


# ── captioning (needs the VLM) ───────────────────────────────────────────────

@pytest.mark.heavy
def test_a_caption_reaches_mqtt_on_the_requested_topic(cleanup_pipelines, host_ip):
    topic = f"uav/caption/test_{int(time.time()) % 100000}"
    body = stack.pipeline_body(path=path(), extra={"mqtt_topic": topic, "captioner_max_new_tokens": 30})
    reply = cleanup_pipelines.start("uav_object_detection_cpu_cpu", body)
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(reply.json(), 90)
    message = stack.mqtt_first_message(host_ip, topic, timeout=90)
    assert message, "no caption within 240 s"
    assert message[1].strip(), "empty caption"


@pytest.mark.heavy
def test_a_caption_topic_outside_the_caption_namespace_is_rejected(cleanup_pipelines):
    for topic in ("other/topic", "uav/caption/a b", "uav/caption/"):
        reply = cleanup_pipelines.start("uav_object_detection_cpu_cpu", stack.pipeline_body(path=path(), extra={"mqtt_topic": topic}))
        assert reply.status_code >= 400, topic
