# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Recall must not succeed by swapping a mesh when the shared map is unusable."""

import importlib.util
import sqlite3
import sys
import types
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]


def _ensure_pkg(name: str, path: Path):
  if name not in sys.modules:
    pkg = types.ModuleType(name)
    pkg.__path__ = [str(path)]
    pkg.__package__ = name
    sys.modules[name] = pkg
  return sys.modules[name]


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


def _load_recall_modules():
  existing = sys.modules.get("handheld.map_manager")
  if existing is not None and getattr(existing, "__file__", None):
    from handheld.map_manager import config as cfg
    from handheld.map_manager import mapping_bundle as mb
    from handheld.map_manager import scenescape_sync as sync
    return cfg, mb, sync
  _ensure_pkg("handheld", _ROOT / "handheld")
  _ensure_pkg("handheld.map_manager", _ROOT / "handheld" / "map_manager")
  _ensure_pkg("handheld.detection", _ROOT / "handheld" / "detection")
  if "handheld.map_manager.map_manager" not in sys.modules:
    mm = types.ModuleType("handheld.map_manager.map_manager")
    mm.get_manager = lambda: SimpleNamespace()
    sys.modules["handheld.map_manager.map_manager"] = mm
  if "handheld.detection.config" not in sys.modules:
    det = types.ModuleType("handheld.detection.config")
    det.DETECTION_CONFIG = ""
    det.load_detection_config = lambda: {}
    sys.modules["handheld.detection.config"] = det
  cfg = _load_module("handheld/map_manager/config.py", "handheld.map_manager.config")
  mb = _load_module(
    "handheld/map_manager/mapping_bundle.py",
    "handheld.map_manager.mapping_bundle",
  )
  _load_module(
    "handheld/map_manager/scenescape_config.py",
    "handheld.map_manager.scenescape_config",
  )
  sync = _load_module(
    "handheld/map_manager/scenescape_sync.py",
    "handheld.map_manager.scenescape_sync",
  )
  return cfg, mb, sync


config, mapping_bundle, scenescape_sync = _load_recall_modules()


def _write_rtabmap_db(path, *, nodes=2, words=4):
  with sqlite3.connect(path) as db:
    db.execute("CREATE TABLE Node (id INTEGER PRIMARY KEY)")
    db.execute("CREATE TABLE Word (id INTEGER PRIMARY KEY)")
    db.executemany("INSERT INTO Node (id) VALUES (?)", [(i,) for i in range(1, nodes + 1)])
    db.executemany("INSERT INTO Word (id) VALUES (?)", [(i,) for i in range(1, words + 1)])
    db.commit()


def _write_bundle(zip_path, db_path, extra=None):
  with zipfile.ZipFile(zip_path, "w") as zf:
    zf.write(db_path, "rtabmap.db")
    for name, data in (extra or {}).items():
      zf.writestr(name, data)


def _patch_map_paths(monkeypatch, tmp_path):
  map_dir = tmp_path / "map"
  data_root = tmp_path / "data"
  map_dir.mkdir(parents=True, exist_ok=True)
  data_root.mkdir(parents=True, exist_ok=True)
  monkeypatch.setattr(config, "MAP_DIR", str(map_dir))
  monkeypatch.setattr(config, "DATA_ROOT", str(data_root))
  monkeypatch.setattr(config, "RTABMAP_DB", str(data_root / "rtabmap.db"))
  monkeypatch.setattr(config, "BASELINE_POINTS", str(map_dir / "baseline_points.bin"))
  monkeypatch.setattr(config, "BASELINE_COLORS", str(map_dir / "baseline_colors.bin"))
  monkeypatch.setattr(config, "BASELINE_META", str(map_dir / "baseline_meta.json"))
  monkeypatch.setattr(config, "BASELINE_GLB", str(map_dir / "baseline.glb"))
  monkeypatch.setattr(config, "MAP_COLORS", str(map_dir / "map_colors.json"))
  monkeypatch.setattr(config, "MAPPING_BUNDLE_ZIP", str(map_dir / "mapping_bundle.zip"))
  return map_dir, data_root


def _link_scene(monkeypatch, client):
  monkeypatch.setattr(
    scenescape_sync,
    "load_scenescape_config",
    lambda: {"url": "https://scenescape.example", "scene_uid": "scene-1"},
  )
  monkeypatch.setattr(scenescape_sync, "build_scene_client", lambda cfg: client)


class _Client:
  def __init__(self, *, bundle_src: Path | None = None, mesh_bytes: bytes = b"NEW-MESH"):
    self.bundle_src = bundle_src
    self.mesh_bytes = mesh_bytes
    self.download_map_calls = []
    self.get_scene_calls = []

  def get_scene(self, scene_uid):
    self.get_scene_calls.append(scene_uid)
    return {"uid": scene_uid}

  def download_mapping_bundle(self, scene_uid, dest_path, method="rtabmap"):
    if self.bundle_src is None:
      return False
    Path(dest_path).write_bytes(self.bundle_src.read_bytes())
    return True

  def download_map(self, scene_uid, dest_path):
    self.download_map_calls.append((scene_uid, dest_path))
    Path(dest_path).write_bytes(self.mesh_bytes)


def test_recall_fails_when_shared_bundle_is_not_reusable(tmp_path, monkeypatch):
  map_dir, data_root = _patch_map_paths(monkeypatch, tmp_path)
  local_db = data_root / "rtabmap.db"
  local_glb = map_dir / "baseline.glb"
  local_db.write_bytes(b"local-slam-db")
  local_glb.write_bytes(b"local-mesh")

  bad_db = tmp_path / "bad.db"
  bundle = tmp_path / "bad.zip"
  _write_rtabmap_db(bad_db, nodes=2, words=0)
  _write_bundle(bundle, bad_db, extra={"baseline.glb": b"shared-mesh"})

  client = _Client(bundle_src=bundle)
  _link_scene(monkeypatch, client)
  monkeypatch.setattr(scenescape_sync, "get_manager", lambda: SimpleNamespace(
    reload_baseline_from_disk=lambda: (_ for _ in ()).throw(AssertionError("must not reload")),
  ))

  ok, msg = scenescape_sync.pull_scene_map()

  assert ok is False
  assert "shared map is not reusable" in msg
  assert "no visual words" in msg
  assert client.download_map_calls == []
  assert local_db.read_bytes() == b"local-slam-db"
  assert local_glb.read_bytes() == b"local-mesh"


def test_recall_fails_when_scene_has_no_bundle(tmp_path, monkeypatch):
  map_dir, data_root = _patch_map_paths(monkeypatch, tmp_path)
  local_db = data_root / "rtabmap.db"
  local_glb = map_dir / "baseline.glb"
  local_db.write_bytes(b"local-slam-db")
  local_glb.write_bytes(b"local-mesh")

  client = _Client(bundle_src=None)
  _link_scene(monkeypatch, client)

  ok, msg = scenescape_sync.pull_scene_map()

  assert ok is False
  assert "no shared mapping bundle" in msg
  assert client.download_map_calls == []
  assert local_db.read_bytes() == b"local-slam-db"
  assert local_glb.read_bytes() == b"local-mesh"


def test_recall_fails_when_bundle_download_errors(tmp_path, monkeypatch):
  map_dir, data_root = _patch_map_paths(monkeypatch, tmp_path)
  local_glb = map_dir / "baseline.glb"
  local_glb.write_bytes(b"local-mesh")

  class _Boom(_Client):
    def download_mapping_bundle(self, scene_uid, dest_path, method="rtabmap"):
      raise RuntimeError("connection reset")

  client = _Boom()
  _link_scene(monkeypatch, client)

  ok, msg = scenescape_sync.pull_scene_map()

  assert ok is False
  assert "connection reset" in msg
  assert client.download_map_calls == []
  assert local_glb.read_bytes() == b"local-mesh"


def test_recall_uses_scene_mesh_when_shared_map_is_reusable(tmp_path, monkeypatch):
  map_dir, data_root = _patch_map_paths(monkeypatch, tmp_path)
  good_db = tmp_path / "good.db"
  bundle = tmp_path / "good.zip"
  _write_rtabmap_db(good_db, nodes=3, words=6)
  _write_bundle(bundle, good_db)

  client = _Client(bundle_src=bundle)
  _link_scene(monkeypatch, client)
  reloaded = []
  frame = SimpleNamespace(T_scene_map=lambda: np.eye(4))
  monkeypatch.setattr(scenescape_sync, "get_manager", lambda: SimpleNamespace(
    reload_baseline_from_disk=lambda: reloaded.append(True),
    scene_frame=lambda: frame,
  ))

  ok, msg = scenescape_sync.pull_scene_map()

  assert ok is True
  assert "mesh recalled" in msg
  # Mesh is downloaded to a temp path, then rewritten into the local map frame.
  assert len(client.download_map_calls) == 1
  assert client.download_map_calls[0][0] == "scene-1"
  assert reloaded  # reload before frame rewrite and again after install
  assert (map_dir / "baseline.glb").read_bytes() == client.mesh_bytes
  assert (data_root / "rtabmap.db").is_file()
