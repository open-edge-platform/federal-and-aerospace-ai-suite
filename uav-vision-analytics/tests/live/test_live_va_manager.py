# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The pipeline manager and check-cameras in the running container, with a cameras file.

The file is configs/cameras-pymavlink.yaml, lowered to the devices the host has (a CPU runner has no GPU or NPU), or the
file UAV_TEST_CAMERAS names, used exactly as written so its detection and captioning devices are what runs. The
disruptive tests start the cameras of the file with `--start-now` and stop them again; they skip when those streams
already run. The file is copied under /tmp, which the container shares.
"""

import os
import subprocess
import uuid
from pathlib import Path

import pytest
import yaml

from lib import devices, repo, stack, va

pytestmark = [pytest.mark.needs_docker, pytest.mark.timeout(900)]
SHIPPED_CAMERAS = repo.VA / "configs/cameras-pymavlink.yaml"
OWN_CAMERAS = os.environ.get("UAV_TEST_CAMERAS")  # a user's cameras file, tested as written
MANAGER = "/home/pipeline-server/scripts/pipeline_manager.py"
CAMERA_CONFIG = "/home/pipeline-server/scripts/camera_config.py"
START_TIMEOUT = 300  # the manager starts the cameras one after the other and waits up to 180 s for each


def _write_tmp(raw, tag: str) -> str:
    """A cameras file under /tmp (mounted into the container) that the container user can read."""
    path = f"/tmp/uav-test-{tag}-{uuid.uuid4().hex[:8]}.yaml"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(raw if isinstance(raw, str) else yaml.safe_dump(raw))
    os.chmod(path, 0o644)
    return path


@pytest.fixture(scope="module")
def cameras_file():
    if OWN_CAMERAS:
        raw, notes = yaml.safe_load(Path(OWN_CAMERAS).read_text(encoding="utf-8")), [f"{OWN_CAMERAS} as written"]
    else:
        raw, notes = devices.lowered(yaml.safe_load(SHIPPED_CAMERAS.read_text(encoding="utf-8")))
    path = _write_tmp(raw, "cameras")
    print("cameras used:", notes or "as shipped")
    try:
        yield path
    finally:
        os.unlink(path)


@pytest.fixture
def scratch_file():
    """Writes a cameras file under /tmp and removes it after the test."""
    made = []

    def write(raw):
        made.append(_write_tmp(raw, "scratch"))
        return made[-1]

    yield write
    for path in made:
        os.unlink(path)


def _plans(path):
    cc = va.camera_config()
    return cc.build_plan(cc.load_config(path), check_files=False)


def _paths_running(dlsps) -> dict:
    """Stream path -> status entry of every RUNNING or QUEUED instance."""
    found = {}
    for inst in dlsps.status():
        if inst.get("state") not in ("RUNNING", "QUEUED"):
            continue
        frame = (dlsps.instance(inst["id"]).get("request") or {}).get("destination", {}).get("frame") or {}
        if isinstance(frame, dict) and frame.get("path"):
            found[frame["path"]] = inst
    return found


def _all_running(dlsps, plans):
    found = _paths_running(dlsps)
    return found if all(p.rtsp_path in found and found[p.rtsp_path]["state"] == "RUNNING" for p in plans) else None


def _manager_alive() -> bool:
    return stack.docker_exec(stack.DLSPS_CONTAINER, "pgrep", "-f", "pipeline_manager.py").returncode == 0


def _manager(*args, timeout=90):
    return stack.docker_exec(stack.DLSPS_CONTAINER, "python3", MANAGER, *args, timeout=timeout)


def _stop_manager_and_cameras(dlsps, plans):
    """Stops the manager (it stops its cameras and holds its lock until done), then whatever still streams on the plan's paths."""
    stack.docker_exec(stack.DLSPS_CONTAINER, "pkill", "-f", "pipeline_manager.py")
    stack.wait_for(lambda: not _manager_alive(), 90, 2)
    for path, inst in _paths_running(dlsps).items():
        if path in {p.rtsp_path for p in plans}:
            dlsps.stop(inst["id"])
    stack.wait_for(lambda: not set(_paths_running(dlsps)) & {p.rtsp_path for p in plans}, 60, 2)


@pytest.fixture
def manager_started(dlsps, cameras_file):
    """The plans of the cameras file, with the manager started on it in the background."""
    plans = _plans(cameras_file)
    assert plans, "the cameras file enables no camera"
    busy = [p.rtsp_path for p in plans if p.rtsp_path in _paths_running(dlsps)]
    if busy or _manager_alive():
        pytest.skip(f"a pipeline manager or the streams {busy} already run (stop them first)")
    stack.docker("exec", "-d", stack.DLSPS_CONTAINER, "python3", MANAGER, "--start-now", "--config", cameras_file)
    try:
        yield plans
    finally:
        _stop_manager_and_cameras(dlsps, plans)


@pytest.fixture
def cameras_running(dlsps, manager_started):
    """Stream path -> status entry once every camera of the file runs."""
    running = stack.wait_for(lambda: _all_running(dlsps, manager_started), START_TIMEOUT, 3)
    assert running, f"not all started within {START_TIMEOUT} s: {sorted(_paths_running(dlsps))} of {[p.rtsp_path for p in manager_started]}"
    return running


@pytest.mark.disruptive
def test_start_now_runs_every_enabled_camera_with_the_pipeline_the_file_selects(dlsps, manager_started, cameras_running):
    for plan in manager_started:
        info = dlsps.instance(cameras_running[plan.rtsp_path]["id"])
        assert info["request"]["pipeline"]["version"] == plan.pipeline, plan.camera_id
        for key, value in plan.request["parameters"].items():
            assert info["request"]["parameters"].get(key) == value, f"{plan.camera_id}.{key}"


@pytest.mark.disruptive
def test_cameras_status_reports_every_camera_as_matching(dlsps, manager_started, cameras_running, cameras_file):
    def matching():
        out = _manager("--status", "--config", cameras_file)
        text = out.stdout + out.stderr
        return text if out.returncode == 0 and "not running" not in text and "NO: restart" not in text else None

    text = stack.wait_for(matching, 60, 5)
    assert text, _manager("--status", "--config", cameras_file).stdout
    for plan in manager_started:
        assert plan.camera_id in text


@pytest.mark.disruptive
def test_a_second_manager_is_refused_and_the_running_streams_stay(dlsps, manager_started, cameras_running, cameras_file):
    """configure-cameras guide: a second manager is refused while one runs (it would abort the running cameras)."""
    ids = {p.rtsp_path: cameras_running[p.rtsp_path]["id"] for p in manager_started}
    try:
        second = _manager("--start-now", "--config", cameras_file, timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail("the second manager was not refused: it was still running after 60 s")
    assert second.returncode == 3, f"the second manager was not refused (exit {second.returncode}):\n{second.stdout}{second.stderr}"
    assert "Another pipeline manager is running" in second.stdout
    stopped = stack.wait_for(lambda: {p: dlsps.state(i).get("state") for p, i in ids.items() if dlsps.state(i).get("state") != "RUNNING"}, 10, 2)
    assert not stopped, f"streams left RUNNING after the refused start: {stopped}"


@pytest.mark.disruptive
def test_stopping_the_manager_stops_the_cameras(dlsps, manager_started, cameras_running):
    stack.docker_exec(stack.DLSPS_CONTAINER, "pkill", "-TERM", "-f", "pipeline_manager.py")
    gone = stack.wait_for(lambda: not [p for p in manager_started if p.rtsp_path in _paths_running(dlsps)], 180, 3)
    assert gone, "cameras were still running 180 s after the manager got SIGTERM"
    assert stack.wait_for(lambda: not _manager_alive(), 60, 2), "the manager did not exit after stopping its cameras"


def test_status_with_nothing_running_lists_the_cameras_as_not_running(dlsps, cameras_file):
    if set(_paths_running(dlsps)) & {p.rtsp_path for p in _plans(cameras_file)}:
        pytest.skip("cameras of the file are streaming")
    out = _manager("--status", "--config", cameras_file)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "not running" in out.stdout + out.stderr


def test_the_manager_reports_a_missing_config_file(dlsps):
    out = _manager("--status", "--config", "/nonexistent.yaml", timeout=60)
    assert out.returncode != 0
    assert "cannot read /nonexistent.yaml" in out.stdout + out.stderr and "Traceback" not in out.stdout + out.stderr


def test_the_manager_refuses_to_start_with_a_file_that_cannot_be_used(dlsps, scratch_file):
    """configure-cameras guide: a manager started with a file that cannot be used refuses to start and says so."""
    if _manager_alive():
        pytest.skip("a pipeline manager already runs (a second one is refused before the file is read)")
    path = scratch_file("version: 1\ncameras:\n  - id: Bad-Id\n    video: clip.mov\n")
    before = {s["id"] for s in dlsps.status()}
    out = _manager("--start-now", "--config", path, timeout=60)
    assert out.returncode == 2, out.stdout + out.stderr
    assert "No usable camera configuration" in out.stdout and "cameras.0.id" in out.stdout, out.stdout
    assert {s["id"] for s in dlsps.status()} == before


def test_check_cameras_validates_the_file_inside_the_container(dlsps, cameras_file):
    out = stack.docker_exec(stack.DLSPS_CONTAINER, "python3", CAMERA_CONFIG, "check", cameras_file, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "valid," in out.stdout and "Traceback" not in out.stdout + out.stderr


@pytest.mark.parametrize(
    "camera,problem",
    [
        ({"id": "front", "overlays": False}, "cameras.0.overlays"),
        ({"id": "front", "captioning": {"enabled": True, "device": "npu"}}, "cameras.0.captioning.device"),
        ({"id": "front", "video": "my/clip.avi"}, "cameras.0.video"),
        ({"id": "front", "video": "uav_test_not_there.avi"}, "video not found"),
        ({"id": "front", "detection": {"device": "cpu", "model": "uav-test/none.xml"}}, "detection model not found"),
    ],
    ids=["misspelled-key", "vlm-on-npu", "video-in-a-folder", "missing-video", "missing-model"],
)
def test_make_check_cameras_names_each_documented_problem(dlsps, scratch_file, camera, problem):
    """configure-cameras guide, 'When something is wrong': `make check-cameras CAMERAS=<file>` explains the problem."""
    path = scratch_file({"version": 1, "cameras": [camera]})
    out = stack.run("make", "-s", "-C", str(repo.VA), "check-cameras", f"CAMERAS={path}", timeout=90)
    assert out.returncode != 0, out.stdout
    assert "NOT valid" in out.stderr and problem in out.stderr, out.stdout + out.stderr


def test_a_live_camera_that_is_not_plugged_in_is_left_out_with_a_warning(dlsps, scratch_file):
    """configure-cameras guide: a camera that is not plugged in is left out with a warning, and the other cameras still start."""
    path = scratch_file(
        {"version": 1, "cameras": [{"id": "front", "detection": {"device": "cpu"}}, {"id": "usb", "device": "/dev/video63", "detection": {"device": "npu"}}]}
    )
    out = stack.docker_exec(stack.DLSPS_CONTAINER, "python3", CAMERA_CONFIG, "check", path, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "1 camera(s) enabled" in out.stdout and "front" in out.stdout
    assert "WARNING cameras[usb]" in out.stderr and "left out" in out.stderr, out.stderr
