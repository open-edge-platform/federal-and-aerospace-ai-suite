# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""!
@file camera.launch.py
@brief ROS 2 launch file — Intel RealSense D455 camera driver only.

Starts the realsense2_camera driver with depth aligned to colour at a
configurable profile (default 640×480@30, which is widely supported by D455).
This is launched once at app startup and kept running continuously so the camera
feed is always available regardless of SLAM state.

Key output topics:
  /camera/camera/color/image_raw                     — RGB colour stream
  /camera/camera/aligned_depth_to_color/image_raw    — depth aligned to colour
  /camera/camera/color/camera_info                   — camera intrinsics
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource

from launch import LaunchDescription


def generate_launch_description():
    imu_enabled = os.getenv("SCENESCAPE_ENABLE_IMU", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )
    color_profile = os.getenv("SCENESCAPE_COLOR_PROFILE", "640x480x30").strip()
    depth_profile = os.getenv("SCENESCAPE_DEPTH_PROFILE", color_profile).strip()
    # After a previous session the D4xx depth module often refuses to start
    # ("Depth stream start failure") until the device is power-cycled; replugging
    # cures it, and so does a firmware hardware_reset before opening streams.
    initial_reset = os.getenv("SCENESCAPE_CAMERA_INITIAL_RESET", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )

    realsense_launch = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(
                get_package_share_directory("realsense2_camera"),
                "launch",
                "rs_launch.py",
            )
        ),
        launch_arguments={
            "initial_reset": "true" if initial_reset else "false",
            "align_depth.enable": "true",
            "rgb_camera.color_profile": color_profile,
            "depth_module.depth_profile": depth_profile,
            # RTAB-Map uses colour + aligned depth, so the infrared pair stays off.
            # Two fewer 640x480 streams is what keeps
            # a USB 2 link viable.  The IR projector pattern is also camera-fixed
            # texture that breaks visual odometry on infra images.
            "enable_infra1": "false",
            "enable_infra2": "false",
            # Enable IMU streams for motion-aided visual odometry.
            # unite_imu_method=1 copies accel samples to match gyro timestamps so
            # downstream nodes receive a single fused /camera/camera/imu topic.
            "enable_gyro": "true" if imu_enabled else "false",
            "enable_accel": "true" if imu_enabled else "false",
            "unite_imu_method": "1" if imu_enabled else "0",
            # Depth post-processing to reduce flying pixels / edge artefacts.
            # Flying pixels appear at depth discontinuities where structured light
            # hits both foreground and background; they produce isolated points that
            # float in free space in the assembled cloud_map.
            #
            # spatial_filter: edge-preserving weighted smoothing on the Z16 depth
            # image. Merges pixels whose depth differs by less than smooth_delta
            # disparity units; preserves hard depth edges so foreground objects are
            # not bled into the background.
            # NOTE: disparity_filter.enable is intentionally NOT set — enabling it
            # causes the driver to output DISPARITY32 frames which the ROS2 node
            # cannot serialize, dropping every depth frame.
            "spatial_filter.enable": "true",
        }.items(),
    )

    return LaunchDescription([realsense_launch])
