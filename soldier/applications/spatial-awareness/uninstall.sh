#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Cleanly remove everything install.sh created so the install can be re-tested.
# By default this keeps user data (config, logs, models). Use --purge to also
# remove ~/.local/share/scenescape-handheld.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="${SCRIPT_DIR}"
VENV_DIR="${REPO_DIR}/.venv"
DESKTOP_NAME="scenescape-handheld.desktop"
ICON_NAME="scenescape-handheld"
DATA_ROOT="${HOME}/.local/share/scenescape-handheld"

PURGE=0
for arg in "$@"; do
  case "${arg}" in
  --purge) PURGE=1 ;;
  -h | --help)
    echo "Usage: ./uninstall.sh [--purge]"
    echo "  --purge  also remove user data (${DATA_ROOT})"
    exit 0
    ;;
  *)
    echo "Unknown option: ${arg}"
    exit 1
    ;;
  esac
done

if [[ ${EUID} -eq 0 ]]; then
  SUDO=""
else
  SUDO="sudo"
fi

runtime_patterns=(
  "handheld.main"
  "camera.launch.py"
  "slam.launch.py"
  "realsense2_camera_node"
  "rgbd_odometry"
  "rtabmap"
  "web_video_server"
  "rosbridge_websocket"
  "rosapi_node"
)

runtime_pids() {
  local pattern pid
  for pattern in "${runtime_patterns[@]}"; do
    pgrep -f "${pattern}" 2>/dev/null || true
  done | sort -nu | while IFS= read -r pid; do
    [[ -n "${pid}" && "${pid}" != "$$" && "${pid}" != "$PPID" ]] && echo "${pid}"
  done
}

stop_runtime_processes() {
  local signal="$1"
  local pid pgid
  while IFS= read -r pid; do
    [[ -n "${pid}" ]] || continue
    if [[ "${signal}" == "TERM" ]]; then
      kill -TERM "${pid}" 2>/dev/null || true
    else
      kill -KILL "${pid}" 2>/dev/null || true
    fi
    pgid="$(ps -o pgid= -p "${pid}" 2>/dev/null | tr -d ' ')"
    if [[ -n "${pgid}" && "${pgid}" != "$$" && "${pgid}" != "1" ]]; then
      kill -"${signal}" -- "-${pgid}" 2>/dev/null || true
    fi
  done < <(runtime_pids)
}

cleanup_ports() {
  local port pid
  for port in 11314 11315 9090; do
    for _ in 1 2 3 4 5; do
      if command -v fuser >/dev/null 2>&1; then
        fuser -k -TERM "${port}/tcp" 2>/dev/null || true
      fi
      if command -v lsof >/dev/null 2>&1; then
        while IFS= read -r pid; do
          [[ -n "${pid}" ]] && kill -TERM "${pid}" 2>/dev/null || true
        done < <(lsof -tiTCP:"${port}" -sTCP:LISTEN 2>/dev/null || true)
      fi
      if ! ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE ":${port}$"; then
        break
      fi
      sleep 1
    done
  done
}

echo "[1/6] Stopping handheld runtime processes"
# Stop the application first so it cannot restart children while cleanup runs.
stop_runtime_processes TERM
for _ in 1 2 3 4 5; do
  if [[ -z "$(runtime_pids)" ]]; then
    break
  fi
  sleep 1
  stop_runtime_processes TERM
done
if [[ -n "$(runtime_pids)" ]]; then
  echo "Runtime processes did not exit after SIGTERM; escalating to SIGKILL."
  stop_runtime_processes KILL
  for _ in 1 2 3; do
    [[ -z "$(runtime_pids)" ]] && break
    sleep 1
    stop_runtime_processes KILL
  done
fi
cleanup_ports
for pattern in "${runtime_patterns[@]}"; do
  pkill -KILL -f "${pattern}" 2>/dev/null || true
done
rm -f /dev/shm/fastrtps_* /dev/shm/fast_rtps_*
if [[ -n "$(runtime_pids)" ]]; then
  echo "ERROR: runtime processes are still present after cleanup:" >&2
  runtime_pids >&2
  exit 1
fi

echo "[2/6] Removing desktop launcher and icon"
rm -f "${HOME}/.local/share/applications/${DESKTOP_NAME}"
DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "${HOME}/Desktop")"
rm -f "${DESKTOP_DIR}/${DESKTOP_NAME}"
rm -f "${HOME}/.local/share/icons/hicolor/scalable/apps/${ICON_NAME}.svg"
for size in 1024 512 256 128 64 48 32; do
  rm -f "${HOME}/.local/share/icons/hicolor/${size}x${size}/apps/${ICON_NAME}.png"
done
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
elif command -v update-icon-caches >/dev/null 2>&1; then
  update-icon-caches "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${HOME}/.local/share/applications" >/dev/null 2>&1 || true
fi

echo "[3/6] Removing RealSense udev rules, helper and UDP buffer setting"
${SUDO} rm -f /etc/udev/rules.d/99-scenescape-realsense.rules
${SUDO} rm -f /usr/local/sbin/scenescape-fix-realsense-perms.sh
if command -v udevadm >/dev/null 2>&1; then
  ${SUDO} udevadm control --reload-rules || true
  ${SUDO} udevadm trigger || true
fi
UDP_CONF="/etc/sysctl.d/99-scenescape-udp-rmem.conf"
if [[ -f "${UDP_CONF}" ]]; then
  ${SUDO} rm -f "${UDP_CONF}"
  # Leave the live value unchanged; reboot will restore the host's sysctl settings.
fi

echo "[4/6] Restoring iio-sensor-proxy"
if systemctl list-unit-files iio-sensor-proxy.service >/dev/null 2>&1; then
  ${SUDO} systemctl unmask iio-sensor-proxy.service >/dev/null 2>&1 || true
fi

echo "[5/6] Removing Python virtual environment"
rm -rf "${VENV_DIR}"

echo "[6/6] Cleaning generated config"
echo "App Settings are stored under ${DATA_ROOT}; use --purge to remove them."

if [[ ${PURGE} -eq 1 ]]; then
  echo "--purge: removing user data at ${DATA_ROOT}"
  rm -rf "${DATA_ROOT}"
fi

echo
echo "Uninstall complete."
echo "Left in place (harmless for re-install): apt packages (ROS 2, libs) and"
echo "group membership (video/plugdev/input)."
echo "Re-run ${REPO_DIR}/install.sh to reinstall."
