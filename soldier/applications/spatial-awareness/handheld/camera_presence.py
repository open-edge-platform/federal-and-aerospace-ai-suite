# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!When the handheld should publish its camera pose to Scenescape."""


def ready_to_publish_camera(slam_running: bool, loc_state: str, map_ready: bool) -> bool:
    """!Publish while the tracker holds a pose; never while lost or relocalizing.

    Mapping before the first loop closure has ``loc_state == "tracking"`` on
    live odom, so it still publishes.  A lost tracker must not keep sending
    its last pose as if it were current.
    """
    if loc_state in ("lost", "relocating"):
        return False
    if slam_running:
        return True
    return bool(map_ready) and loc_state == "tracking"
