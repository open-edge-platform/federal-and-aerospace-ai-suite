# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import numpy as np
import pytest

from handheld.glb_export.coordinate_frames import (
  floor_align_matrix,
  map_from_scene_matrix,
  z_up_scene_placement,
)


def _rotate_x_deg(deg: float) -> np.ndarray:
  theta = np.deg2rad(deg)
  c, s = float(np.cos(theta)), float(np.sin(theta))
  return np.array(
    [
      [1.0, 0.0, 0.0, 0.0],
      [0.0, c, -s, 0.0],
      [0.0, s, c, 0.0],
      [0.0, 0.0, 0.0, 1.0],
    ],
    dtype=np.float64,
  )


def test_map_from_scene_matrix_inverts_alignment():
  T = np.eye(4, dtype=np.float64)
  T[:3, :3] = _rotate_x_deg(12)[:3, :3] * 0.96
  T[:3, 3] = [0.2, -0.4, 1.1]
  back = map_from_scene_matrix(T)
  point = np.array([1.5, 2.0, 0.3, 1.0])
  np.testing.assert_allclose(back @ (T @ point), point, atol=1e-9)


def test_map_from_scene_matrix_identity_when_unset():
  np.testing.assert_allclose(map_from_scene_matrix(None), np.eye(4))
  np.testing.assert_allclose(map_from_scene_matrix(np.eye(4)), np.eye(4))


def test_z_up_scene_placement_is_zero_rotation(tmp_path):
  trimesh = pytest.importorskip("trimesh")
  mesh = trimesh.creation.box(extents=[2.0, 4.0, 0.2])
  path = tmp_path / "floor.glb"
  mesh.export(path)
  meta = z_up_scene_placement(str(path))
  assert meta["mesh_rotation"] == [0.0, 0.0, 0.0]
  assert meta["mesh_scale"] == [1.0, 1.0, 1.0]
  np.testing.assert_allclose(
    meta["mesh_translation"],
    [0.0, 0.0, 0.0],
    atol=1e-6,
  )


def test_floor_align_levels_tilted_box():
  trimesh = pytest.importorskip("trimesh")
  """A thin box tilted 45° about X should level so +Z is up."""
  mesh = trimesh.creation.box(extents=[4.0, 4.0, 0.2])
  mesh.apply_transform(_rotate_x_deg(45.0))
  align = floor_align_matrix(mesh)
  mesh.apply_transform(align)
  normal = mesh.facets_normal
  up = np.array([0.0, 0.0, 1.0])
  dots = normal @ up
  dominant = float(np.max(np.abs(dots)))
  assert dominant > 0.95
