#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# record_floor_cal.sh — capture a short RealSense bag for floor-detection testing.
#
# Usage:
#   ./scripts/record_floor_cal.sh [OUTPUT_DIR] [DURATION_SECONDS]
#
# Defaults:
#   OUTPUT_DIR     = ~/scenescape-bags/floor_cal_<timestamp>
#   DURATION       = 15 (seconds)
#
# What to record:
#   1. Start the handheld app normally so the camera driver is running.
#   2. Hold the device naturally (camera roughly horizontal, 1.0–1.5 m above floor).
#   3. Run this script from a second terminal — it records immediately.
#   4. Tilt the camera downward to point at the floor for most of the recording.
#   5. Hold steady on the floor for the last few seconds (floor plane RANSAC needs
#      stable, low-noise depth observations).
#
# The resulting bag contains:
#   /camera/camera/aligned_depth_to_color/image_raw  — aligned depth at 30 Hz
#   /camera/camera/color/camera_info                 — intrinsics (latched)
#   /camera/camera/imu                               — accelerometer + gyro (100 Hz)
#   /odom                                            — rgbd_odometry pose (30 Hz)
#   /tf                                              — all TF transforms
#   /tf_static                                       — static transforms
#
# After recording, convert to a replayable npz fixture:
#   python scripts/extract_floor_cal_bag.py <OUTPUT_DIR> tests/fixtures/floor_cal.npz

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

OUTPUT_DIR="${1:-${HOME}/scenescape-bags/floor_cal_$(date +%Y%m%dT%H%M%S)}"
DURATION="${2:-15}"

# Source ROS 2 so ros2 bag is on PATH.
if [[ -z "${ROS_DISTRO:-}" ]]; then
  # shellcheck disable=SC1091
  source /opt/ros/jazzy/setup.bash
fi

TOPICS=(
  /camera/camera/aligned_depth_to_color/image_raw
  /camera/camera/color/camera_info
  /camera/camera/imu
  /odom
  /tf
  /tf_static
)

echo "Recording floor-cal bag to: ${OUTPUT_DIR}"
echo "Duration: ${DURATION}s"
echo "Topics: ${TOPICS[*]}"
echo ""
echo "▶  Tilt the camera toward the floor now."
echo ""

# QoS override: depth and IMU use BEST_EFFORT — tell the recorder to match.
QOS_OVERRIDE_FILE="$(mktemp /tmp/floor_cal_qos_XXXXXX.yaml)"
cat >"${QOS_OVERRIDE_FILE}" <<'EOF'
/camera/camera/aligned_depth_to_color/image_raw:
  reliability: best_effort
  durability: volatile
/camera/camera/imu:
  reliability: best_effort
  durability: volatile
/odom:
  reliability: best_effort
  durability: volatile
EOF

trap 'rm -f "${QOS_OVERRIDE_FILE}"' EXIT

ros2 bag record \
  --output "${OUTPUT_DIR}" \
  --storage mcap \
  --max-bag-duration "${DURATION}" \
  --qos-profile-overrides-path "${QOS_OVERRIDE_FILE}" \
  "${TOPICS[@]}"

echo ""
echo "✔  Bag saved: ${OUTPUT_DIR}"
echo ""
echo "Next step — extract fixture:"
echo "  python ${REPO_DIR}/scripts/extract_floor_cal_bag.py \\"
echo "      ${OUTPUT_DIR} \\"
echo "      ${REPO_DIR}/tests/fixtures/floor_cal.npz"
