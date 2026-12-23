# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""ST-08: the Makefiles parse, document their targets, and call the manager the way the guides say (P9)."""
import re
import shutil
import subprocess

import pytest

from lib import repo

pytestmark = pytest.mark.skipif(not shutil.which("make"), reason="make not installed")

# Targets every guide relies on, per component.
MAIN_TARGETS = {
    "va": ["help", "init", "model", "vlm-model", "pymav-up", "pymav-down", "pymav-build",
           "start-rtsp", "check-cameras", "cameras-status", "build"],
    "gs": ["help", "init", "build", "up", "down", "up-vss", "down-vss", "clean-vss-index", "delete-vss-volumes", "logs"],
}


def _make(component, *args, timeout=60):
    return subprocess.run(["make", "-C", str(repo.COMPONENTS[component]), *args], capture_output=True, text=True,
                          timeout=timeout)


@pytest.mark.parametrize("component", MAIN_TARGETS)
def test_the_targets_the_guides_use_exist(component):
    have = repo.makefile_targets(repo.COMPONENTS[component] / "Makefile")
    missing = [t for t in MAIN_TARGETS[component] if t not in have]
    assert not missing, f"{component}: {missing}"


@pytest.mark.parametrize("component", MAIN_TARGETS)
def test_make_help_lists_the_documented_targets(component):
    result = _make(component, "help")
    assert result.returncode == 0, result.stderr[:300]
    documented = repo.makefile_help_targets(repo.COMPONENTS[component] / "Makefile")
    listed = set(re.findall(r"^\s*(?:\x1b\[[0-9;]*m)?([A-Za-z0-9_-]+)", result.stdout, re.M))
    missing = [t for t in documented if not t.startswith("_") and t not in listed]
    assert not missing, f"`make help` does not list {missing}"


VA_DRY = ["pymav-up", "pymav-down", "pymav-build", "start-rtsp", "check-cameras",
          "cameras-status", "model", "vlm-model", "init", "build"]


@pytest.mark.parametrize("target", VA_DRY)
def test_va_targets_dry_run(target):
    """`make -n` parses the Makefile and expands every variable without touching Docker or the network."""
    result = _make("va", "-n", target, "ACCEPT_LICENSE=y")
    assert result.returncode == 0, result.stderr[:400]


@pytest.mark.parametrize("target", ["up", "down", "up-vss", "build", "logs", "down-vss"])
def test_gs_targets_dry_run(target):
    result = _make("gs", "-n", target)
    assert result.returncode == 0, result.stderr[:400]


def test_start_rtsp_runs_the_manager_inside_the_pipeline_server_and_forwards_CAMERAS():
    plain = _make("va", "-n", "start-rtsp").stdout
    custom = _make("va", "-n", "start-rtsp", "CAMERAS=/home/pipeline-server/configs/x.yaml").stdout
    assert "docker exec" in plain and "uav-va-dlstreamer-pipeline-server" in plain
    assert "/home/pipeline-server/scripts/pipeline_manager.py" in plain and "--config" not in plain
    assert "--config /home/pipeline-server/configs/x.yaml" in custom


def test_check_and_status_targets_call_the_documented_tools():
    check = _make("va", "-n", "check-cameras", "CAMERAS=/home/pipeline-server/configs/x.yaml").stdout
    status = _make("va", "-n", "cameras-status").stdout
    assert "camera_config.py check /home/pipeline-server/configs/x.yaml" in check
    assert "pipeline_manager.py --status" in status


def test_pymav_up_builds_only_when_images_are_missing_and_never_forces_a_pull():
    """Offline demos: `make pymav-up` must not contact a registry once the images exist."""
    text = (repo.VA / "Makefile").read_text(encoding="utf-8")
    body = text[text.index("pymav-up:"):text.index("pymav-down:")]
    assert "docker image inspect" in body and "up -d --no-build" in body
    compose = (repo.VA / "docker-compose-pymavlink.yml").read_text(encoding="utf-8")
    assert "pull_policy: build" not in compose and "pull_policy: always" not in compose


def test_the_manager_flags_the_makefile_and_guides_rely_on_exist():
    manager = (repo.VA / "scripts/mavlink_pipeline_manager.py").read_text(encoding="utf-8")
    for flag in ("--config", "--start-now", "--status"):
        assert f'"{flag}"' in manager, flag


def test_make_init_targets_write_every_variable_the_compose_files_need():
    """`make init` sets HOST_IP and the device paths; each must exist as a key in .env.example to be replaced."""
    text = (repo.VA / "Makefile").read_text(encoding="utf-8")
    keys = repo.env_keys(repo.VA / ".env.example")
    for var in ("HOST_IP", "GPU_DEVICE", "GPU_RENDER_DEVICE"):
        assert var in keys, f"{var} missing from .env.example, so `make init` cannot set it"
        assert f"^{var}=" in text, f"`make init` does not write {var}"
