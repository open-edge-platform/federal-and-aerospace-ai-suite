# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

o3d = pytest.importorskip("open3d")

_ROOT = Path(__file__).resolve().parents[1]
_MESH_UTIL = _ROOT / "handheld" / "map_manager" / "mesh_util.py"
_spec = importlib.util.spec_from_file_location("mesh_util_under_test", _MESH_UTIL)
mesh_util = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = mesh_util
_spec.loader.exec_module(mesh_util)


def _box_mesh(z_top: float) -> o3d.geometry.TriangleMesh:
  mesh = o3d.geometry.TriangleMesh.create_box(width=1.0, height=1.0, depth=z_top)
  mesh.translate([-0.5, -0.5, 0.0])
  return mesh


def test_crop_drops_vertices_above_mapped_points():
  pts = np.array(
    [[x, y, 0.5] for x in (-0.4, 0.4) for y in (-0.4, 0.4)],
    dtype=np.float64,
  )
  mesh = _box_mesh(2.0)
  cropped = mesh_util.crop_mesh_to_points(
    mesh,
    pts,
    max_vertex_distance=0.75,
    preferred_up=np.array([0.0, 0.0, 1.0]),
    height_margin=0.0,
  )
  zs = np.asarray(cropped.vertices)[:, 2]
  assert len(zs) > 0
  assert float(zs.max()) <= 0.5 + 0.03


def test_crop_clips_dome_above_floor_points():
  xs = np.linspace(-0.5, 0.5, 6)
  ys = np.linspace(-0.5, 0.5, 6)
  pts = np.array([[x, y, 0.0] for x in xs for y in ys], dtype=np.float64)
  mesh = _box_mesh(1.5)
  cropped = mesh_util.crop_mesh_to_points(
    mesh,
    pts,
    max_vertex_distance=0.5,
    preferred_up=np.array([0.0, 0.0, 1.0]),
    height_margin=0.02,
  )
  zs = np.asarray(cropped.vertices)[:, 2]
  assert len(zs) > 0
  assert float(zs.max()) <= 0.03


def test_crop_drops_vertices_far_from_cloud():
  pts = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0]], dtype=np.float64)
  mesh = o3d.geometry.TriangleMesh()
  mesh.vertices = o3d.utility.Vector3dVector(
    [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0], [5.0, 5.0, 5.0]]
  )
  mesh.triangles = o3d.utility.Vector3iVector([[0, 1, 2], [0, 1, 3]])
  cropped = mesh_util.crop_mesh_to_points(
    mesh, pts, max_vertex_distance=0.2, preferred_up=None,
  )
  verts = np.asarray(cropped.vertices)
  assert np.all(np.linalg.norm(verts, axis=1) < 1.0)


def test_crop_keeps_vertices_slightly_above_floor():
  xs = np.linspace(-0.4, 0.4, 5)
  ys = np.linspace(-0.4, 0.4, 5)
  pts = np.array([[x, y, 0.0] for x in xs for y in ys], dtype=np.float64)
  mesh = o3d.geometry.TriangleMesh()
  mesh.vertices = o3d.utility.Vector3dVector(
    [[-0.2, -0.2, 0.05], [0.2, -0.2, 0.05], [0.0, 0.2, 0.05]]
  )
  mesh.triangles = o3d.utility.Vector3iVector([[0, 1, 2]])
  cropped = mesh_util.crop_mesh_to_points(
    mesh,
    pts,
    max_vertex_distance=0.30,
    preferred_up=np.array([0.0, 0.0, 1.0]),
    height_margin=0.12,
  )
  assert len(cropped.vertices) == 3


def test_crop_keeps_vertices_in_unoccupied_cells():
  pts = np.array([[0.0, 0.0, 0.0], [0.05, 0.0, 0.0], [0.0, 0.05, 0.0]], dtype=np.float64)
  mesh = o3d.geometry.TriangleMesh()
  mesh.vertices = o3d.utility.Vector3dVector(
    [[0.0, 0.0, 0.0], [0.4, 0.0, 0.0], [0.0, 0.4, 0.0]]
  )
  mesh.triangles = o3d.utility.Vector3iVector([[0, 1, 2]])
  cropped = mesh_util.crop_mesh_to_points(
    mesh,
    pts,
    max_vertex_distance=0.0,
    preferred_up=np.array([0.0, 0.0, 1.0]),
    height_margin=0.12,
  )
  assert len(cropped.vertices) == 3


def test_fill_mesh_holes_adds_triangles():
  mesh = o3d.geometry.TriangleMesh.create_box(width=1.0, height=1.0, depth=1.0)
  tris = np.asarray(mesh.triangles)
  mesh.triangles = o3d.utility.Vector3iVector(np.delete(tris, 0, axis=0))
  mesh.remove_unreferenced_vertices()
  before = len(mesh.triangles)
  filled = mesh_util.fill_mesh_holes(mesh, hole_radius=2.0)
  assert len(filled.triangles) >= before


def test_fill_mesh_holes_skips_large_openings():
  mesh = o3d.geometry.TriangleMesh.create_box(width=1.0, height=1.0, depth=1.0)
  tris = np.asarray(mesh.triangles)
  mesh.triangles = o3d.utility.Vector3iVector(np.delete(tris, 0, axis=0))
  mesh.remove_unreferenced_vertices()
  before = len(mesh.triangles)
  filled = mesh_util.fill_mesh_holes(mesh, hole_radius=0.25)
  assert len(filled.triangles) == before

