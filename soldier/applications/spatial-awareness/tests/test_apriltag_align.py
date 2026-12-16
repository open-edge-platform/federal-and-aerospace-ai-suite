# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Unit tests for AprilTag Umeyama Sim(3) alignment."""

import importlib.util
import sys
import types
from pathlib import Path

import numpy as np
import pytest

_ROOT = Path(__file__).resolve().parents[1]


def _load():
  for name in ("handheld", "handheld.map_manager"):
    if name not in sys.modules:
      sys.modules[name] = types.ModuleType(name)
  path = _ROOT / "handheld" / "map_manager" / "apriltag_align.py"
  spec = importlib.util.spec_from_file_location("apriltag_align_under_test", path)
  mod = importlib.util.module_from_spec(spec)
  sys.modules[spec.name] = mod
  spec.loader.exec_module(mod)
  return mod


_mod = _load()
umeyama_sim3 = _mod.umeyama_sim3
solve_from_correspondences = _mod.solve_from_correspondences
points_collinear = _mod.points_collinear
inter_tag_scale_ratio = _mod.inter_tag_scale_ratio
AlignError = _mod.AlignError
cached_tags_match_scene = _mod.cached_tags_match_scene
glb_replace_allowed = _mod.glb_replace_allowed


def _rotz(deg: float) -> np.ndarray:
  th = np.deg2rad(deg)
  c, s = float(np.cos(th)), float(np.sin(th))
  return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def test_points_collinear():
  assert points_collinear([[0, 0, 0], [1, 0, 0], [2, 0, 0]])
  assert not points_collinear([[0, 0, 0], [1, 0, 0], [0, 1, 0]])


def test_umeyama_recovers_known_sim3():
  native = np.array(
    [
      [0.0, 0.0, 0.0],
      [2.0, 0.0, 0.0],
      [0.0, 1.5, 0.0],
      [0.5, 0.5, 1.0],
    ],
    dtype=np.float64,
  )
  s_true = 1.07
  R_true = _rotz(35.0)
  t_true = np.array([1.2, -0.4, 0.8], dtype=np.float64)
  scene = (s_true * (native @ R_true.T)) + t_true

  result = umeyama_sim3(native, scene)
  assert abs(result.scale - s_true) < 1e-6
  assert result.rmse_m < 1e-9
  assert not result.metric_ok  # |1.07-1| > 0.02

  T = result.T_scene_native
  pred = (native @ T[:3, :3].T) + T[:3, 3]
  np.testing.assert_allclose(pred, scene, atol=1e-8)


def test_umeyama_metric_band():
  native = np.array(
    [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
    dtype=np.float64,
  )
  scene = native + np.array([0.1, 0.2, 0.3])
  result = umeyama_sim3(native, scene)
  assert result.metric_ok
  assert abs(result.scale - 1.0) < 1e-6


def test_collinear_raises():
  native = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], dtype=np.float64)
  scene = native + 1.0
  with pytest.raises(AlignError, match="collinear"):
    umeyama_sim3(native, scene)


def test_solve_from_correspondences_sorted_ids():
  pairs = {
    "12": (np.array([0.0, 0.0, 0.0]), np.array([1.0, 0.0, 0.0])),
    "3": (np.array([1.0, 0.0, 0.0]), np.array([2.0, 0.0, 0.0])),
    "7": (np.array([0.0, 1.0, 0.0]), np.array([1.0, 1.0, 0.0])),
    "9": (np.array([0.0, 0.0, 1.0]), np.array([1.0, 0.0, 1.0])),
  }
  result = solve_from_correspondences(pairs)
  assert result.tag_ids == ("12", "3", "7", "9")
  assert result.rmse_m < 1e-9


def test_inter_tag_scale_ratio():
  native = np.array(
    [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 2.0]],
    dtype=np.float64,
  )
  scene = native * 1.25
  assert abs(inter_tag_scale_ratio(native, scene) - 1.25) < 1e-9


def test_too_few_tags():
  with pytest.raises(AlignError, match="≥3"):
    umeyama_sim3([[0, 0, 0], [1, 0, 0]], [[0, 0, 0], [1, 0, 0]])


def test_cached_tags_match_saved_transform():
  native = {
    "1": np.array([0.0, 0.0, 0.0]),
    "2": np.array([1.0, 0.0, 0.0]),
    "3": np.array([0.0, 1.0, 0.2]),
  }
  T = np.eye(4)
  T[:3, 3] = [0.4, -0.2, 1.0]
  scene = {
    tid: (T @ np.array([*xyz, 1.0]))[:3] for tid, xyz in native.items()
  }
  ok, rmse, matched = cached_tags_match_scene(native, T, scene)
  assert matched == 3
  assert ok
  assert rmse < 1e-9
  scene["2"] = scene["2"] + np.array([1.0, 0.0, 0.0])
  ok, _, matched = cached_tags_match_scene(native, T, scene)
  assert matched == 3
  assert not ok


def test_glb_replace_uses_cached_match_without_align_flag():
  native = {"1": [0, 0, 0], "2": [1, 0, 0], "3": [0, 1, 0]}
  meta = {
    "align_source": "floor_cal",
    "T_scene_map": np.eye(4).tolist(),
    "tag_centers_map": native,
  }
  allowed, why = glb_replace_allowed(meta, native)
  assert allowed, why
  shifted = {k: [v[0] + 2, v[1], v[2]] for k, v in native.items()}
  allowed, _ = glb_replace_allowed(meta, shifted)
  assert not allowed


def test_glb_replace_accepts_saved_apriltag_source_without_centers():
  allowed, why = glb_replace_allowed({"align_source": "apriltag+floor"}, {})
  assert allowed, why
  # Scene has tags but this map was never aligned to them.
  allowed, _ = glb_replace_allowed({"align_source": "floor_cal"}, {"1": [0, 0, 0]})
  assert not allowed


def test_glb_replace_without_apriltags_in_scene():
  # No tags anywhere: nothing to align to, floor-cal frame defines the scene.
  allowed, why = glb_replace_allowed({"align_source": "floor_cal"}, {})
  assert allowed, why
  assert "no AprilTags" in why
  # Registry unreadable: don't guess.
  allowed, _ = glb_replace_allowed({"align_source": "floor_cal"}, None)
  assert not allowed
  allowed, _ = glb_replace_allowed({"align_source": "apriltag+floor"}, None)
  assert allowed
