#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Launcher for the Scenescape Handheld web viewer.
# Sources ROS 2 and the project venv, then starts the Qt/WebEngine host.

set -e

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_FILE="/tmp/scenescape-handheld.log"

exec > >(tee -a "${LOG_FILE}") 2>&1
echo "=== $(date) launching Scenescape Handheld ==="
echo "WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-} DISPLAY=${DISPLAY:-} XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-}"

# ── ROS 2 ─────────────────────────────────────────────────────────────────────
# shellcheck source=scripts/ros-distro.sh
source "${REPO_DIR}/scripts/ros-distro.sh"
if [[ -r /etc/os-release ]]; then
  . /etc/os-release
fi
ROS_DISTRO="$(scenescape_ros_distro "${ID:-}" "${VERSION_ID:-}")" || ROS_DISTRO="jazzy"
if [[ -f "/opt/ros/${ROS_DISTRO}/setup.bash" ]]; then
  # shellcheck disable=SC1090
  source "/opt/ros/${ROS_DISTRO}/setup.bash"
else
  echo "WARNING: ROS 2 ${ROS_DISTRO} not found — ROS features will be disabled" >&2
fi

# ── Python venv ───────────────────────────────────────────────────────────────
VENV="${REPO_DIR}/.venv"
if [[ -f "${VENV}/bin/activate" ]]; then
  source "${VENV}/bin/activate"
else
  echo "ERROR: venv not found at ${VENV}" >&2
  echo "Run:  python3 -m venv --system-site-packages ${VENV} && ${VENV}/bin/pip install -r ${REPO_DIR}/requirements.txt" >&2
  exit 1
fi

# ── Qt platform ───────────────────────────────────────────────────────────────
if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
  export QT_QPA_PLATFORM=wayland
elif [[ -n "${DISPLAY:-}" ]]; then
  export QT_QPA_PLATFORM=xcb
fi

# Chromium text-input on Wayland (GNOME OSK / ibus). Exclusive fullscreen hides
# the OSK behind the window — the app leaves fullscreen only while edit forms
# are open (see ensure_osk_visible / restore_fullscreen_after_osk).
# See: Wayland layer-shell order (fullscreen above TOP OSK).
if [[ -z "${QTWEBENGINE_CHROMIUM_FLAGS:-}" ]]; then
  export QTWEBENGINE_CHROMIUM_FLAGS="--enable-wayland-ime --ozone-platform-hint=auto"
elif [[ "${QTWEBENGINE_CHROMIUM_FLAGS}" != *"--enable-wayland-ime"* ]]; then
  export QTWEBENGINE_CHROMIUM_FLAGS="${QTWEBENGINE_CHROMIUM_FLAGS} --enable-wayland-ime"
fi
# Prefer the session IM (ibus on Ubuntu GNOME). Avoid qtvirtualkeyboard on Wayland.
if [[ -z "${QT_IM_MODULE:-}" ]]; then
  export QT_IM_MODULE=ibus
fi

# ── Launch ────────────────────────────────────────────────────────────────────
cd "${REPO_DIR}"

if [[ ! -f "${REPO_DIR}/handheld/__init__.py" ]]; then
  echo "ERROR: could not locate handheld Python package under ${REPO_DIR}" >&2
  exit 1
fi

export PYTHONPATH="${REPO_DIR}${PYTHONPATH:+:${PYTHONPATH}}"

# If the RealSense IMU sysfs control files are not writable, disable IMU
# streams so color/depth still come up instead of aborting device setup.
# librealsense writes both the scan-element enables and the sampling_frequency
# during init; any of them being read-only aborts the whole camera bring-up.
if [[ -z "${SCENESCAPE_ENABLE_IMU:-}" ]]; then
  imu_blocked=0
  while IFS= read -r probe; do
    if [[ -e "${probe}" && ! -w "${probe}" ]]; then
      imu_blocked=1
      break
    fi
  done < <(find /sys/devices \
    \( -path '*8086:0B5C*/HID-SENSOR-*/iio:device*/scan_elements/in_*_en' \
    -o -path '*8086:0B5C*/HID-SENSOR-*/iio:device*/in_*_sampling_frequency' \
    -o -path '*8086:0B5C*/HID-SENSOR-*/iio:device*/buffer/enable' \) 2>/dev/null)
  if [[ ${imu_blocked} -eq 1 ]]; then
    export SCENESCAPE_ENABLE_IMU=0
    echo "WARNING: RealSense IMU sysfs controls are not writable; launching with SCENESCAPE_ENABLE_IMU=0"
  fi
fi

exec python3 -m handheld.main "$@"
