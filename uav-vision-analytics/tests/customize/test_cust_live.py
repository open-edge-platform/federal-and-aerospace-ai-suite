# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""CU-30..: customizations on the running stack: device choices, own video, overlay, detection log, caption limits.

Each test follows one guide against the real pipeline server (streams uav-test-*, cleaned up afterwards).
Captioning needs the VLM models (heavy); GPU/NPU choices are skipped on hosts without them.
"""
import itertools
import json
import shutil
import subprocess
import time

import pytest

from lib import repo, stack, va

pytestmark = pytest.mark.needs_docker
cc = va.camera_config()
_n = iter(range(10_000))


def stream():
    return f"uav-test-cu-{next(_n)}-{int(time.time()) % 100000}"


def plan_request(det, vlm=None, **camera):
    cam = {"id": "cu_test", "video": "uav_sample_front.avi", "detection": {"device": det}, **camera}
    if vlm:
        cam["captioning"] = {"enabled": True, "device": vlm, "max_new_tokens": 20}
    plan = cc.build_plan(cc.parse_config({"cameras": [cam]}), check_files=False)[0]
    request = json.loads(json.dumps(plan.request))
    request["destination"]["frame"]["path"] = stream()
    if "mqtt_topic" in request["parameters"]:
        request["parameters"]["mqtt_topic"] = "uav/caption/cu_test"
    return plan.pipeline, request


def marks(det, vlm):
    out = [getattr(pytest.mark, f"needs_{d}") for d in {det, vlm} - {None, "cpu"}]
    return out + ([pytest.mark.heavy] if vlm else [])


MATRIX = [pytest.param(d, v, marks=marks(d, v), id=f"det-{d}-vlm-{v or 'off'}") for d, v in itertools.product(("cpu", "gpu", "npu"), (None, "cpu", "gpu"))]


@pytest.mark.parametrize("det,vlm", MATRIX)
def test_the_request_the_camera_file_builds_runs_on_the_chosen_devices(cleanup_pipelines, det, vlm):
    pipeline, request = plan_request(det, vlm)
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code == 200, reply.text
    state = cleanup_pipelines.wait_running(reply.json(), 105)
    assert state, f"{pipeline} did not reach RUNNING"
    assert state["avg_fps"] >= 0


# ── overlay ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("overlay", [True, False])
def test_the_stream_is_served_with_the_overlay_on_and_off(cleanup_pipelines, host_ip, overlay):
    pipeline, request = plan_request("cpu", overlay=overlay)
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(reply.json(), 90)
    if not stack.have("ffprobe"):
        pytest.skip("ffprobe is not installed")
    video = stack.wait_for(lambda: stack.rtsp_probe(f"rtsp://{host_ip}:8555/{request['destination']['frame']['path']}", timeout=8), 40, 1)
    assert video and video["codec_name"] == "h264"


# ── own video ────────────────────────────────────────────────────────────────

@pytest.fixture
def own_video(tmp_path):
    """A video prepared with scripts/convert_video.sh and copied into the container's videos folder."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    name = f"uav_test_own_{int(time.time()) % 100000}.avi"
    source = tmp_path / "src.mp4"
    made = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=3", "-c:v", "libx264", "-y", str(source)],
                          capture_output=True, text=True, timeout=60)
    assert made.returncode == 0, made.stderr
    out = tmp_path / name
    done = subprocess.run(["bash", str(repo.VA / "scripts/convert_video.sh"), str(source), "-o", str(out), "-n", "60", "-g", "30", "-p", "ultrafast"],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    target = f"/home/pipeline-server/resources/videos/{name}"
    copied = stack.docker("cp", str(out), f"{stack.DLSPS_CONTAINER}:{target}")  # lands as root: cleanup needs exec -u root
    assert copied.returncode == 0, copied.stderr
    try:
        yield name
    finally:
        stack.docker("exec", "-u", "root", stack.DLSPS_CONTAINER, "rm", "-f", target)


def test_a_converted_own_video_runs_as_a_camera_source(cleanup_pipelines, own_video):
    pipeline, request = plan_request("cpu", video=own_video)
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code == 200, reply.text
    instance = reply.json()
    assert cleanup_pipelines.wait_running(instance, 90)
    assert stack.wait_for(lambda: cleanup_pipelines.state(instance).get("frame_fps", 0) > 0, 30, 1)


def test_a_video_that_is_not_in_the_videos_folder_never_reaches_running(cleanup_pipelines):
    pipeline, request = plan_request("cpu", video="uav_test_missing.avi")
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    if reply.status_code == 200:
        end = cleanup_pipelines.wait_state(reply.json(), {"ERROR", "ABORTED", "COMPLETED"}, 60)
        assert end and end["state"] == "ERROR", end
    else:
        assert reply.status_code >= 400


# ── detection model ──────────────────────────────────────────────────────────

def test_a_detection_model_that_does_not_exist_never_reaches_running(cleanup_pipelines):
    pipeline, request = plan_request("cpu", detection={"device": "cpu", "model": "nothing/here/model.xml"})
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    if reply.status_code == 200:
        end = cleanup_pipelines.wait_state(reply.json(), {"RUNNING", "ERROR", "ABORTED"}, 90)
        assert end and end["state"] in ("ERROR", "ABORTED"), end
    else:
        assert reply.status_code >= 400


@pytest.mark.parametrize("model", ["/etc/passwd", "/home/pipeline-server/resources/models/../../../etc/x.xml", "/tmp/m.xml", "m.xml"])
def test_a_detection_model_path_outside_the_models_folder_is_refused(cleanup_pipelines, model):
    reply = cleanup_pipelines.start("uav_object_detection_cpu", stack.pipeline_body(path=stream(), extra={"detection_model": model}))
    assert reply.status_code >= 400, reply.text


def test_a_request_that_does_not_match_a_pattern_is_rejected_and_nothing_starts(cleanup_pipelines):
    """modify-pipelines guide, 'The parameters schema': the request is rejected (the pipeline server answers 500 'Unexpected error')."""
    reply = cleanup_pipelines.start("uav_object_detection_cpu", stack.pipeline_body(path=stream(), extra={"detection_model": "/home/pipeline-server/resources/models/x.onnx"}))
    assert reply.status_code >= 400, f"{reply.status_code} {reply.text}"


# ── caption limits ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("tokens", [0, -1, 4097, 100000])
def test_a_caption_length_outside_the_limits_is_refused(cleanup_pipelines, tokens):
    pipeline, request = plan_request("cpu", "cpu")
    request["parameters"]["captioner_max_new_tokens"] = tokens
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code >= 400, reply.text


@pytest.mark.parametrize("prompt", ["x; rm -rf /", "$(id)", "a`b`", 'say "hi"', "line\nbreak"])
def test_a_prompt_with_characters_outside_the_allowed_set_is_refused(cleanup_pipelines, prompt):
    pipeline, request = plan_request("cpu", "cpu")
    request["parameters"]["captioner_prompt"] = prompt
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code >= 400, reply.text


@pytest.mark.heavy
def test_a_custom_prompt_and_caption_length_reach_the_caption(cleanup_pipelines, host_ip):
    pipeline, request = plan_request("cpu", "cpu")
    request["parameters"]["captioner_prompt"] = "Name the main colour in the scene."
    request["parameters"]["captioner_max_new_tokens"] = 12
    request["parameters"]["mqtt_topic"] = topic = f"uav/caption/cu_{int(time.time()) % 100000}"
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(reply.json(), 90)
    message = stack.mqtt_first_message(host_ip, topic, timeout=90)
    assert message and message[1].strip()
    assert len(message[1].split()) < 120, "a 12-token limit gave a long text"


# ── detection log (view-detection-logs guide) ────────────────────────────────

LOG = f"{stack.RESOURCES}/uav-test-cu.jsonl"


@pytest.fixture
def log_file():
    yield LOG
    stack.docker_exec(stack.DLSPS_CONTAINER, "rm", "-f", LOG)


def test_the_detection_log_is_written_as_json_lines_and_can_be_copied_out(cleanup_pipelines, log_file, tmp_path):
    body = stack.pipeline_body(path=stream(), destination_extra={"metadata": {"type": "file", "path": log_file, "format": "json-lines"}})
    reply = cleanup_pipelines.start("uav_object_detection_cpu", body)
    assert reply.status_code == 200, reply.text
    instance = reply.json()
    assert cleanup_pipelines.wait_running(instance, 90)
    assert stack.wait_for(lambda: stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", f"wc -l < {log_file}").stdout.strip().isdigit()
                          and int(stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", f"wc -l < {log_file}").stdout.strip()) >= 5, 60, 2)
    cleanup_pipelines.stop(instance)
    copied = tmp_path / "log.jsonl"
    assert stack.docker("cp", f"{stack.DLSPS_CONTAINER}:{log_file}", str(copied)).returncode == 0
    rows = [json.loads(line) for line in copied.read_text().splitlines() if line.strip()]
    assert len(rows) >= 5
    for row in rows:
        assert {"objects", "resolution", "timestamp"} <= set(row)
        assert row["resolution"]["width"] > 0
        for obj in row["objects"]:
            assert {"detection", "x", "y", "w", "h"} <= set(obj) and {"bounding_box", "confidence", "label"} <= set(obj["detection"])


def test_telemetry_lines_in_the_log_have_confidence_0_as_the_guide_says(cleanup_pipelines, log_file):
    body = stack.pipeline_body(path=stream(), destination_extra={"metadata": {"type": "file", "path": log_file, "format": "json-lines"}})
    instance = cleanup_pipelines.start("uav_object_detection_cpu", body).json()
    assert cleanup_pipelines.wait_running(instance, 90)
    time.sleep(6)
    cleanup_pipelines.stop(instance)
    text = stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", f"head -n 20 {log_file}").stdout
    objects = [o for line in text.splitlines() if line.strip() for o in json.loads(line)["objects"]]
    telemetry = [o for o in objects if o["detection"]["label"].split(":")[0].strip() in ("Name", "Frame", "ALT", "HDG")]
    assert telemetry and all(o["detection"]["confidence"] == 0 for o in telemetry)


@pytest.mark.parametrize("video", ["uav_sample_front.avi", "uav_sample_bottom.avi", "uav_sample_back.avi"])
def test_objects_are_detected_in_each_sample_video(cleanup_pipelines, log_file, video):
    """Case 88: the detections the dashboard draws exist: real labels, confidence above the pipeline threshold, boxes inside the frame."""
    body = stack.pipeline_body(path=stream(), video=video,
                               destination_extra={"metadata": {"type": "file", "path": log_file, "format": "json-lines"}})
    instance = cleanup_pipelines.start("uav_object_detection_cpu", body).json()
    assert cleanup_pipelines.wait_running(instance, 90)
    assert stack.wait_for(lambda: int(stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", f"wc -l < {log_file} 2>/dev/null || echo 0").stdout.strip() or 0) >= 60, 60, 2)
    cleanup_pipelines.stop(instance)
    rows = [json.loads(line) for line in stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", f"cat {log_file}").stdout.splitlines() if line.strip()]
    telemetry = ("Name", "Frame", "ALT", "SPD", "HDG", "LAT", "LON", "SATS")
    found = []
    for row in rows:
        for obj in row["objects"]:
            detection = obj["detection"]
            if detection["label"].split(":")[0].strip() in telemetry:
                continue
            found.append(detection)
            box = detection["bounding_box"]
            assert 0 <= box["x_min"] < box["x_max"] <= 1 and 0 <= box["y_min"] < box["y_max"] <= 1, box
    assert found, f"no object detected in {video}"
    assert all(d["confidence"] >= 0.4 for d in found), "a detection below the pipeline threshold was published"
    assert all(d["label"].strip() for d in found)


def test_several_pipelines_may_append_to_one_log_file(cleanup_pipelines, log_file):
    ids = []
    for _ in range(2):
        body = stack.pipeline_body(path=stream(), destination_extra={"metadata": {"type": "file", "path": log_file, "format": "json-lines"}})
        reply = cleanup_pipelines.start("uav_object_detection_cpu", body)
        assert reply.status_code == 200, reply.text
        ids.append(reply.json())
    for instance in ids:
        assert cleanup_pipelines.wait_running(instance, 90)
    time.sleep(5)
    for instance in ids:
        cleanup_pipelines.stop(instance)
    lines = stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", f"cat {log_file}").stdout.splitlines()
    assert len(lines) > 10
    for line in (l for l in lines if l.strip()):
        json.loads(line)       # lines of two writers interleave but never mix inside a line
