# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import numpy as np
import pytest

from handheld.detection.config import (
  DEFAULT_DETECTION_CONFIG,
  _normalize_classes,
  load_detection_config,
  save_detection_config,
)
from handheld.detection.payload import Detection, build_detector_payload
from handheld.detection.pose import matrix_to_extrinsics
from handheld.detection.ranging import bbox_center_depth_m, bbox_closest_depth_m


class _Stamp:
  def __init__(self, sec: int, nanosec: int):
    self.sec = sec
    self.nanosec = nanosec


def test_normalize_classes_dedupes_and_trims():
  out = _normalize_classes([" person ", "chair", "person", ""])
  assert out == ["person", "chair"]


def test_build_detector_payload_groups_by_category():
  stamp = _Stamp(1_700_000_000, 500_000_000)
  detections = [
    Detection("person", 0.9, 10, 20, 30, 40, distance=2.5),
    Detection("chair", 0.8, 100, 50, 40, 60, distance=3.1),
  ]
  payload = build_detector_payload(
    camera_id="handheld-01",
    stamp=stamp,
    detections=detections,
    scene_T_optical=np.eye(4),
  )
  assert payload["id"] == "handheld-01"
  assert "person" in payload["objects"]
  assert payload["objects"]["person"][0]["distance"] == 2.5
  assert "extrinsics" in payload


def test_build_detector_payload_includes_mqtt_optics():
  stamp = _Stamp(1_700_000_000, 500_000_000)
  payload = build_detector_payload(
    camera_id="handheld-01",
    stamp=stamp,
    detections=[],
    scene_T_optical=np.eye(4),
    intrinsics={"fx": 600.0, "fy": 601.0, "cx": 320.0, "cy": 240.0, "width": 640, "height": 480},
  )
  assert payload["intrinsics"] == {
    "fx": 600.0, "fy": 601.0, "cx": 320.0, "cy": 240.0,
  }
  assert payload["resolution"] == [640, 480]
  # Resolution alone must not invent optics.
  bare = build_detector_payload(
    camera_id="handheld-01",
    stamp=stamp,
    detections=[],
    scene_T_optical=None,
    resolution={"width": 1280, "height": 720},
  )
  assert "intrinsics" not in bare
  assert bare["resolution"] == [1280, 720]


def test_build_detector_payload_omits_extrinsics_without_pose():
  stamp = _Stamp(1_700_000_000, 500_000_000)
  payload = build_detector_payload(
    camera_id="handheld-01",
    stamp=stamp,
    detections=[Detection("person", 0.9, 10, 20, 30, 40)],
    scene_T_optical=None,
  )
  assert "extrinsics" not in payload
  assert payload["objects"]["person"][0]["bounding_box_px"]["width"] == 30


def test_build_clear_objects_payload_is_empty_map():
  from handheld.detection.payload import build_clear_objects_payload
  payload = build_clear_objects_payload(camera_id="handheld-01")
  assert payload["id"] == "handheld-01"
  assert payload["objects"] == {}
  assert "timestamp" in payload
  stamp = _Stamp(1_700_000_000, 500_000_000)
  payload = build_detector_payload(
    camera_id="handheld-01",
    stamp=stamp,
    detections=[],
    scene_T_optical=np.eye(4),
    tracked_classes=["person", "chair"],
  )
  assert payload["objects"] == {"person": [], "chair": []}
  assert "extrinsics" in payload
  assert payload["timestamp"].endswith("Z")


def test_build_detector_payload_tracked_classes_keep_detections():
  stamp = _Stamp(1_700_000_000, 500_000_000)
  payload = build_detector_payload(
    camera_id="handheld-01",
    stamp=stamp,
    detections=[Detection("person", 0.9, 10, 20, 30, 40)],
    scene_T_optical=np.eye(4),
    tracked_classes=["person", "chair"],
  )
  assert len(payload["objects"]["person"]) == 1
  assert payload["objects"]["chair"] == []


def test_build_detector_payload_includes_ttl_s():
  stamp = _Stamp(1_700_000_000, 500_000_000)
  payload = build_detector_payload(
    camera_id="handheld-01",
    stamp=stamp,
    detections=[],
    scene_T_optical=np.eye(4),
    tracked_classes=["person"],
    ttl_s=5.0,
  )
  assert payload["ttl_s"] == 5.0


def test_build_detector_payload_omits_invalid_ttl_s():
  stamp = _Stamp(1_700_000_000, 500_000_000)
  payload = build_detector_payload(
    camera_id="handheld-01",
    stamp=stamp,
    detections=[],
    scene_T_optical=None,
    ttl_s=0,
  )
  assert "ttl_s" not in payload


def test_pose_hold_reuses_last_live_pose():
  from handheld.detection.pose_hold import PoseHold, PoseSource

  hold = PoseHold()
  live = np.eye(4)
  live[0, 3] = 1.5

  pose, source = hold.resolve(live)
  assert source is PoseSource.LIVE
  assert pose[0, 3] == 1.5

  held, source = hold.resolve(None)
  assert source is PoseSource.HELD
  assert held[0, 3] == 1.5


def test_pose_hold_disabled_returns_none_without_live():
  from handheld.detection.pose_hold import PoseHold, PoseSource

  hold = PoseHold()
  hold.resolve(np.eye(4))
  pose, source = hold.resolve(None, hold=False)
  assert source is PoseSource.NONE
  assert pose is None


def test_pose_hold_reset_clears_cache():
  from handheld.detection.pose_hold import PoseHold, PoseSource

  hold = PoseHold()
  hold.resolve(np.eye(4))
  hold.reset()
  pose, source = hold.resolve(None)
  assert source is PoseSource.NONE
  assert pose is None


def test_bbox_center_depth_m_uses_median():
  depth = np.zeros((100, 100), dtype=np.float32)
  depth[40:60, 40:60] = 2.0
  d = bbox_center_depth_m(depth, 35, 35, 30, 30)
  assert d == 2.0


def test_bbox_closest_depth_m_prefers_foreground_cluster():
  depth = np.full((120, 120), 4.0, dtype=np.float32)
  depth[30:90, 30:90] = 2.0
  # Single noisy flying pixel closer than the object surface.
  depth[60, 60] = 0.5
  d = bbox_closest_depth_m(depth, 25, 25, 70, 70, closest_percentile=10.0)
  assert d is not None
  assert 1.9 <= d <= 2.2


def test_bbox_closest_depth_m_rejects_sparse_patch():
  depth = np.zeros((80, 80), dtype=np.float32)
  depth[40, 40] = 2.0
  d = bbox_closest_depth_m(depth, 35, 35, 10, 10, min_valid_pixels=12)
  assert d is None


def test_matrix_to_extrinsics_identity():
  ext = matrix_to_extrinsics(np.eye(4))
  assert ext["translation"] == [0.0, 0.0, 0.0]
  assert "scale" not in ext
  assert len(ext["rotation"]) == 4
  assert ext["rotation"] == pytest.approx([0.0, 0.0, 0.0, 1.0])


def test_mqtt_extrinsics_are_quaternion_not_euler():
  """!Regulated / analytics live pose expects XYZW quaternions on MQTT."""
  from handheld.detection.pose import extrinsics_to_euler_translation

  pose = np.eye(4)
  pose[0, 3] = 1.5
  # 90° about Z → quaternion [0, 0, √2/2, √2/2]
  pose[:3, :3] = [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]
  half = 0.5 ** 0.5
  ext = matrix_to_extrinsics(pose)
  assert len(ext["rotation"]) == 4
  assert ext["rotation"] == pytest.approx([0.0, 0.0, half, half], abs=1e-6)

  translation, euler = extrinsics_to_euler_translation(ext)
  assert translation == pytest.approx([1.5, 0.0, 0.0])
  assert euler == pytest.approx([0.0, 0.0, 90.0], abs=1e-4)


def test_service_pose_to_rest_fields_converts_quaternion():
  from handheld.detection.pose import service_pose_to_rest_fields

  s = 0.5 ** 0.5
  translation, euler = service_pose_to_rest_fields({
    "translation": [4.0, 5.0, 6.0],
    "rotation": [0.0, 0.0, s, s],
  })
  assert translation == pytest.approx([4.0, 5.0, 6.0])
  assert euler == pytest.approx([0.0, 0.0, 90.0], abs=1e-4)


def test_service_pose_to_rest_fields_passes_through_euler():
  from handheld.detection.pose import service_pose_to_rest_fields

  translation, euler = service_pose_to_rest_fields({
    "translation": [1.0, 2.0, 3.0],
    "rotation": [10.0, 20.0, 30.0],
  })
  assert translation == [1.0, 2.0, 3.0]
  assert euler == [10.0, 20.0, 30.0]


def test_save_and_load_detection_config(tmp_path, monkeypatch):
  cfg_path = tmp_path / "detection.json"
  monkeypatch.setattr(
    "handheld.detection.config.DETECTION_CONFIG",
    str(cfg_path),
  )
  save_detection_config({
    "enabled": True,
    "prompt": "chair, person, luggage",
    "classes": ["person", "dog"],
  })
  loaded = load_detection_config()
  assert loaded["enabled"] is True
  assert loaded["classes"] == ["chair", "person", "luggage"]
  assert loaded["prompt"] == "chair, person, luggage"
  assert loaded["camera_id"] == DEFAULT_DETECTION_CONFIG["camera_id"]
  assert "max_fps" not in DEFAULT_DETECTION_CONFIG
  assert "max_fps" not in loaded


def test_ready_to_publish_camera_never_while_lost_or_relocating():
  from handheld.camera_presence import ready_to_publish_camera
  assert ready_to_publish_camera(True, "tracking", True)
  assert ready_to_publish_camera(True, "tracking", False)   # mapping before first loop closure
  assert ready_to_publish_camera(True, "idle", False)       # startup, before the state machine runs
  assert not ready_to_publish_camera(True, "lost", True)
  assert not ready_to_publish_camera(True, "relocating", True)
  assert not ready_to_publish_camera(False, "tracking", False)
  assert ready_to_publish_camera(False, "tracking", True)
