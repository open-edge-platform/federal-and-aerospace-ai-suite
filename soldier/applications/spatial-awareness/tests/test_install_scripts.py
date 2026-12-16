# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import os
from pathlib import Path
import re
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.sh"
LAUNCHER = ROOT / "scripts/launch-app.sh"
ROS_DISTRO_HELPER = ROOT / "scripts/ros-distro.sh"


@pytest.mark.parametrize("script", [INSTALLER, LAUNCHER, ROS_DISTRO_HELPER])
def test_shell_syntax(script):
  subprocess.run(["bash", "-n", str(script)], check=True)


@pytest.mark.parametrize(
  "os_id,version,expected",
  [
    ("ubuntu", "24.04", "jazzy"),
    ("ubuntu", "26.04", "lyrical"),
    ("ubuntu", "22.04", "jazzy"),
    ("debian", "26.04", "jazzy"),
  ],
)
def test_installer_selects_ros_packages(os_id, version, expected):
  text = INSTALLER.read_text()
  selection = text.split("# shellcheck source=scripts/ros-distro.sh", 1)[1]
  selection = selection.split("if [[ ${EUID}", 1)[0]
  packages = text.split("ROS_PACKAGES=(", 1)[1].split("\n)", 1)[0]
  result = subprocess.run(
    ["bash", "-c", (
      "set -euo pipefail\n"
      + selection
      + "\nROS_PACKAGES=(" + packages + "\n)\n"
      + 'printf "%s\\n" "$ROS_DISTRO" "${ROS_PACKAGES[@]}"\n'
    )],
    env={
      **os.environ,
      "REPO_DIR": str(ROOT),
      "ID": os_id,
      "VERSION_ID": version,
      "ROS_DISTRO": "stale",
    },
    text=True,
    capture_output=True,
    check=True,
  )
  lines = result.stdout.splitlines()
  assert lines[-6:] == [
    expected,
    f"ros-{expected}-desktop",
    f"ros-{expected}-realsense2-camera",
    f"ros-{expected}-rosbridge-server",
    f"ros-{expected}-rtabmap-ros",
    f"ros-{expected}-web-video-server",
  ]
  assert ("WARNING:" in result.stdout) == ((os_id, version) not in {
    ("ubuntu", "24.04"),
    ("ubuntu", "26.04"),
  })

@pytest.mark.parametrize("version,expected", [("24.04", "jazzy"), ("26.04", "lyrical")])
def test_launcher_selects_matching_ros_setup(tmp_path, version, expected):
  os_release = tmp_path / "os-release"
  os_release.write_text(f"ID=ubuntu\nVERSION_ID={version}\n")
  for distro in ("jazzy", "lyrical"):
    setup = tmp_path / "ros" / distro / "setup.bash"
    setup.parent.mkdir(parents=True)
    setup.write_text(f'echo "sourced {distro}"\n')

  launcher = LAUNCHER.read_text().split("# shellcheck source=scripts/ros-distro.sh", 1)[1]
  launcher = launcher.split("# ── Python venv", 1)[0]
  env = {**os.environ, "REPO_DIR": str(ROOT)}
  env.pop("ROS_DISTRO", None)
  launcher = launcher.replace("/etc/os-release", str(os_release))
  launcher = launcher.replace("/opt/ros", str(tmp_path / "ros"))
  result = subprocess.run(
    ["bash", "-c", "set -euo pipefail\n" + launcher],
    env=env,
    text=True,
    capture_output=True,
    check=True,
  )
  assert result.stdout.splitlines() == [f"sourced {expected}"]


def test_opengl_dependencies_are_vendor_neutral():
  text = INSTALLER.read_text()
  assert not re.search(r"^\s+libgl1-mesa-dev$", text, re.MULTILINE)


def test_installer_preserves_installed_apt_packages():
  commands = [
    line for line in INSTALLER.read_text().splitlines()
    if "apt-get install " in line
  ]
  assert len(commands) == 2
  assert all("--no-upgrade" in command for command in commands)


@pytest.mark.parametrize("existing_settings", [False, True])
def test_configuration_step_does_not_collect_or_write_credentials(tmp_path, existing_settings):
  settings = tmp_path / "app_settings.json"
  original = '{"username": "legacy-user", "password": "legacy-password"}\n'
  if existing_settings:
    settings.write_text(original)
  text = INSTALLER.read_text()
  step = text.split('echo "[8/9]', 1)[1].split("# ── rosbridge", 1)[0]
  assert not re.search(r"\bread\b", step)
  assert "SCENESCAPE_USERNAME" not in text
  assert "SCENESCAPE_PASSWORD" not in text
  result = subprocess.run(
    ["bash", "-c", 'set -euo pipefail\necho "[8/9]' + step],
    env={**os.environ, "DATA_ROOT": str(tmp_path)},
    stdin=subprocess.DEVNULL,
    text=True,
    capture_output=True,
    check=True,
  )
  assert "Scenes gallery" in result.stdout
  if existing_settings:
    assert settings.read_text() == original
  else:
    assert not settings.exists()
  assert not (tmp_path / "scene_library.json").exists()
