# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""SceneFrame unit tests — import the real module (no sys.modules stubs)."""

import numpy as np

from handheld.map_manager.scene_frame import SceneFrame, sync_scene_frame_meta


class _FakeStore:
  def __init__(self):
    self._meta = {}
    self._align = np.eye(4)

  @property
  def meta(self):
    return dict(self._meta)

  def map_frame_align_matrix(self):
    return self._align.copy()

  def set_map_frame_align(self, mat):
    self._align = np.asarray(mat, dtype=np.float64).reshape(4, 4)
    self._meta["map_frame_align"] = self._align.tolist()


def test_sync_scene_frame_meta_aliases():
  meta = {"map_frame_align": np.eye(4).tolist()}
  sync_scene_frame_meta(meta)
  assert "T_scene_map" in meta
  assert meta["T_scene_map"] == meta["map_frame_align"]


def test_map_to_scene_pose():
  store = _FakeStore()
  sf = SceneFrame(store)
  T = np.eye(4)
  T[2, 3] = 1.5
  sf.lock_from_floor_cal(T)
  map_pose = np.eye(4)
  map_pose[0, 3] = 2.0
  scene_pose = sf.map_to_scene_pose(map_pose)
  assert abs(scene_pose[0, 3] - 2.0) < 1e-6
  assert abs(scene_pose[2, 3] - 1.5) < 1e-6
  assert sf.is_frozen()


def test_frozen_after_floor_cal():
  store = _FakeStore()
  sf = SceneFrame(store)
  assert not sf.is_frozen()
  sf.lock_from_floor_cal(np.eye(4))
  assert sf.is_frozen()
