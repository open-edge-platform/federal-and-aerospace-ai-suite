# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The Makefiles parse, document their targets, and call the manager the way the guides say."""

import re
import shutil
import subprocess

import pytest

from lib import repo

pytestmark = pytest.mark.skipif(not shutil.which("make"), reason="make not installed")

# Targets every guide relies on, per component.
MAIN_TARGETS = {
    "va": ["help", "init", "model", "vlm-model", "pymav-up", "pymav-down", "pymav-build", "start-rtsp", "check-cameras", "cameras-status", "build"],
    "gs": ["help", "init", "build", "up", "down", "up-vss", "down-vss", "clean-vss-index", "delete-vss-volumes", "logs"],
}
# Targets whose recipe `make -n` can expand without side effects, with the variables a user passes.
DRY_RUN = {
    "va": (
        ["pymav-up", "pymav-down", "pymav-build", "start-rtsp", "check-cameras", "cameras-status", "model", "vlm-model", "init", "build"],
        ["ACCEPT_LICENSE=y"],
    ),
    "gs": (["up", "down", "up-vss", "build", "logs", "down-vss"], []),
}
CAMERAS = "/home/pipeline-server/configs/x.yaml"


def _make(component, *args, timeout=60):
    return subprocess.run(["make", "-C", str(repo.COMPONENTS[component]), *args], capture_output=True, text=True, timeout=timeout)


def _dry_run(target, *variables):
    return _make("va", "-n", target, *variables).stdout


@pytest.mark.parametrize("component", MAIN_TARGETS)
def test_the_targets_the_guides_use_exist(component):
    have = repo.makefile_targets(repo.COMPONENTS[component] / "Makefile")
    missing = [t for t in MAIN_TARGETS[component] if t not in have]
    assert not missing, f"{component}: {missing}"


@pytest.mark.parametrize("component", MAIN_TARGETS)
def test_make_help_lists_every_documented_target(component):
    result = _make(component, "help")
    assert result.returncode == 0, result.stderr[:300]
    documented = repo.makefile_help_targets(repo.COMPONENTS[component] / "Makefile")
    assert set(MAIN_TARGETS[component]) <= documented, "a main target has no `## description`"
    listed = set(re.findall(r"^\s*(?:\x1b\[[0-9;]*m)?([A-Za-z0-9_-]+)", result.stdout, re.M))
    missing = [t for t in documented if not t.startswith("_") and t not in listed]
    assert not missing, f"`make help` does not list {missing}"


@pytest.mark.parametrize("component,target", [(c, t) for c, (targets, _) in DRY_RUN.items() for t in targets])
def test_target_expands_in_a_dry_run(component, target):
    """`make -n` parses the Makefile and expands every variable without touching Docker or the network."""
    result = _make(component, "-n", target, *DRY_RUN[component][1])
    assert result.returncode == 0, result.stderr[:400]


def test_start_rtsp_runs_the_manager_inside_the_pipeline_server_and_forwards_CAMERAS():
    plain, custom = _dry_run("start-rtsp"), _dry_run("start-rtsp", f"CAMERAS={CAMERAS}")
    assert "docker exec" in plain and "uav-va-dlstreamer-pipeline-server" in plain
    assert "/home/pipeline-server/scripts/pipeline_manager.py" in plain and "--config" not in plain
    assert f"--config {CAMERAS}" in custom


def test_check_cameras_and_cameras_status_call_the_documented_tools():
    assert f"camera_config.py check {CAMERAS}" in _dry_run("check-cameras", f"CAMERAS={CAMERAS}")
    assert "pipeline_manager.py --status" in _dry_run("cameras-status")


@pytest.mark.parametrize("target", ["pymav-up", "uavsdk-up"])
def test_the_up_targets_create_the_detection_log_folder_writable_for_the_pipeline_server(target):
    """The pipeline server runs as uid 1999; on a fresh clone only resources/logs/ is writable for it (view-detection-logs guide)."""
    assert "mkdir -p resources/logs && chmod 1777 resources/logs" in _dry_run(target, "ACCEPT_LICENSE=y")


def test_pymav_up_builds_only_when_images_are_missing_and_never_forces_a_pull():
    """Offline demos: `make pymav-up` must not contact a registry once the images exist."""
    makefile = repo.text(repo.VA / "Makefile")
    recipe = makefile[makefile.index("pymav-up:") : makefile.index("pymav-down:")]
    assert "docker image inspect" in recipe and "up -d --no-build" in recipe
    compose = repo.text(repo.VA / "docker-compose-pymavlink.yml")
    assert "pull_policy: build" not in compose and "pull_policy: always" not in compose


@pytest.mark.parametrize("flag", ["--config", "--start-now", "--status"])
def test_the_manager_has_the_flags_the_makefile_and_guides_use(flag):
    assert f'"{flag}"' in repo.text(repo.VA / "scripts/mavlink_pipeline_manager.py")


@pytest.mark.parametrize("var", ["HOST_IP", "GPU_DEVICE", "GPU_RENDER_DEVICE"])
def test_make_init_writes_the_variable_into_a_key_of_env_example(var):
    """`make init` sets HOST_IP and the device paths by replacing their line of .env, so the key must exist in .env.example."""
    assert var in repo.env_example(repo.VA), f"{var} missing from .env.example, so `make init` cannot set it"
    assert f"^{var}=" in repo.text(repo.VA / "Makefile"), f"`make init` does not write {var}"
