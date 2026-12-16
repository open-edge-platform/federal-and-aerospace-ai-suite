#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="${SCRIPT_DIR}"
VENV_DIR="${REPO_DIR}/.venv"
DESKTOP_NAME="scenescape-handheld.desktop"
ICON_NAME="scenescape-handheld"
DATA_ROOT="${HOME}/.local/share/scenescape-handheld"
MODEL_DIR="${DATA_ROOT}/models"
PYTHON_BIN="python3"
PY_MM="$(${PYTHON_BIN} -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
TARGET_USER="${SUDO_USER:-${USER}}"

if [[ ! -f "${REPO_DIR}/scripts/launch-app.sh" ]]; then
  echo "ERROR: installer must be run from the scenescape-handheld repository root"
  exit 1
fi

if [[ -r /etc/os-release ]]; then
  . /etc/os-release
else
  echo "ERROR: cannot detect operating system"
  exit 1
fi

if [[ "${ID:-}" != "ubuntu" || "${VERSION_ID:-}" != "24.04" ]]; then
  echo "WARNING: this installer is tested on Ubuntu 24.04 and Ubuntu 26.04"
  echo "Detected: ${PRETTY_NAME:-unknown}"
  echo "Continuing anyway..."
fi

# shellcheck source=scripts/ros-distro.sh
source "${REPO_DIR}/scripts/ros-distro.sh"
if ! ROS_DISTRO="$(scenescape_ros_distro "${ID:-}" "${VERSION_ID:-}")"; then
  echo "WARNING: cannot determine ROS distribution for ${ID:-} ${VERSION_ID:-}"
  echo "Falling back to ROS 2 Jazzy..."
  ROS_DISTRO="jazzy"
fi
export ROS_DISTRO

if [[ ${EUID} -eq 0 ]]; then
  SUDO=""
else
  SUDO="sudo"
fi

APT_COMMON_PACKAGES=(
  ca-certificates
  curl
  ffmpeg
  gpg
  lsof
  python3
  python3-pip
  python3-venv
  usbutils
  v4l-utils
  xdg-utils
)

APT_RUNTIME_LIBS=(
  libasound2t64
  libdbus-1-3
  libegl1
  libgl1
  libglib2.0-0
  libgomp1
  libnss3
  libx11-xcb1
  libxcb-cursor0
  libxcb-icccm4
  libxcb-image0
  libxcb-keysyms1
  libxcb-render-util0
  libxcb-xfixes0
  libxcb-xinerama0
  libxcb-xinput0
  libxcomposite1
  libxdamage1
  libxkbcommon-x11-0
  libxrandr2
)

ROS_PACKAGES=(
  "ros-${ROS_DISTRO}-desktop"
  "ros-${ROS_DISTRO}-realsense2-camera"
  "ros-${ROS_DISTRO}-rosbridge-server"
  "ros-${ROS_DISTRO}-rtabmap-ros"
  "ros-${ROS_DISTRO}-web-video-server"
)

EXTRA_PY_PACKAGES=()
if apt-cache show "python${PY_MM}-venv" >/dev/null 2>&1; then
  EXTRA_PY_PACKAGES+=("python${PY_MM}-venv")
fi

install_realsense_udev_rules() {
  local fix_script="/usr/local/sbin/scenescape-fix-realsense-perms.sh"
  ${SUDO} tee "${fix_script}" >/dev/null <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

# Ensure Intel RealSense iio + hidraw + video access works for non-root runs.
for dev in /dev/iio:device*; do
  [[ -e "$dev" ]] || continue
  chgrp plugdev "$dev" 2>/dev/null || true
  chmod 0660 "$dev" 2>/dev/null || true
done

for dev in /dev/hidraw*; do
  [[ -e "$dev" ]] || continue
  # Match Intel vendor by udev attributes when available.
  if udevadm info -q property -n "$dev" 2>/dev/null | grep -q '^ID_VENDOR_ID=8086$'; then
    chgrp plugdev "$dev" 2>/dev/null || true
    chmod 0660 "$dev" 2>/dev/null || true
  fi
done

# Grant the plugdev group rw on the entire RealSense IMU IIO node so
# librealsense (running as the user) can drive scan_elements, buffer/enable,
# and sampling_frequency without per-file whack-a-mole. Read-only sysfs
# attributes simply ignore the change.
while IFS= read -r d; do
  chgrp -R plugdev "$d" 2>/dev/null || true
  chmod -R g+rwX "$d" 2>/dev/null || true
done < <(find /sys/devices -path '*8086:0B5C*/HID-SENSOR-*/iio:device*' -prune 2>/dev/null)
EOF
  ${SUDO} chmod 0755 "${fix_script}"

  local rule_file="/etc/udev/rules.d/99-scenescape-realsense.rules"
  ${SUDO} tee "${rule_file}" >/dev/null <<'EOF'
# Scenescape handheld RealSense access rules
# Allow non-root access to Intel RealSense USB/video/hidraw/iio interfaces.

SUBSYSTEM=="usb", ATTR{idVendor}=="8086", MODE:="0666", GROUP:="plugdev"
KERNEL=="video*", ATTRS{idVendor}=="8086", MODE:="0660", GROUP:="video"
KERNEL=="hidraw*", ATTRS{idVendor}=="8086", MODE:="0660", GROUP:="plugdev"
SUBSYSTEM=="iio", ATTRS{idVendor}=="8086", MODE:="0660", GROUP:="plugdev"
ACTION=="add|change", SUBSYSTEM=="iio", RUN+="/usr/local/sbin/scenescape-fix-realsense-perms.sh"
ACTION=="add|change", KERNEL=="hidraw*", RUN+="/usr/local/sbin/scenescape-fix-realsense-perms.sh"
EOF

  if command -v udevadm >/dev/null 2>&1; then
    ${SUDO} udevadm control --reload-rules
    ${SUDO} udevadm trigger || true
  fi

  ${SUDO} "${fix_script}" || true
}

configure_udp_receive_buffer() {
  # While mapping, RTAB-Map publishes /cloud_map as one best-effort ROS 2 message
  # that grows to several MB and is carried over UDP.  The kernel's default socket
  # receive buffer (208 KB) overflows while such a message is reassembled, and one
  # lost datagram discards the whole message: the map stalls with no new points,
  # then a burst arrives.  A 4 MB default fixed it on the handheld (UDP
  # RcvbufErrors 5.2% -> 0.04%, cloud messages 13 -> 209 per 150 s).
  # It only applies to sockets opened afterwards, so the app must be restarted.
  # Only ever raise the value: leave a larger existing setting untouched.
  local target=4194304
  local conf="/etc/sysctl.d/99-scenescape-udp-rmem.conf"
  local current
  current="$(sysctl -n net.core.rmem_default 2>/dev/null || echo 0)"
  if [[ "${current}" =~ ^[0-9]+$ ]] && ((current > target)); then
    echo "net.core.rmem_default=${current} already > ${target}; leaving unchanged"
    return 0
  fi
  ${SUDO} tee "${conf}" >/dev/null <<'EOF'
# Scenescape handheld: larger default UDP receive buffer so large best-effort
# ROS 2 / DDS messages (e.g. /cloud_map) are not dropped while being reassembled.
net.core.rmem_default = 4194304
EOF
  if ${SUDO} sysctl -p "${conf}" >/dev/null 2>&1; then
    echo "Set net.core.rmem_default=4194304 (persisted in ${conf})"
  else
    echo "WARNING: could not apply ${conf} now; it will take effect on next boot."
  fi
}

ensure_user_groups() {
  local user_name="$1"
  local changed=0
  for grp in video plugdev input; do
    if getent group "${grp}" >/dev/null 2>&1; then
      if ! id -nG "${user_name}" | tr ' ' '\n' | grep -qx "${grp}"; then
        ${SUDO} usermod -aG "${grp}" "${user_name}"
        changed=1
      fi
    fi
  done

  if [[ ${changed} -eq 1 ]]; then
    echo "NOTICE: Updated group membership for ${user_name} (video/plugdev/input)."
    echo "        Log out and back in for group changes to take full effect."
  fi
}

mask_iio_sensor_proxy() {
  # GNOME's iio-sensor-proxy (auto-rotate / ambient light) grabs the RealSense
  # IMU IIO buffer and blocks librealsense, causing "Hid device is busy" and
  # camera disconnect loops. It is not needed on an EN appliance.
  if systemctl list-unit-files iio-sensor-proxy.service >/dev/null 2>&1; then
    ${SUDO} systemctl mask --now iio-sensor-proxy.service >/dev/null 2>&1 || true
    echo "Masked iio-sensor-proxy (frees RealSense IMU for librealsense)"
  fi
}

check_realsense_usb_speed() {
  if ! command -v rs-enumerate-devices >/dev/null 2>&1; then
    echo "WARNING: rs-enumerate-devices is unavailable; skipping the RealSense USB speed check."
    return
  fi

  local device_info
  device_info="$(rs-enumerate-devices 2>/dev/null || true)"
  local usb2_descriptor
  usb2_descriptor=""
  while IFS= read -r line; do
    if [[ "${line}" =~ Usb\ Type\ Descriptor[[:space:]]*:[[:space:]]*(2\.[^[:space:]]+) ]]; then
      usb2_descriptor="${BASH_REMATCH[1]}"
      break
    fi
  done <<<"${device_info}"
  if [[ -z "${usb2_descriptor}" ]]; then
    return
  fi

  echo "WARNING: RealSense is connected over USB 2.0 (Usb Type Descriptor: ${usb2_descriptor})."
  echo "         Camera streaming or IMU functionality may be limited or fail."
  if [[ ! -r /dev/tty ]]; then
    echo "ERROR: Cannot prompt without a terminal; reconnect the camera over USB 3.x and rerun the installer."
    exit 1
  fi

  local answer
  if ! read -r -p "Continue installation anyway? [y/N] " answer </dev/tty; then
    echo "ERROR: Could not read confirmation; exiting installer."
    exit 1
  fi
  case "${answer}" in
  y | Y) ;;
  *)
    echo "Installation cancelled because the RealSense is connected over USB 2.0."
    exit 1
    ;;
  esac
}

download_if_missing() {
  local url="$1"
  local directory="$2"
  local filename="${url##*/}"
  local destination="${directory}/${filename}"
  mkdir -p "${directory}"
  if [[ -f "${destination}" ]]; then
    echo "File already present: ${destination}"
  else
    echo "Downloading ${filename} ..."
    curl -fL --retry 3 --retry-delay 2 -o "${destination}" "${url}"
  fi
}

echo "[1/9] Installing base apt dependencies"
${SUDO} apt-get update
${SUDO} apt-get install --no-upgrade -y "${APT_COMMON_PACKAGES[@]}" "${APT_RUNTIME_LIBS[@]}" "${EXTRA_PY_PACKAGES[@]}"

echo "[2/9] Configuring ROS 2 apt repository"
if [[ ! -f /etc/apt/keyrings/ros-archive-keyring.gpg ]]; then
  ${SUDO} install -d -m 0755 /etc/apt/keyrings
  curl -fsSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key |
    ${SUDO} gpg --dearmor -o /etc/apt/keyrings/ros-archive-keyring.gpg
fi

ROS_LIST_FILE="/etc/apt/sources.list.d/ros2.list"
ROS_LIST_LINE="deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/ros-archive-keyring.gpg] http://packages.ros.org/ros2/ubuntu ${UBUNTU_CODENAME} main"
if [[ ! -f "${ROS_LIST_FILE}" ]] || ! grep -Fq "${ROS_LIST_LINE}" "${ROS_LIST_FILE}"; then
  echo "${ROS_LIST_LINE}" | ${SUDO} tee "${ROS_LIST_FILE}" >/dev/null
fi

echo "[3/9] Installing ROS 2 and robotics packages"
${SUDO} apt-get update
${SUDO} apt-get install --no-upgrade -y "${ROS_PACKAGES[@]}"

echo "[4/9] Configuring RealSense host permissions and UDP receive buffer"
mask_iio_sensor_proxy
install_realsense_udev_rules
configure_udp_receive_buffer
ensure_user_groups "${TARGET_USER}"
check_realsense_usb_speed

echo "  RealSense note: the handheld app supports exactly one RealSense camera at a time."
echo "  Zero or multiple devices will block startup with a clear error instead of launching ROS."

echo "[5/9] Creating Python virtual environment"
create_venv() {
  if ! ${PYTHON_BIN} -m venv --system-site-packages "${VENV_DIR}"; then
    echo "ERROR: failed to create virtual environment with ${PYTHON_BIN} (${PY_MM})"
    echo "Try installing: python${PY_MM}-venv"
    exit 1
  fi
}

if [[ ! -d "${VENV_DIR}" ]]; then
  create_venv
fi

if [[ ! -x "${VENV_DIR}/bin/pip" ]]; then
  echo "WARNING: existing virtual environment is incomplete (pip missing); rebuilding ${VENV_DIR}"
  rm -rf "${VENV_DIR}"
  create_venv
fi

if [[ ! -x "${VENV_DIR}/bin/pip" ]]; then
  if ! "${VENV_DIR}/bin/python" -m ensurepip --upgrade; then
    echo "ERROR: pip bootstrap failed for ${VENV_DIR}"
    echo "Try installing: python${PY_MM}-venv"
    exit 1
  fi
fi

"${VENV_DIR}/bin/python" -m pip install --upgrade pip setuptools wheel

echo "[6/9] Installing Python dependencies"
"${VENV_DIR}/bin/python" -m pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision
"${VENV_DIR}/bin/python" -m pip install -r "${REPO_DIR}/requirements.txt"
"${VENV_DIR}/bin/python" -m pip uninstall -y nvidia-ml-py >/dev/null 2>&1 || true

echo "[7/9] Installing detection model weights"
download_if_missing "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8s-worldv2.pt" "${MODEL_DIR}"
ULTRALYTICS_WEIGHTS_DIR="$("${VENV_DIR}/bin/python" -c 'import contextlib, sys
with contextlib.redirect_stdout(sys.stderr):
    from ultralytics.utils import WEIGHTS_DIR
print(WEIGHTS_DIR)')"
download_if_missing "https://openaipublic.azureedge.net/clip/models/40d365715913c9da98579312b702a82c18be219cc2a73407c4526f58eba950af/ViT-B-32.pt" "${ULTRALYTICS_WEIGHTS_DIR}/clip"

WHISPER_DIR="${MODEL_DIR}/whisper-tiny.en-int8-ov"
echo "[7b/9] Installing Whisper tiny.en OpenVINO model"
if [[ -f "${WHISPER_DIR}/config.json" ]]; then
  echo "Whisper model already present: ${WHISPER_DIR}"
else
  echo "Downloading OpenVINO/whisper-tiny.en-int8-ov ..."
  if ! "${VENV_DIR}/bin/python" - "${WHISPER_DIR}" <<'PY'
import os
import sys
from huggingface_hub import snapshot_download

dest = sys.argv[1]
os.makedirs(dest, exist_ok=True)
snapshot_download(repo_id="OpenVINO/whisper-tiny.en-int8-ov", local_dir=dest)
print(f"Whisper model ready at {dest}")
PY
  then
    echo "WARNING: Whisper model download failed."
    echo "         Voice commands will be unavailable until ${WHISPER_DIR} exists."
  fi
fi

echo "[8/9] Preparing in-device configuration"
echo "  Device configuration is managed from Device settings."

APP_SETTINGS_PATH="${DATA_ROOT}/app_settings.json"
echo "  The handheld supports one connected RealSense camera at a time."
echo "  Add scenes from the Scenes gallery and enter credentials separately for each Scenescape instance."
echo "  Configure the camera name, camera ID, and rosbridge port in Device settings."

# ── rosbridge port availability ───────────────────────────────────────────────
# 9090 is a crowded default: Prometheus, Cockpit and assorted metrics services
# all claim it.  If something already holds the port, rosbridge cannot bind and
# the viewer silently loses every ROS topic — no camera pose, so nothing tracks,
# object overlays never place, and AR alignment never engages.  Catch it here,
# while there is still a human to make the call.
RUNTIME_CONFIG="${APP_SETTINGS_PATH}"
DEFAULT_RB_PORT=9090

rb_port_free() {
  # 0 = free, 1 = in use.  Binds the way rosbridge does (all interfaces).
  python3 - "$1" <<'PY'
import socket, sys
sock = socket.socket()
try:
    sock.bind(("0.0.0.0", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    sock.close()
sys.exit(0)
PY
}

rb_configured_port() {
  python3 - "${RUNTIME_CONFIG}" "${DEFAULT_RB_PORT}" <<'PY'
import json, sys
path, default = sys.argv[1], int(sys.argv[2])
try:
    with open(path, encoding="utf-8") as fh:
        port = int(json.load(fh).get("rosbridge_port") or default)
except Exception:
    port = default
print(port)
PY
}

rb_set_port() {
  python3 - "${RUNTIME_CONFIG}" "$1" <<'PY'
import json, os, sys
path, port = sys.argv[1], int(sys.argv[2])
cfg = {}
if os.path.isfile(path):
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except Exception:
        cfg = {}
cfg["rosbridge_port"] = port
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8") as fh:
    json.dump(cfg, fh, indent=2)
    fh.write("\n")
print(f"Wrote rosbridge_port={port} to {path}")
PY
}

RB_PORT="$(rb_configured_port)"
if rb_port_free "${RB_PORT}"; then
  echo "  rosbridge port ${RB_PORT} is free"
else
  echo
  echo "WARNING: TCP port ${RB_PORT} is already in use."
  if command -v ss >/dev/null 2>&1; then
    ss -ltnp 2>/dev/null | awk -v p=":${RB_PORT}\$" '$4 ~ p {print "         holder: " $0}' || true
  fi
  if command -v docker >/dev/null 2>&1; then
    docker ps --format '{{.Names}}\t{{.Ports}}' 2>/dev/null |
      grep ":${RB_PORT}->" | sed 's/^/         container: /' || true
  fi
  echo "         rosbridge needs this port. Without it the app starts but never"
  echo "         localizes: no camera pose, no tracking, no AR alignment."
  echo

  # Offer the first free port at/above the default+100 so the suggestion is
  # stable across runs rather than whatever happens to be open today.
  SUGGESTED=""
  for candidate in $(seq $((DEFAULT_RB_PORT + 100)) $((DEFAULT_RB_PORT + 130))); do
    if rb_port_free "${candidate}"; then
      SUGGESTED="${candidate}"
      break
    fi
  done

  if [[ -t 0 ]]; then
    if [[ -n "${SUGGESTED}" ]]; then
      read -r -p "Use port ${SUGGESTED} for rosbridge instead? [Y/n/other port] " reply
    else
      read -r -p "No free port found nearby. Enter a port to use, or press Enter to abort: " reply
    fi
    case "${reply}" in
    "" | [Yy] | [Yy][Ee][Ss])
      if [[ -n "${SUGGESTED}" ]]; then
        rb_set_port "${SUGGESTED}"
      else
        echo "Aborting so you can free port ${RB_PORT} and re-run this installer." >&2
        exit 1
      fi
      ;;
    [Nn] | [Nn][Oo])
      echo "Aborting. Free port ${RB_PORT} (stop whatever holds it) and re-run." >&2
      exit 1
      ;;
    *[!0-9]* | "")
      echo "Not a valid port: ${reply}" >&2
      exit 1
      ;;
    *)
      if rb_port_free "${reply}"; then
        rb_set_port "${reply}"
      else
        echo "Port ${reply} is also in use — aborting." >&2
        exit 1
      fi
      ;;
    esac
  else
    echo "Non-interactive install — continuing without changing the port."
    echo "Set it later with one of:"
    echo "  export SCENESCAPE_ROSBRIDGE_PORT=${SUGGESTED:-9190}"
    echo "  or add \"rosbridge_port\": ${SUGGESTED:-9190} to ${RUNTIME_CONFIG}"
  fi
fi

echo "[9/9] Installing desktop launcher and icon"
mkdir -p "${HOME}/.local/share/applications"
# Same AppIcon as iOS (assets/scenescape-handheld.png); remove any prior SVG.
rm -f "${HOME}/.local/share/icons/hicolor/scalable/apps/${ICON_NAME}.svg"
for size in 512 256 128 64 48 32; do
  src="${REPO_DIR}/assets/scenescape-handheld-${size}.png"
  if [[ ! -f "${src}" ]]; then
    echo "ERROR: missing icon asset ${src}" >&2
    exit 1
  fi
  mkdir -p "${HOME}/.local/share/icons/hicolor/${size}x${size}/apps"
  cp "${src}" "${HOME}/.local/share/icons/hicolor/${size}x${size}/apps/${ICON_NAME}.png"
done
# Also keep the 1024 master under 1024x1024 for environments that prefer it.
mkdir -p "${HOME}/.local/share/icons/hicolor/1024x1024/apps"
ICON_FILE="${HOME}/.local/share/icons/hicolor/512x512/apps/${ICON_NAME}.png"
cp "${REPO_DIR}/assets/scenescape-handheld.png" \
  "${HOME}/.local/share/icons/hicolor/1024x1024/apps/${ICON_NAME}.png"
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
elif command -v update-icon-caches >/dev/null 2>&1; then
  update-icon-caches "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi
# Drop stale desktop-file thumbnails so DING does not keep showing an old icon.
rm -rf "${HOME}/.cache/thumbnails" "${HOME}/.thumbnails"

cat >"${HOME}/.local/share/applications/${DESKTOP_NAME}" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=Scenescape Handheld
Comment=Scenescape handheld mapping and publishing app
Exec=${REPO_DIR}/scripts/launch-app.sh
Path=${REPO_DIR}
Icon=${ICON_FILE}
Terminal=false
Categories=Science;Graphics;Robotics;
StartupNotify=true
EOF

chmod +x "${HOME}/.local/share/applications/${DESKTOP_NAME}"

DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "${HOME}/Desktop")"
mkdir -p "${DESKTOP_DIR}"
cp "${HOME}/.local/share/applications/${DESKTOP_NAME}" "${DESKTOP_DIR}/${DESKTOP_NAME}"
chmod +x "${DESKTOP_DIR}/${DESKTOP_NAME}"
if command -v gio >/dev/null 2>&1; then
  gio set "${DESKTOP_DIR}/${DESKTOP_NAME}" metadata::trusted true >/dev/null 2>&1 || true
  # DING honors custom-icon over cached .desktop thumbnails.
  gio set -t string "${DESKTOP_DIR}/${DESKTOP_NAME}" metadata::custom-icon "file://${ICON_FILE}" >/dev/null 2>&1 || true
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${HOME}/.local/share/applications" >/dev/null 2>&1 || true
fi

echo
echo "Installation complete."
echo "Next steps:"
echo "  1. Launch from desktop icon 'Scenescape Handheld' or run: ${REPO_DIR}/scripts/launch-app.sh"
echo "  2. Open Device settings from the gear button and complete any missing device configuration"
echo "  3. Use + in the Scenes gallery to add a scene and enter its Scenescape instance credentials"
echo "  4. If prompted about group changes, log out/in once"
echo "  5. If camera access fails, reconnect the RealSense and relaunch"
echo
echo "To remove everything for a clean re-test, run: ${REPO_DIR}/uninstall.sh"
