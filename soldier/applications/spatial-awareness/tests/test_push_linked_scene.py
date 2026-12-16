# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Send Map to an already-linked scene must skip an existing handheld camera."""

import importlib.util
import sqlite3
import sys
import types
from pathlib import Path
from types import SimpleNamespace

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


def _load_sync_modules():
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


config, mapping_bundle, scenescape_sync = _load_sync_modules()


def _write_rtabmap_db(path, *, nodes=2, words=4):
  with sqlite3.connect(path) as db:
    db.execute("CREATE TABLE Node (id INTEGER PRIMARY KEY)")
    db.execute("CREATE TABLE Word (id INTEGER PRIMARY KEY)")
    db.executemany("INSERT INTO Node (id) VALUES (?)", [(i,) for i in range(1, nodes + 1)])
    db.executemany("INSERT INTO Word (id) VALUES (?)", [(i,) for i in range(1, words + 1)])
    db.commit()


def _patch_map_paths(monkeypatch, tmp_path):
  map_dir = tmp_path / "map"
  data_root = tmp_path / "data"
  map_dir.mkdir(parents=True, exist_ok=True)
  data_root.mkdir(parents=True, exist_ok=True)
  glb = map_dir / "baseline.glb"
  glb.write_bytes(b"fake-glb")
  # Bundle contents follow the device's SLAM backend; these tests are rtabmap.db based.
  from handheld import app_settings
  monkeypatch.setattr(app_settings, "load_app_settings", lambda: {"slam_backend": "rtabmap"})
  monkeypatch.setattr(config, "MAP_DIR", str(map_dir))
  monkeypatch.setattr(config, "DATA_ROOT", str(data_root))
  monkeypatch.setattr(config, "RTABMAP_DB", str(data_root / "rtabmap.db"))
  monkeypatch.setattr(config, "BASELINE_POINTS", str(map_dir / "baseline_points.bin"))
  monkeypatch.setattr(config, "BASELINE_COLORS", str(map_dir / "baseline_colors.bin"))
  monkeypatch.setattr(config, "BASELINE_META", str(map_dir / "baseline_meta.json"))
  monkeypatch.setattr(config, "BASELINE_GLB", str(glb))
  monkeypatch.setattr(config, "MAP_COLORS", str(map_dir / "map_colors.json"))
  monkeypatch.setattr(config, "MAPPING_BUNDLE_ZIP", str(map_dir / "mapping_bundle.zip"))
  return glb, data_root / "rtabmap.db"


class _Client:
  def __init__(self, *, camera_present=True):
    self.camera_present = camera_present
    self.get_or_create_calls = []
    self.upload_map_calls = []
    self.upload_bundle_calls = []

  def get_scene(self, scene_uid):
    return {"uid": scene_uid}

  def camera_on_scene(self, scene_uid, sensor_id):
    return self.camera_present

  def upload_map(self, scene_uid, path, **kwargs):
    self.upload_map_calls.append((scene_uid, path, kwargs))
    cb = kwargs.get("on_progress")
    if cb:
      cb(1024, 4096)
    return scene_uid

  def get_or_create_camera(self, **kwargs):
    self.get_or_create_calls.append(kwargs)
    return kwargs.get("sensor_id")

  def upload_mapping_bundle(self, scene_uid, bundle_path, contributor=None, **kwargs):
    self.upload_bundle_calls.append((scene_uid, bundle_path, contributor, kwargs))
    cb = kwargs.get("on_progress")
    if cb:
      cb(2048, 8192)


def _link(monkeypatch, client, tmp_path):
  glb, db_path = _patch_map_paths(monkeypatch, tmp_path)
  _write_rtabmap_db(db_path)
  ok, dest = mapping_bundle.write_local_bundle(camera_id="handheld-01")
  assert ok is True, dest
  monkeypatch.setattr(
    scenescape_sync,
    "load_scenescape_config",
    lambda: {
      "url": "https://scenescape.example",
      "scene_uid": "scene-1",
      "scene_name": "handheld-01",
      "camera_id": "handheld-01",
    },
  )
  monkeypatch.setattr(scenescape_sync, "build_scene_client", lambda cfg: client)
  monkeypatch.setattr(
    scenescape_sync,
    "_intrinsics_dict",
    lambda: {"width": 640, "height": 480, "fx": 1.0, "fy": 1.0, "cx": 320.0, "cy": 240.0},
  )
  return glb


def test_send_map_skips_already_registered_handheld(tmp_path, monkeypatch):
  client = _Client(camera_present=True)
  _link(monkeypatch, client, tmp_path)
  progress = []

  scene_uid, msg, complete = scenescape_sync.push_to_linked_scene(on_progress=progress.append)

  assert scene_uid == "scene-1"
  assert complete is True
  assert client.get_or_create_calls == []
  assert len(client.upload_map_calls) == 1
  assert callable(client.upload_map_calls[0][2].get("on_progress"))
  assert len(client.upload_bundle_calls) == 1
  assert callable(client.upload_bundle_calls[0][3].get("on_progress"))
  assert any("already registered" in line for line in progress)
  assert any("Uploading mesh — " in line and " MB (" in line for line in progress)
  assert any("Uploading mapping bundle — " in line and " MB (" in line for line in progress)
  assert not any(line.startswith("Registering handheld camera") for line in progress)
  assert any(line.startswith("Uploading mapping bundle") for line in progress)
  assert "mapping bundle uploaded" in msg


def test_send_map_registers_handheld_when_missing(tmp_path, monkeypatch):
  client = _Client(camera_present=False)
  _link(monkeypatch, client, tmp_path)
  progress = []

  scene_uid, msg, complete = scenescape_sync.push_to_linked_scene(on_progress=progress.append)

  assert scene_uid == "scene-1"
  assert complete is True
  assert len(client.get_or_create_calls) == 1
  assert client.get_or_create_calls[0]["sensor_id"] == "handheld-01"
  assert client.get_or_create_calls[0]["only_missing"] is True
  assert any(line.startswith("Registering handheld camera") for line in progress)
  assert "camera=handheld-01" in msg


def test_send_map_preserves_device_contribution_after_scene_mesh_download(tmp_path, monkeypatch):
  client = _Client(camera_present=True)
  baseline = _link(monkeypatch, client, tmp_path)
  contributor = baseline.with_name("contributor.glb")
  contributor.write_bytes(b"linux-device-mesh")
  baseline.write_bytes(b"downloaded-ios-mesh")

  scene_uid, msg, complete = scenescape_sync.push_to_linked_scene()

  assert complete is True, msg
  assert scene_uid == "scene-1"
  uploaded = Path(client.upload_map_calls[0][1])
  assert uploaded.read_bytes() == b"linux-device-mesh"
  assert baseline.read_bytes() == b"downloaded-ios-mesh"


def test_new_local_commit_refreshes_device_contribution(tmp_path, monkeypatch):
  import numpy as np
  from handheld.map_manager.baseline_store import BaselineStore

  client = _Client(camera_present=True)
  baseline = _link(monkeypatch, client, tmp_path)
  contributor = baseline.with_name("contributor.glb")
  contributor.write_bytes(b"previous-linux-mesh")
  baseline.write_bytes(b"downloaded-ios-mesh")
  fresh_mesh = tmp_path / "fresh.glb"
  fresh_mesh.write_bytes(b"new-linux-mesh")

  BaselineStore().commit(np.zeros((1, 3)), str(fresh_mesh), scene_uid="scene-1")
  scene_uid, msg, complete = scenescape_sync.push_to_linked_scene()

  assert complete is True, msg
  assert scene_uid == "scene-1"
  assert contributor.read_bytes() == b"new-linux-mesh"
  assert Path(client.upload_map_calls[0][1]).read_bytes() == b"new-linux-mesh"


def test_send_map_bundle_timeout_is_incomplete(tmp_path, monkeypatch):
  client = _Client(camera_present=True)

  def _boom(scene_uid, bundle_path, contributor=None, **kwargs):
    raise TimeoutError("The write operation timed out")

  client.upload_mapping_bundle = _boom
  _link(monkeypatch, client, tmp_path)

  scene_uid, msg, complete = scenescape_sync.push_to_linked_scene()

  assert scene_uid == "scene-1"
  assert complete is False
  assert "mesh handled" in msg.lower() or "mesh uploaded" in msg.lower()
  assert "mapping bundle not sent" in msg.lower()
  assert "timed out" in msg.lower()


def test_send_map_to_legacy_manager_completes_with_warning(tmp_path, monkeypatch):
  client = _Client(camera_present=True)

  def _unsupported(scene_uid, bundle_path, contributor=None, **kwargs):
    raise scenescape_sync.UnsupportedManagerAPI("this manager does not keep mapping bundles")

  client.upload_mapping_bundle = _unsupported
  _link(monkeypatch, client, tmp_path)

  scene_uid, msg, complete = scenescape_sync.push_to_linked_scene()

  assert scene_uid == "scene-1"
  assert complete is True
  assert "mesh" in msg.lower()
  assert "does not keep mapping bundles" in msg.lower()
  assert "404" not in msg and "<html" not in msg.lower()
