# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Customizations on the running stack: device choices, own video and model, live camera, overlay, detection log, captions.

Each test follows one guide against the real pipeline server (streams uav-test-*, cleaned up afterwards). A GPU, NPU or
camera the host lacks is skipped with the reason; captioning also needs the VLM exported for its device (heavy).
"""

import glob
import itertools
import json
import os
import shutil
import subprocess
import uuid

import pytest

from lib import devices, profile, repo, stack
from live.helpers import assert_refused, caption_text, end_state, frames_flow, plan_request, start_running, unique_path, vlm_device

pytestmark = pytest.mark.needs_docker
VLM = "InternVL2-1B"


def marks(det, vlm):
    out = [getattr(pytest.mark, f"needs_{d}") for d in sorted({det, vlm} - {None, "cpu"})]
    return out + ([pytest.mark.heavy, pytest.mark.needs_vlm] if vlm else [])


MATRIX = [pytest.param(d, v, marks=marks(d, v), id=f"det-{d}-vlm-{v or 'off'}") for d, v in itertools.product(("cpu", "gpu", "npu"), (None, "cpu", "gpu"))]


@pytest.mark.parametrize("det,vlm", MATRIX)
def test_the_request_the_camera_file_builds_runs_on_the_chosen_devices(cleanup_pipelines, det, vlm):
    if vlm and not devices.vlm_model_present(vlm, VLM):
        profile.captions_unavailable(f"{VLM} is not exported for {vlm.upper()} (make vlm-model VLM_DEVICE={vlm.upper()})")
    pipeline, request = plan_request(det, vlm)
    instance = start_running(cleanup_pipelines, pipeline, request, timeout=150)
    launch = cleanup_pipelines.instance(instance)["launch_command"]
    assert f"device={det.upper()}" in launch.split("gvadetect", 1)[1].split("!", 1)[0], launch
    assert frames_flow(cleanup_pipelines, instance), f"{pipeline} processes no frames: {cleanup_pipelines.state(instance)}"


# ── overlay ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("overlay", [True, False])
def test_the_stream_is_served_with_the_overlay_on_and_off(cleanup_pipelines, host_ip, overlay):
    if not stack.have("ffprobe"):
        pytest.skip("ffprobe is not installed")
    pipeline, request = plan_request("cpu", overlay=overlay)
    instance = start_running(cleanup_pipelines, pipeline, request)
    assert cleanup_pipelines.instance(instance)["request"]["destination"]["frame"].get("overlay", True) is overlay
    path = request["destination"]["frame"]["path"]
    video = stack.wait_for_stream(f"rtsp://{host_ip}:8555/{path}")
    assert video["codec_name"] == "h264", video


# ── own video (use-your-own-video guide) ─────────────────────────────────────


@pytest.fixture
def own_video(tmp_path):
    """A clip prepared with scripts/convert_video.sh and copied into the container's videos folder."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    name = f"uav_test_own_{uuid.uuid4().hex[:8]}.avi"
    source = tmp_path / "src.mp4"
    made = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=3", "-c:v", "libx264", "-y", str(source)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert made.returncode == 0, made.stderr
    out = tmp_path / name
    done = subprocess.run(
        ["bash", str(repo.VA / "scripts/convert_video.sh"), str(source), "-o", str(out), "-n", "60", "-g", "30", "-p", "ultrafast"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    target = f"{stack.RESOURCES}/videos/{name}"
    copied = stack.docker("cp", str(out), f"{stack.DLSPS_CONTAINER}:{target}")  # lands as root: removed with exec -u root
    assert copied.returncode == 0, copied.stderr
    try:
        yield name
    finally:
        stack.docker("exec", "-u", "root", stack.DLSPS_CONTAINER, "rm", "-f", target)


def test_a_converted_own_video_runs_as_a_camera_source(cleanup_pipelines, own_video):
    pipeline, request = plan_request("cpu", video=own_video)
    instance = start_running(cleanup_pipelines, pipeline, request)
    assert frames_flow(cleanup_pipelines, instance), cleanup_pipelines.state(instance)


# ── detection model (modify-model guide) ─────────────────────────────────────


@pytest.fixture
def own_model():
    """The bundled model copied to a folder of its own below resources/models; its path relative to that folder."""
    folder = f"uav-test-model-{uuid.uuid4().hex[:8]}"
    source, target = f"{stack.RESOURCES}/models/yolo11s/yolo11s_openvino_model", f"{stack.RESOURCES}/models/{folder}"
    made = stack.docker("exec", "-u", "root", stack.DLSPS_CONTAINER, "sh", "-c", f"mkdir -p {target} && cp -r {source}/. {target}/ && chmod -R a+rX {target}")
    assert made.returncode == 0, made.stderr
    try:
        yield f"{folder}/yolo11s.xml"
    finally:
        stack.docker("exec", "-u", "root", stack.DLSPS_CONTAINER, "rm", "-rf", target)


def test_an_own_model_in_its_own_folder_runs_with_its_own_model_instance(cleanup_pipelines, own_model):
    pipeline, request = plan_request("cpu", detection={"device": "cpu", "model": own_model})
    _, default = plan_request("cpu")
    assert request["parameters"]["detection_instance_id"] != default["parameters"]["detection_instance_id"]
    instance = start_running(cleanup_pipelines, pipeline, request)
    assert cleanup_pipelines.instance(instance)["request"]["parameters"]["detection_model"] == f"{stack.RESOURCES}/models/{own_model}"
    assert frames_flow(cleanup_pipelines, instance), cleanup_pipelines.state(instance)


def test_a_detection_model_that_does_not_exist_never_reaches_running(cleanup_pipelines):
    pipeline, request = plan_request("cpu", detection={"device": "cpu", "model": "nothing/here/model.xml"})
    assert end_state(cleanup_pipelines, pipeline, request) in (None, "ERROR", "ABORTED")


# ── live camera (configure-cameras guide, live cameras) ──────────────────────


def _mapped_camera() -> str:
    """The .env CAMERA_DEVICE_n path of the camera under test (the path the container sees it under)."""
    wanted = os.environ.get("UAV_TEST_CAMERA_DEVICE") or sorted(glob.glob("/dev/v4l/by-id/*"))[0]
    env = repo.env_keys(repo.VA / ".env") if (repo.VA / ".env").is_file() else {}
    for key in ("CAMERA_DEVICE_1", "CAMERA_DEVICE_2", "CAMERA_DEVICE_3", "CAMERA_DEVICE_4"):
        value = env.get(key, "")
        if value and value != "/dev/null" and os.path.realpath(value) == os.path.realpath(wanted):
            return value
    pytest.fail(f"{wanted} is not mapped into the pipeline server: set CAMERA_DEVICE_1={wanted} in .env and run make pymav-up")


@pytest.mark.needs_camera
@pytest.mark.needs_npu
def test_a_live_camera_runs_with_the_shipped_live_pipeline(cleanup_pipelines):
    pipeline, request = plan_request("npu", video=None, device=_mapped_camera(), width=640, height=480, fps=30)
    assert pipeline == "uav_camera_npu"
    instance = start_running(cleanup_pipelines, pipeline, request)
    assert frames_flow(cleanup_pipelines, instance), cleanup_pipelines.state(instance)


# ── caption limits ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("tokens", [0, -1, 4097, 100000, "50"])
def test_a_caption_length_outside_the_limits_is_refused(cleanup_pipelines, tokens):
    pipeline, request = plan_request("cpu", "cpu")
    request["parameters"]["captioner_max_new_tokens"] = tokens
    assert_refused(cleanup_pipelines, pipeline, request)


@pytest.mark.parametrize("prompt", ["x; rm -rf /", "$(id)", "a`b`", 'say "hi"', "line\nbreak", ""])
def test_a_prompt_with_characters_outside_the_allowed_set_is_refused(cleanup_pipelines, prompt):
    pipeline, request = plan_request("cpu", "cpu")
    request["parameters"]["captioner_prompt"] = prompt
    assert_refused(cleanup_pipelines, pipeline, request)


@pytest.mark.heavy
@pytest.mark.needs_vlm
def test_a_custom_prompt_and_caption_length_reach_the_caption(cleanup_pipelines, host_ip):
    pipeline, request = plan_request("cpu", vlm_device(), tokens=12)
    request["parameters"]["captioner_prompt"] = "Name the main colour in the scene."
    request["parameters"]["mqtt_topic"] = topic = f"uav/caption/{unique_path('cu')}"
    start_running(cleanup_pipelines, pipeline, request)
    message = stack.mqtt_first_message(host_ip, topic, timeout=120)
    assert message, f"no caption on {topic} within 120 s"
    text = caption_text(message[1])
    assert text, f"empty caption: {message[1][:200]!r}"
    assert len(text.split()) <= 15, f"a 12-token limit gave {len(text.split())} words: {text!r}"


# ── detection log (view-detection-logs guide) ────────────────────────────────

TELEMETRY = ("Name", "Frame", "ALT", "SPD", "HDG", "LAT", "LON", "SATS")


@pytest.fixture
def log_file():
    """A detection log path of this test inside the container, removed afterwards."""
    path = f"{stack.LOG_DIR}/{unique_path()}.jsonl"
    yield path
    stack.docker_exec(stack.DLSPS_CONTAINER, "rm", "-f", path)


def _log_body(log_file, video="uav_sample_front.avi"):
    return stack.pipeline_body(path=unique_path(), video=video, destination_extra={"metadata": {"type": "file", "path": log_file, "format": "json-lines"}})


def _log_rows(log_file) -> list:
    """The complete lines of the log so far (a line still being written is left out)."""
    out = stack.docker_exec(stack.DLSPS_CONTAINER, "cat", log_file)
    if out.returncode != 0:
        return []
    complete = out.stdout if out.stdout.endswith("\n") else out.stdout.rpartition("\n")[0]
    return [line for line in complete.splitlines() if line.strip()]


def _wait_rows(log_file, count, timeout=60) -> list:
    rows = stack.wait_for(lambda: (lambda r: r if len(r) >= count else None)(_log_rows(log_file)), timeout, 2)
    assert rows, f"fewer than {count} lines in {log_file} after {timeout} s"
    return rows


def test_the_detection_log_is_written_as_json_lines_and_can_be_copied_out(cleanup_pipelines, log_file, tmp_path):
    instance = start_running(cleanup_pipelines, "uav_object_detection_cpu", _log_body(log_file))
    _wait_rows(log_file, 5)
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
    start_running(cleanup_pipelines, "uav_object_detection_cpu", _log_body(log_file))
    objects = [o for line in _wait_rows(log_file, 20)[:20] for o in json.loads(line)["objects"]]
    telemetry = [o for o in objects if o["detection"]["label"].split(":")[0].strip() in TELEMETRY]
    assert telemetry, "no telemetry text in the first 20 lines"
    assert all(o["detection"]["confidence"] == 0 for o in telemetry)


@pytest.mark.parametrize("video", ["uav_sample_front.avi", "uav_sample_bottom.avi", "uav_sample_back.avi"])
def test_objects_are_detected_in_each_sample_video(cleanup_pipelines, log_file, video):
    """The detections the dashboard draws exist: real labels, confidence above the pipeline threshold, boxes inside the frame."""
    instance = start_running(cleanup_pipelines, "uav_object_detection_cpu", _log_body(log_file, video))
    rows = _wait_rows(log_file, 60)
    cleanup_pipelines.stop(instance)
    found = []
    for row in map(json.loads, rows):
        for obj in row["objects"]:
            detection = obj["detection"]
            if detection["label"].split(":")[0].strip() in TELEMETRY:
                continue
            found.append(detection)
            box = detection["bounding_box"]
            assert 0 <= box["x_min"] < box["x_max"] <= 1 and 0 <= box["y_min"] < box["y_max"] <= 1, box
    assert found, f"no object detected in {video}"
    assert all(d["confidence"] >= 0.4 for d in found), "a detection below the pipeline threshold was published"
    assert all(d["label"].strip() for d in found)


def test_several_pipelines_may_append_to_one_log_file(cleanup_pipelines, log_file):
    ids = [start_running(cleanup_pipelines, "uav_object_detection_cpu", _log_body(log_file)) for _ in range(2)]
    rows = _wait_rows(log_file, 20)
    for instance in ids:
        cleanup_pipelines.stop(instance)
    for line in rows:
        json.loads(line)  # lines of two writers interleave but never mix inside a line
