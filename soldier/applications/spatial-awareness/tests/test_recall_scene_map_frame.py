# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Recalling the scene mesh must store it in the local map frame, not the scene frame."""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

trimesh = pytest.importorskip("trimesh")

from handheld.map_manager import config, scenescape_sync


def _rot_x(deg):
  t = np.deg2rad(deg)
  c, s = np.cos(t), np.sin(t)
  m = np.eye(4)
  m[1, 1], m[1, 2], m[2, 1], m[2, 2] = c, -s, s, c
  return m


def _recall(monkeypatch, tmp_path, T_scene_map):
  scene_glb = tmp_path / "scene.glb"
  trimesh.creation.box(extents=(2.0, 3.0, 0.2)).export(scene_glb)
  monkeypatch.setattr(config, "BASELINE_GLB", str(tmp_path / "baseline.glb"))

  class Client:
    def get_scene(self, uid):
      return {"uid": uid}

    def download_mapping_bundle(self, uid, dest, *, method):
      return True

    def download_map(self, uid, dest):
      dest_path = str(dest)
      with open(scene_glb, "rb") as src, open(dest_path, "wb") as dst:
        dst.write(src.read())

  frame = SimpleNamespace(T_scene_map=lambda: T_scene_map)
  manager = SimpleNamespace(reload_baseline_from_disk=lambda: None, scene_frame=lambda: frame)
  monkeypatch.setattr(scenescape_sync, "load_scenescape_config", lambda: {"scene_uid": "scene-1"})
  monkeypatch.setattr(scenescape_sync, "build_scene_client", lambda cfg: Client())
  monkeypatch.setattr(scenescape_sync, "get_manager", lambda: manager)
  monkeypatch.setattr(scenescape_sync, "pull_mapping_bundle_from_scenescape",
                      lambda uid, client: (True, "bundle ok"))

  ok, msg = scenescape_sync.pull_scene_map()
  assert ok, msg
  assert "mesh recalled" in msg
  return trimesh.load(scene_glb, force="mesh"), trimesh.load(config.BASELINE_GLB, force="mesh")


def test_recall_stores_scene_mesh_in_local_map_frame(monkeypatch, tmp_path):
  T = _rot_x(151.0)
  T[:3, 3] = [-0.12, -0.41, 0.61]
  scene_mesh, local_mesh = _recall(monkeypatch, tmp_path, T)

  # The viewer applies T_scene_map to the local baseline; that must reproduce
  # the scene-frame mesh exactly, i.e. the stored file is inv(T) * mesh.
  shown = (T[:3, :3] @ local_mesh.vertices.T).T + T[:3, 3]
  np.testing.assert_allclose(np.sort(shown, axis=0), np.sort(scene_mesh.vertices, axis=0), atol=1e-4)
  # Sanity: the raw local file is NOT the scene-frame mesh (it was converted).
  assert not np.allclose(np.sort(local_mesh.vertices, axis=0), np.sort(scene_mesh.vertices, axis=0), atol=1e-3)


def test_recall_with_identity_alignment_stores_mesh_unchanged(monkeypatch, tmp_path):
  scene_mesh, local_mesh = _recall(monkeypatch, tmp_path, np.eye(4))
  np.testing.assert_allclose(np.sort(local_mesh.vertices, axis=0), np.sort(scene_mesh.vertices, axis=0), atol=1e-6)


def test_repeated_shared_mesh_downloads_preserve_device_contribution(monkeypatch, tmp_path):
  pytest.importorskip("open3d")
  from handheld.map_manager import apriltag_align

  baseline = tmp_path / "baseline.glb"
  baseline.write_bytes(b"linux-device-mesh")
  scene_mesh = tmp_path / "scene.glb"
  trimesh.creation.box(extents=(2.0, 3.0, 0.2)).export(scene_mesh)
  monkeypatch.setattr(config, "MAP_DIR", str(tmp_path))
  monkeypatch.setattr(config, "BASELINE_GLB", str(baseline))

  class Client:
    def get_scene(self, uid):
      return {"uid": uid, "map": "scene.glb"}

    def list_calibration_markers(self, uid):
      return []

    def download_map(self, uid, dest):
      Path(dest).write_bytes(scene_mesh.read_bytes())

  frame = SimpleNamespace(T_scene_map=lambda: np.eye(4))
  manager = SimpleNamespace(reload_baseline_from_disk=lambda: None, scene_frame=lambda: frame)
  monkeypatch.setattr(scenescape_sync, "load_scenescape_config", lambda: {"scene_uid": "scene-1"})
  monkeypatch.setattr(scenescape_sync, "build_scene_client", lambda cfg: Client())
  from handheld.map_manager import map_manager
  monkeypatch.setattr(map_manager, "get_manager", lambda: manager)
  monkeypatch.setattr(apriltag_align, "glb_replace_allowed", lambda meta, markers: (True, "aligned"))

  for _ in range(2):
    ok, msg = scenescape_sync.install_scene_glb_locally()
    assert ok, msg
    assert baseline.with_name("contributor.glb").read_bytes() == b"linux-device-mesh"
    np.testing.assert_allclose(
      trimesh.load(baseline, force="mesh").bounds,
      trimesh.load(scene_mesh, force="mesh").bounds,
    )
