# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import sys
import types
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]


def _load_module(relpath: str, modname: str):
  existing = sys.modules.get(modname)
  if existing is not None and getattr(existing, "__file__", None):
    return existing
  path = _ROOT / relpath
  spec = importlib.util.spec_from_file_location(modname, path)
  mod = importlib.util.module_from_spec(spec)
  sys.modules[modname] = mod
  spec.loader.exec_module(mod)
  return mod


if "handheld.map_manager" not in sys.modules:
  _pkg = types.ModuleType("handheld.map_manager")
  _pkg.__path__ = [str(_ROOT / "handheld" / "map_manager")]
  sys.modules["handheld.map_manager"] = _pkg

_load_module("handheld/map_manager/config.py", "handheld.map_manager.config")
_fc = _load_module(
  "handheld/map_manager/floor_calibrator.py",
  "handheld.map_manager.floor_calibrator",
)
FloorCalibrator = _fc.FloorCalibrator
get_calibrator = _fc.get_calibrator


def _flat_floor_depth(h: int = 240, w: int = 320, z_m: float = 1.2) -> np.ndarray:
  depth = np.full((h, w), z_m, dtype=np.float32)
  return depth


def _identity_map_T_optical() -> np.ndarray:
  return np.eye(4, dtype=np.float64)


def _looking_down_map_T_optical() -> np.ndarray:
  """!Camera pitched down toward a horizontal floor (map z-up)."""
  pitch = np.deg2rad(-85.0)
  c, s = float(np.cos(pitch)), float(np.sin(pitch))
  rot = np.array([
    [1.0, 0.0, 0.0],
    [0.0, c, -s],
    [0.0, s, c],
  ], dtype=np.float64)
  m = np.eye(4, dtype=np.float64)
  m[:3, :3] = rot
  m[:3, 3] = [0.0, 0.0, 1.5]
  return m


def test_floor_cal_rejects_when_not_pointing_at_floor():
  cal = FloorCalibrator()
  depth = _flat_floor_depth()
  up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
  # Level camera — forward ≈ horizontal, not at floor.
  sample = cal.process(depth, _identity_map_T_optical(), (320.0, 320.0, 160.0, 120.0), up)
  assert not sample.pointing_at_floor
  assert not sample.ready


def test_floor_cal_accumulates_on_flat_floor():
  cal = FloorCalibrator()
  depth = _flat_floor_depth()
  intr = (320.0, 320.0, 160.0, 120.0)
  pose = _looking_down_map_T_optical()
  ready = False
  sample = None
  for _ in range(20):
    # No IMU in unit test — skip tilt gating, exercise plane fit + stability.
    sample = cal.process(depth, pose, intr, None)
    ready = sample.ready
    if ready:
      break
  assert ready
  assert sample is not None
  assert sample.confidence >= 0.62
  align = cal.alignment_matrix(sample.normal_map)
  assert align.shape == (4, 4)
  np.testing.assert_allclose(align[3, :], [0, 0, 0, 1], atol=1e-9)


def test_floor_cal_alignment_includes_translation():
  """!Alignment matrix must shift a floor at known height so it ends up at z=0."""
  cal = FloorCalibrator()
  floor_height = 0.85   # floor is 0.85 m "above" the reference origin
  depth = _flat_floor_depth(z_m=floor_height)
  intr = (320.0, 320.0, 160.0, 120.0)
  pose = _looking_down_map_T_optical()
  for _ in range(20):
    s = cal.process(depth, pose, intr, None)
    if s.ready:
      break
  assert s.ready
  mat = cal.alignment_matrix(s.normal_map)
  # A point known to be on the floor plane: back-project depth at image centre.
  h, w = 240, 320
  z_m = float(depth[h // 2, w // 2])
  rot = pose[:3, :3]
  t   = pose[:3, 3]
  fx, fy, cx, cy = intr
  px = (w // 2 - cx) * z_m / fx
  py = (h // 2 - cy) * z_m / fy
  pt_cam = np.array([px, py, z_m, 1.0])
  pt_ref = np.dot(pose, pt_cam)
  pt_display = np.dot(mat, pt_ref)
  # After alignment, that floor point should be at z ≈ 0.
  np.testing.assert_allclose(pt_display[2], 0.0, atol=0.12)


def test_get_calibrator_singleton():
  assert get_calibrator() is get_calibrator()


def _tap_pixel_point(depth, pose, intr, u, v):
  fx, fy, cx, cy = intr
  h, w = depth.shape
  px, py = int(round(u * (w - 1))), int(round(v * (h - 1)))
  z = float(depth[py, px])
  pt_cam = np.array([(px - cx) * z / fx, (py - cy) * z / fy, z, 1.0])
  return np.dot(pose, pt_cam)[:3]


def test_floor_tap_locks_plane_and_sets_origin():
  """!A tap on flat floor locks immediately; the tapped point becomes (0,0,0)."""
  cal = FloorCalibrator()
  depth = _flat_floor_depth(z_m=1.1)
  intr = (320.0, 320.0, 160.0, 120.0)
  pose = _looking_down_map_T_optical()
  uv = (0.3, 0.7)
  s = cal.process_tap(depth, pose, intr, uv, None)
  assert s.ready, s.hint
  assert s.origin_map is not None
  mat = cal.alignment_matrix_at(s.normal_map, s.origin_map)
  tapped = _tap_pixel_point(depth, pose, intr, *uv)
  np.testing.assert_allclose(np.dot(mat, np.append(tapped, 1.0))[:3], 0.0, atol=0.02)
  # Any other floor pixel must land on z=0 too.
  other = _tap_pixel_point(depth, pose, intr, 0.8, 0.4)
  np.testing.assert_allclose(np.dot(mat, np.append(other, 1.0))[2], 0.0, atol=0.02)


def test_floor_tap_rejects_no_depth():
  cal = FloorCalibrator()
  depth = np.zeros((240, 320), dtype=np.float32)
  s = cal.process_tap(depth, _looking_down_map_T_optical(), (320.0, 320.0, 160.0, 120.0), (0.5, 0.5), None)
  assert not s.ready
  assert "depth" in s.hint.lower()
