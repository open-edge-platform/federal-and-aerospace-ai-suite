# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Scene-frame level/snap decision and tag placement with a locked floor."""

import numpy as np

from handheld.map_manager import config
from handheld.map_manager.floor_level import angle_deg, level_scene_frame
from handheld.map_manager.gravity_estimator import GravityEstimator
from handheld.map_manager.tag_placement import place_tags


def _rot_x(deg):
  a = np.radians(deg)
  c, s = np.cos(a), np.sin(a)
  return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], dtype=np.float64)


def _rot_y(deg):
  a = np.radians(deg)
  c, s = np.cos(a), np.sin(a)
  return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], dtype=np.float64)


def _tilted(deg, about="y"):
  R = _rot_y(deg) if about == "y" else _rot_x(deg)
  return R @ np.array([0.0, 0.0, 1.0])


def test_assume_level_uses_floor_normal_and_reports_tilt():
  floor_n = _tilted(4.0)
  res = level_scene_frame(floor_n, [1.0, 2.0, 0.3], [0, 0, 1], assume_level=True, snap_deg=2.0)
  assert res.mode == "assume_level" and res.level
  assert abs(res.tilt_deg - 4.0) < 1e-6
  # Floor normal maps to scene +Z; origin to (0,0,0).
  np.testing.assert_allclose(res.T_scene_map[:3, :3] @ floor_n, [0, 0, 1], atol=1e-9)
  np.testing.assert_allclose((res.T_scene_map @ [1.0, 2.0, 0.3, 1.0])[:3], 0.0, atol=1e-9)


def test_snap_within_angle_treats_floor_as_level():
  floor_n = _tilted(1.2)
  res = level_scene_frame(floor_n, np.zeros(3), [0, 0, 1], assume_level=False, snap_deg=2.0)
  assert res.mode == "snapped" and res.level
  np.testing.assert_allclose(res.T_scene_map[:3, :3] @ floor_n, [0, 0, 1], atol=1e-9)
  np.testing.assert_allclose(res.floor_normal_scene, [0, 0, 1])


def test_slope_beyond_snap_uses_gravity_and_publishes_tilted_floor():
  floor_n = _tilted(5.0)
  g = np.array([0.0, 0.0, 1.0])
  res = level_scene_frame(floor_n, [0.5, 0.0, 0.0], g, assume_level=False, snap_deg=2.0)
  assert res.mode == "sloped" and not res.level
  # Gravity is scene +Z; the floor normal is 5° off it in scene frame.
  np.testing.assert_allclose(res.T_scene_map[:3, :3] @ g, [0, 0, 1], atol=1e-9)
  assert abs(angle_deg(res.floor_normal_scene, [0, 0, 1]) - 5.0) < 1e-6
  assert res.meta["floor_level"] is False
  assert abs(res.meta["floor_tilt_deg"] - 5.0) < 0.01
  # Origin still at (0,0,0) and on the tilted floor plane (d = 0).
  np.testing.assert_allclose((res.T_scene_map @ [0.5, 0.0, 0.0, 1.0])[:3], 0.0, atol=1e-9)


def test_gravity_sign_is_resolved_toward_floor_normal():
  res = level_scene_frame([0, 0, 1], np.zeros(3), [0, 0, -1], assume_level=False, snap_deg=2.0)
  assert res.tilt_deg < 1e-6 and res.mode == "snapped"


def test_no_gravity_falls_back_to_floor_normal():
  res = level_scene_frame(_tilted(3), np.zeros(3), None, assume_level=False, snap_deg=2.0)
  assert res.mode == "no_gravity" and res.level and res.tilt_deg is None


def test_gravity_ema_follows_recent_samples(monkeypatch):
  monkeypatch.setattr(config, "IMU_GRAVITY_EMA_SAMPLES", 20)
  est = GravityEstimator()
  for _ in range(200):
    est.add_sample([0.0, 0.0, 1.0])
  # Direction changes (e.g. odom frame correction): a session-long mean would
  # need 200 more samples to move halfway; the EMA gets there in ~14.
  for _ in range(60):
    est.add_sample(_tilted(10.0))
  assert angle_deg(est.map_up_vector(), _tilted(10.0)) < 1.0


def test_gravity_walking_accelerations_average_out():
  rng = np.random.default_rng(0)
  est = GravityEstimator()
  g = np.array([0.0, 0.0, 9.81])
  for _ in range(2000):
    a = g + rng.normal(0.0, 1.5, 3)   # map-frame jitter from walking (~9° per sample)
    est.add_sample(a / np.linalg.norm(a))
  assert angle_deg(est.map_up_vector(), [0, 0, 1]) < 2.0


def test_level_floor_settings_defaults_and_env(monkeypatch):
  from handheld import app_settings as s
  monkeypatch.delenv("SCENESCAPE_ASSUME_LEVEL_FLOOR", raising=False)
  monkeypatch.delenv("SCENESCAPE_FLOOR_SNAP_DEG", raising=False)
  assert s.assume_level_floor({}) is True
  assert s.floor_snap_deg({}) == 2.0
  assert s.assume_level_floor({"assume_level_floor": False}) is False
  assert s.floor_snap_deg({"floor_snap_deg": 99}) == s.FLOOR_SNAP_MAX_DEG
  assert s.floor_snap_deg({"floor_snap_deg": "nope"}) == 2.0
  monkeypatch.setenv("SCENESCAPE_ASSUME_LEVEL_FLOOR", "0")
  monkeypatch.setenv("SCENESCAPE_FLOOR_SNAP_DEG", "3.5")
  assert s.assume_level_floor({"assume_level_floor": True}) is False
  assert s.floor_snap_deg({"floor_snap_deg": 1.0}) == 3.5


def test_place_tags_leader_uses_locked_floor_and_keeps_sloped_tags():
  # Floor sloped 4° about y: tags 3 m apart differ by ~21 cm in z, which the
  # old single-plane-through-tags path with a +Z preference rejected.
  n = _tilted(4.0)
  origin = np.zeros(3)
  res = level_scene_frame(n, origin, [0, 0, 1], assume_level=False, snap_deg=2.0)
  def on_floor(x, y):
    p = np.array([x, y, 0.0])
    return p - n * float(np.dot(p, n))
  centers = {
    "1": on_floor(0.5, 0.0), "2": on_floor(3.0, 0.5), "3": on_floor(1.0, 2.5),
    "table": on_floor(1.5, 1.5) + n * 0.6,
  }
  mesh = np.array([[-1, -1, -1], [5, 5, 2]], dtype=np.float64)
  out = place_tags({}, mesh, scene_markers={}, floor_plane=(n, origin, res.T_scene_map),
                   centers=centers)
  assert out.T_scene_map is not None and out.seed
  assert set(out.centers_map) == {"1", "2", "3"}
  # Scene +Z is gravity, so the sloped tags are at different scene heights.
  zs = [out.centers_scene[k][2] for k in ("1", "2", "3")]
  assert max(zs) - min(zs) > 0.1
