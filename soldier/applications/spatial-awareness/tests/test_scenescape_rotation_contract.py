# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Contracts for Scenescape live (quaternion) vs configured (Euler) camera poses.

Analytics publishes regulated ``cameras[].rotation`` as XYZW quaternions and
accepts MQTT ``extrinsics.rotation`` as quaternion (or Euler input). Manager
REST camera records still use Euler XYZ degrees, plus ``pose_locked`` to choose
live MQTT vs calibration-only runtime authority. These tests lock the handheld
producer / converter side of that split.
"""

from __future__ import annotations

import math
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from handheld.detection.payload import build_detector_payload
from handheld.detection.pose import (
  POSE_LOCKED,
  POSE_UNLOCKED,
  extrinsics_to_euler_translation,
  matrix_to_extrinsics,
  normalize_quaternion_xyzw,
  rotation_to_euler_xyz_deg,
  service_pose_to_rest_fields,
)
from handheld.sensor_agent.scene_client import SceneClient


class _Stamp:
  def __init__(self, sec: int = 1_700_000_000, nanosec: int = 0):
    self.sec = sec
    self.nanosec = nanosec


def test_detector_payload_extrinsics_rotation_is_unit_quaternion():
  pose = np.eye(4)
  pose[:3, :3] = [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]
  pose[0, 3] = 2.0
  payload = build_detector_payload(
    camera_id="handheld-01",
    stamp=_Stamp(),
    detections=[],
    scene_T_optical=pose,
    tracked_classes=["person"],
  )
  ext = payload["extrinsics"]
  rot = ext["rotation"]
  assert "scale" not in ext
  assert set(ext) == {"translation", "rotation"}
  assert len(rot) == 4
  assert math.isclose(math.sqrt(sum(v * v for v in rot)), 1.0, abs_tol=1e-9)
  assert rot == pytest.approx([0.0, 0.0, 0.5 ** 0.5, 0.5 ** 0.5], abs=1e-6)


@pytest.mark.parametrize(
  "bad",
  [
    None,
    [],
    [0, 0, 0],
    [0, 0, 0, 0],
    [1, 0, float("nan"), 0],
    [1, 0, float("inf"), 0],
  ],
)
def test_normalize_quaternion_rejects_invalid(bad):
  with pytest.raises(ValueError):
    normalize_quaternion_xyzw(bad)


def test_rotation_to_euler_accepts_quaternion_or_euler():
  half = 0.5 ** 0.5
  assert rotation_to_euler_xyz_deg([0.0, 0.0, half, half]) == pytest.approx(
    [0.0, 0.0, 90.0], abs=1e-4,
  )
  assert rotation_to_euler_xyz_deg([1.0, 2.0, 3.0]) == [1.0, 2.0, 3.0]


def test_extrinsics_to_euler_translation_round_trip():
  ext = matrix_to_extrinsics(np.eye(4))
  translation, euler = extrinsics_to_euler_translation(ext)
  assert translation == pytest.approx([0.0, 0.0, 0.0])
  assert euler == pytest.approx([0.0, 0.0, 0.0], abs=1e-6)


def test_service_pose_to_rest_fields_never_forwards_quaternion_as_euler():
  half = 0.5 ** 0.5
  translation, euler = service_pose_to_rest_fields({
    "translation": [1.0, 2.0, 3.0],
    "rotation": [0.0, 0.0, half, half],
  })
  assert translation == [1.0, 2.0, 3.0]
  assert len(euler) == 3
  assert euler == pytest.approx([0.0, 0.0, 90.0], abs=1e-4)
  # A quaternion mistaken for Euler would look like ~[0, 0, 0.707].
  assert abs(euler[2] - half) > 10.0


def test_api_error_prefers_public_json_error_field():
  resp = Mock()
  resp.status_code = 409
  resp.json.return_value = {"error": "Cannot delete the default map"}
  resp.text = '{"error": "Cannot delete the default map"}'
  assert SceneClient._api_error_detail(resp) == "Cannot delete the default map"
  assert SceneClient._api_error(resp, "Source map delete failed") == (
    "Source map delete failed (409): Cannot delete the default map"
  )


def test_api_error_falls_back_to_body_text():
  resp = Mock()
  resp.status_code = 500
  resp.json.side_effect = ValueError("not json")
  resp.text = "internal boom"
  assert SceneClient._api_error(resp, "Mapping bundle upload failed") == (
    "Mapping bundle upload failed (500): internal boom"
  )


def test_upload_mapping_bundle_surfaces_public_error(tmp_path, monkeypatch):
  bundle = tmp_path / "bundle.zip"
  bundle.write_bytes(b"PK\x05\x06" + b"\x00" * 18)

  client = SceneClient.__new__(SceneClient)
  client._base = "https://manager.invalid"
  client._http_timeout_s = 5.0
  client._upload_timeout_s = 30.0
  client._sha256_file = lambda path: "a" * 64
  client._upload_request_timeout = lambda path: 30.0

  resp = Mock()
  resp.status_code = 409
  resp.json.return_value = {"error": "Concurrent mapping change; retry the upload"}
  resp.text = '{"error": "Concurrent mapping change; retry the upload"}'
  monkeypatch.setattr(client, "_request_multipart", lambda *a, **k: resp)

  with pytest.raises(RuntimeError, match="Concurrent mapping change; retry the upload"):
    client.upload_mapping_bundle("scene-1", str(bundle), contributor="handheld-01")


def test_get_or_create_camera_registers_unlocked():
  client = SceneClient.__new__(SceneClient)
  client._base = "https://manager.invalid"
  client._http_timeout_s = 5.0
  posted = []

  def _post(url, json=None, timeout=None):
    posted.append({"url": url, "json": json})
    resp = Mock()
    resp.status_code = 201
    resp.json.return_value = {"uid": "handheld-01"}
    resp.text = "{}"
    return resp

  client._session = SimpleNamespace(post=_post)
  client.list_cameras = lambda scene_uid=None: []
  client._camera_present_on_scene = lambda *a, **k: False

  uid = client.get_or_create_camera(
    scene_uid="scene-1",
    sensor_id="handheld-01",
    name="Handheld",
    intrinsics={
      "fx": 600.0, "fy": 600.0, "cx": 320.0, "cy": 240.0,
      "width": 640, "height": 480,
    },
  )
  assert uid == "handheld-01"
  assert posted[0]["json"]["pose_locked"] is POSE_UNLOCKED
  assert "pose_policy" not in posted[0]["json"]
  assert posted[0]["json"]["resolution"] == {"width": 640, "height": 480}


def test_get_or_create_camera_only_missing_repairs_pose_locked():
  client = SceneClient.__new__(SceneClient)
  client._base = "https://manager.invalid"
  client._http_timeout_s = 5.0
  posted = []

  def _post(url, json=None, timeout=None):
    posted.append({"url": url, "json": json})
    resp = Mock()
    resp.status_code = 200
    resp.json.return_value = {"uid": "handheld-01"}
    resp.text = "{}"
    return resp

  client._session = SimpleNamespace(post=_post)
  client.list_cameras = lambda scene_uid=None: [{
    "uid": "handheld-01",
    "sensor_id": "handheld-01",
    "name": "Handheld",
    "scene": "scene-1",
    "pose_locked": POSE_LOCKED,
    "intrinsics": {"fx": 600.0, "fy": 600.0, "cx": 320.0, "cy": 240.0},
  }]

  client.get_or_create_camera(
    scene_uid="scene-1",
    sensor_id="handheld-01",
    name="Handheld",
    intrinsics={"fx": 600.0, "fy": 600.0, "cx": 320.0, "cy": 240.0},
    only_missing=True,
  )
  assert posted == [{
    "url": "https://manager.invalid/api/v1/camera/handheld-01",
    "json": {"scene": "scene-1", "pose_locked": POSE_UNLOCKED},
  }]


def test_camera_matches_requires_pose_locked():
  payload = {
    "name": "cam",
    "scene": "scene-1",
    "pose_locked": POSE_UNLOCKED,
    "intrinsics": {"fx": 1.0, "fy": 1.0, "cx": 1.0, "cy": 1.0},
  }
  existing = {
    "name": "cam",
    "scene": "scene-1",
    "pose_locked": POSE_LOCKED,
    "intrinsics": {"fx": 1.0, "fy": 1.0, "cx": 1.0, "cy": 1.0},
  }
  assert SceneClient._camera_matches(existing, payload) is False
  existing["pose_locked"] = POSE_UNLOCKED
  assert SceneClient._camera_matches(existing, payload) is True
  # Older managers omit the field → treat as unlocked (new-create default).
  # Migrated DBs backfill existing rows as locked and always return the field.
  del existing["pose_locked"]
  assert SceneClient._camera_matches(existing, payload) is True


def _load_detection_worker_module():
  """!Import DetectionWorker when optional runtime deps are present."""
  import importlib.util
  from pathlib import Path

  existing = sys.modules.get("handheld.detection.worker")
  if existing is not None and getattr(existing, "__file__", None):
    return existing
  root = Path(__file__).resolve().parents[1]
  spec = importlib.util.spec_from_file_location(
    "handheld.detection.worker",
    root / "handheld" / "detection" / "worker.py",
  )
  mod = importlib.util.module_from_spec(spec)
  try:
    spec.loader.exec_module(mod)
  except Exception as exc:  # heavy optional deps (open3d / ros) missing
    pytest.skip(f"detection worker not importable here: {exc}")
  sys.modules[spec.name] = mod
  return mod


def test_detection_worker_repairs_unlocked_pose_once(monkeypatch):
  """!After manager migration, detection MQTT must unlock locked cameras."""
  import handheld.map_manager.scenescape_config as ss_cfg

  worker_mod = _load_detection_worker_module()
  DetectionWorker = worker_mod.DetectionWorker

  calls = []

  class _Client:
    def ensure_camera_pose_locked(self, **kwargs):
      calls.append(kwargs)

  worker = DetectionWorker.__new__(DetectionWorker)
  worker._pose_unlocked_key = None
  worker._pose_unlocked_retry_at = 0.0
  worker._camera_id = lambda cfg: "handheld-01"
  # worker binds load_scenescape_config at import; build_scene_client is local.
  monkeypatch.setattr(worker_mod, "load_scenescape_config", lambda: {"scene_uid": "scene-1"})
  monkeypatch.setattr(ss_cfg, "build_scene_client", lambda cfg: _Client())

  worker._ensure_camera_unlocked({}, "scene-1")
  worker._ensure_camera_unlocked({}, "scene-1")  # cached

  assert calls == [{
    "scene_uid": "scene-1",
    "sensor_id": "handheld-01",
    "pose_locked": POSE_UNLOCKED,
  }]
  assert worker._pose_unlocked_key == ("scene-1", "handheld-01")
  assert worker._pose_unlocked_retry_at == 0.0


def test_detection_worker_pose_unlock_repair_backs_off_on_failure(monkeypatch):
  """!Failed repairs must not POST on every detection publish tick."""
  import handheld.map_manager.scenescape_config as ss_cfg

  worker_mod = _load_detection_worker_module()
  DetectionWorker = worker_mod.DetectionWorker

  builds = []

  worker = DetectionWorker.__new__(DetectionWorker)
  worker._pose_unlocked_key = None
  worker._pose_unlocked_retry_at = 0.0
  worker._camera_id = lambda cfg: "handheld-01"
  monkeypatch.setattr(worker_mod, "load_scenescape_config", lambda: {"scene_uid": "scene-1"})

  def _build(_cfg):
    builds.append(1)
    return None

  monkeypatch.setattr(ss_cfg, "build_scene_client", _build)

  worker._ensure_camera_unlocked({}, "scene-1")
  worker._ensure_camera_unlocked({}, "scene-1")  # within cooldown

  assert len(builds) == 1
  assert worker._pose_unlocked_key is None
  assert worker._pose_unlocked_retry_at > 0.0

  # After cooldown, another attempt is allowed.
  worker._pose_unlocked_retry_at = 0.0
  worker._ensure_camera_unlocked({}, "scene-1")
  assert len(builds) == 2
