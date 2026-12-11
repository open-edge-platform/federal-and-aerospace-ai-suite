# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Camera REST presence and the pose/snapshot messages Scenescape expects."""

from handheld.camera_presence import ready_to_publish_camera
from handheld.ui.snapshot_handler import parse_snapshot_command


def test_ready_to_publish_while_mapping_or_localizing():
  # Lost / relocating must never publish, even while SLAM is still "running".
  assert not ready_to_publish_camera(True, "lost", False)
  assert not ready_to_publish_camera(True, "relocating", True)
  assert ready_to_publish_camera(True, "idle", False)
  assert ready_to_publish_camera(True, "tracking", False)
  assert ready_to_publish_camera(False, "tracking", True)
  assert not ready_to_publish_camera(False, "lost", True)
  assert not ready_to_publish_camera(False, "tracking", False)


def test_snapshot_command_accepts_ui_and_rest_forms():
  assert parse_snapshot_command("getimage") == "getimage"
  assert parse_snapshot_command("  getcalibrationimage\n") == "getcalibrationimage"
  assert parse_snapshot_command('getimage: {"channel": "abc"}') == "getimage"
  assert parse_snapshot_command('{"command": "getimage"}') == "getimage"
  assert parse_snapshot_command('{"updatecamera": true}') is None
  assert parse_snapshot_command("localize") is None

