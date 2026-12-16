# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Clear Map must not keep advertising a Saved vN baseline."""

import importlib.util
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


def _load_persistence():
  existing = sys.modules.get("handheld.map_manager.persistence")
  if existing is not None and getattr(existing, "__file__", None):
    return existing
  _ensure_pkg("handheld", _ROOT / "handheld")
  _ensure_pkg("handheld.map_manager", _ROOT / "handheld" / "map_manager")
  _ensure_pkg("handheld.glb_export", _ROOT / "handheld" / "glb_export")
  if "handheld.map_manager.map_manager" not in sys.modules:
    mm = types.ModuleType("handheld.map_manager.map_manager")
    mm.get_manager = lambda: SimpleNamespace()
    sys.modules["handheld.map_manager.map_manager"] = mm
  _load_module("handheld/map_manager/config.py", "handheld.map_manager.config")
  _load_module(
    "handheld/glb_export/coordinate_frames.py",
    "handheld.glb_export.coordinate_frames",
  )
  _load_module("handheld/map_manager/scene_frame.py", "handheld.map_manager.scene_frame")
  _load_module("handheld/map_manager/points_codec.py", "handheld.map_manager.points_codec")
  _load_module(
    "handheld/map_manager/baseline_store.py",
    "handheld.map_manager.baseline_store",
  )
  _load_module(
    "handheld/map_manager/session_store.py",
    "handheld.map_manager.session_store",
  )
  _load_module(
    "handheld/map_manager/scenescape_config.py",
    "handheld.map_manager.scenescape_config",
  )
  return _load_module(
    "handheld/map_manager/persistence.py",
    "handheld.map_manager.persistence",
  )


persistence = _load_persistence()


def test_stale_version_meta_is_not_a_saved_map():
  st = persistence.live_baseline_presence(
    True, {"version": 5, "point_count": 91604}, 0,
  )
  assert st["has_baseline"] is False
  assert st["baseline_points"] == 0


def test_get_status_uses_live_manager_presence(monkeypatch, tmp_path):
  monkeypatch.setattr(persistence, "has_session", lambda: False)
  monkeypatch.setattr(persistence, "load_scenescape_config", lambda: {})
  monkeypatch.setattr(
    persistence,
    "_capture_fields",
    lambda: {"capture": {"has_session": False, "frame_count": 0}, "capture_frame_count": 0},
  )

  class _Mgr:
    def map_presence(self):
      return persistence.live_baseline_presence(
        True, {"version": 5, "point_count": 91604}, 0,
      )

    def floor_cal_status(self):
      return {"state": "idle", "required": False, "confirmed": False}

  mm = sys.modules["handheld.map_manager.map_manager"]
  monkeypatch.setattr(mm, "get_manager", lambda: _Mgr())
  missing = str(tmp_path / "missing")
  monkeypatch.setattr(persistence.config, "RTABMAP_DB", missing)
  monkeypatch.setattr(persistence.config, "BASELINE_GLB", missing)

  st = persistence.get_status()

  assert st["has_baseline"] is False
  assert st["baseline_points"] == 0


def test_get_status_ignores_legacy_global_database(monkeypatch, tmp_path):
  """!A leftover ~/.local rtabmap.db must not mark an empty scene as mapped."""
  scene_db = tmp_path / "maps" / "scene" / "rtabmap.db"
  scene_db.parent.mkdir(parents=True)
  scene_db.write_bytes(b"x" * (64 * 1024))
  legacy = tmp_path / "rtabmap.db"
  legacy.write_bytes(b"x" * (512 * 1024))

  monkeypatch.setattr(persistence, "has_session", lambda: False)
  monkeypatch.setattr(persistence, "load_scenescape_config", lambda: {})
  # get_status() reports the active backend's artifact; this test is about rtabmap.db.
  monkeypatch.setattr("handheld.app_settings.load_app_settings", lambda: {"slam_backend": "rtabmap"})
  monkeypatch.setattr(
    persistence,
    "_capture_fields",
    lambda: {"capture": {"has_session": False, "frame_count": 0}, "capture_frame_count": 0},
  )
  monkeypatch.setattr(persistence.config, "RTABMAP_DB", str(scene_db))
  monkeypatch.setattr(persistence.config, "BASELINE_GLB", str(tmp_path / "missing.glb"))

  class _Mgr:
    def map_presence(self):
      return persistence.live_baseline_presence(False, {"version": 0}, 0)

    def floor_cal_status(self):
      return {"state": "idle", "required": False, "confirmed": False}

  mm = sys.modules["handheld.map_manager.map_manager"]
  monkeypatch.setattr(mm, "get_manager", lambda: _Mgr())

  st = persistence.get_status()

  assert st["rtabmap_db_bytes"] == 64 * 1024
  assert st["has_rtabmap_db"] is True
  assert st["has_usable_rtabmap_db"] is False
  assert legacy.stat().st_size == 512 * 1024
