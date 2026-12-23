# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""LM-01..: the pipeline manager in the running container starts what configs/cameras-pymavlink.yaml asks for.

Disruptive: `--start-now` starts the real camera pipelines (the streams uav-front-camera ... of the file) and the
test stops them again. Run on a stack with nothing streaming: UAV_TESTS_DISRUPTIVE=1 make test-live
"""
import glob
import time

import pytest

from lib import repo, stack, va

pytestmark = [pytest.mark.needs_docker]
CAMERAS_FILE = repo.VA / "configs/cameras-pymavlink.yaml"
MANAGER = "/home/pipeline-server/scripts/pipeline_manager.py"


def _plans():
    cc = va.camera_config()
    return cc.build_plan(cc.load_config(str(CAMERAS_FILE)), check_files=False)


def _paths_running(dlsps):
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
    return found if all(p.rtsp_path in found for p in plans) else None


def _stop_everything(dlsps):
    stack.docker_exec(stack.DLSPS_CONTAINER, "pkill", "-f", "pipeline_manager.py")
    # the manager stops its cameras before it exits and holds the single-instance lock until then
    stack.wait_for(lambda: stack.docker_exec(stack.DLSPS_CONTAINER, "pgrep", "-f", "pipeline_manager.py").returncode != 0 or None, 60, 2)
    for inst in dlsps.status():
        if inst.get("state") in ("RUNNING", "QUEUED", "STARTING"):
            dlsps.stop(inst["id"])
    stack.wait_for(lambda: not [s for s in dlsps.status() if s["state"] in ("RUNNING", "QUEUED", "STARTING")], 60, 2)


@pytest.fixture
def manager_started(dlsps):
    plans = _plans()
    needs = {p.pipeline for p in plans}
    if any("_npu" in n for n in needs) and not glob.glob("/dev/accel/accel*"):
        pytest.skip("the camera file asks for an NPU that this host does not have")
    if any(n.endswith("_gpu") or "_gpu" in n for n in needs) and not glob.glob("/dev/dri/renderD*"):
        pytest.skip("the camera file asks for a GPU that this host does not have")
    busy = [p.rtsp_path for p in plans if p.rtsp_path in _paths_running(dlsps)]
    if busy:
        pytest.skip(f"streams already running: {busy} (stop them first)")
    stack.docker("exec", "-d", stack.DLSPS_CONTAINER, "python3", MANAGER, "--start-now")
    yield plans
    _stop_everything(dlsps)


@pytest.mark.disruptive
def test_start_now_runs_every_enabled_camera_with_the_pipeline_the_file_selects(dlsps, manager_started):
    plans = manager_started
    assert plans, "the camera file enables no camera"
    running = stack.wait_for(lambda: _all_running(dlsps, plans), 100, 3)
    assert running, f"not all started: {sorted(_paths_running(dlsps))} of {[p.rtsp_path for p in plans]}"
    for plan in plans:
        info = dlsps.instance(running[plan.rtsp_path]["id"])
        assert info["request"]["pipeline"]["version"] == plan.pipeline, plan.camera_id
        for key, value in plan.request["parameters"].items():
            assert info["request"]["parameters"].get(key) == value, f"{plan.camera_id}.{key}"


@pytest.mark.disruptive
def test_cameras_status_reports_every_camera_as_matching(dlsps, manager_started):
    plans = manager_started
    stack.wait_for(lambda: _all_running(dlsps, plans), 100, 3)
    time.sleep(5)
    out = stack.docker_exec(stack.DLSPS_CONTAINER, "python3", MANAGER, "--status", timeout=90)
    assert out.returncode == 0, out.stdout + out.stderr
    text = out.stdout + out.stderr
    assert "not running" not in text and "NO: restart" not in text, text
    for plan in plans:
        assert plan.camera_id in text


@pytest.mark.disruptive
def test_a_second_start_now_does_not_break_the_running_streams(dlsps, manager_started):
    plans = manager_started
    first = stack.wait_for(lambda: _all_running(dlsps, plans), 100, 3)
    assert first
    ids = {p.rtsp_path: first[p.rtsp_path]["id"] for p in plans}
    stack.docker("exec", "-d", stack.DLSPS_CONTAINER, "python3", MANAGER, "--start-now")
    time.sleep(30)
    for path, instance in ids.items():
        assert dlsps.state(instance).get("state") == "RUNNING", f"{path} was stopped by the second manager"


@pytest.mark.disruptive
def test_stopping_the_manager_stops_the_cameras(dlsps, manager_started):
    plans = manager_started
    assert stack.wait_for(lambda: _all_running(dlsps, plans), 100, 3)
    stack.docker_exec(stack.DLSPS_CONTAINER, "pkill", "-TERM", "-f", "pipeline_manager.py")
    gone = stack.wait_for(lambda: not [p for p in plans if p.rtsp_path in _paths_running(dlsps)], 90, 3)
    assert gone, "cameras were still running 90 s after the manager got SIGTERM"


def test_status_with_nothing_running_lists_the_cameras_as_not_running(dlsps):
    if _paths_running(dlsps):
        pytest.skip("something is streaming")
    out = stack.docker_exec(stack.DLSPS_CONTAINER, "python3", MANAGER, "--status", timeout=90)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "not running" in out.stdout + out.stderr


def test_the_manager_rejects_a_config_file_with_an_error(dlsps):
    out = stack.docker_exec(stack.DLSPS_CONTAINER, "python3", MANAGER, "--status", "--config", "/nonexistent.yaml", timeout=60)
    assert out.returncode != 0
    assert "Traceback" not in out.stdout + out.stderr


def test_check_cameras_validates_the_file_inside_the_container(dlsps):
    out = stack.docker_exec(stack.DLSPS_CONTAINER, "python3", "/home/pipeline-server/scripts/camera_config.py", "check", timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "Traceback" not in out.stdout + out.stderr
