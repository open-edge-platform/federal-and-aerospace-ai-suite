# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!pytest configuration — adds the repo root to sys.path so tests can import
handheld.* directly instead of via importlib.util workarounds."""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
  sys.path.insert(0, str(_ROOT))

# Several older tests install stand-in modules under the ``handheld`` namespace
# at import time, guarded by ``if name not in sys.modules``. One of them used a
# bare ModuleType (no __path__) for ``handheld.map_manager``, which broke every
# later ``import handheld.map_manager.<x>`` with "is not a package" depending
# on collection order. Importing the real, dependency-free packages first makes
# those guards no-ops. ``handheld.detection`` is left alone: its __init__ pulls
# the detection worker and tests stub it deliberately.
import importlib  # noqa: E402

for _name in ("handheld", "handheld.map_manager", "handheld.map_manager.config",
              "handheld.glb_export", "handheld.ros", "handheld.ui",
              "handheld.sensor_agent"):
  try:
    importlib.import_module(_name)
  except Exception:  # pragma: no cover - a missing optional package is the test's problem
    pass


import os  # noqa: E402

import pytest  # noqa: E402


def _map_manager_config_clones():
  """!Every loaded module object that looks like ``handheld.map_manager.config``.

  Some tests ``spec_from_file_location``-reload config into ``sys.modules``,
  leaving earlier importers (baseline_store, slam_process, …) bound to a
  different module object. Sandbox patches must hit every clone.
  """
  seen: set[int] = set()
  clones = []

  def _add(mod):
    if mod is None or not hasattr(mod, "RTABMAP_DB") or not hasattr(mod, "DATA_ROOT"):
      return
    mid = id(mod)
    if mid in seen:
      return
    seen.add(mid)
    clones.append(mod)

  _add(sys.modules.get("handheld.map_manager.config"))
  for mod in list(sys.modules.values()):
    if mod is None:
      continue
    name = getattr(mod, "__name__", "") or ""
    if name == "handheld.map_manager.config":
      _add(mod)
    _add(getattr(mod, "config", None))
  return clones


def _sandbox_config_paths(config, root, monkeypatch):
  monkeypatch.setattr(config, "DATA_ROOT", str(root))
  monkeypatch.setattr(config, "MAPS_ROOT", str(root / "maps"))
  monkeypatch.setattr(config, "MAP_DIR", str(root / "map"))
  monkeypatch.setattr(config, "SESSIONS_DIR", str(root / "map" / "sessions"))
  monkeypatch.setattr(config, "RTABMAP_DB", str(root / "rtabmap.db"))
  monkeypatch.setattr(config, "SCENE_LIBRARY_PATH", str(root / "scene_library.json"))
  monkeypatch.setattr(config, "SCENE_POSE_CACHE", str(root / "scene_pose_cache.json"))
  monkeypatch.setattr(config, "MAPPING_CONFIG", str(root / "mapping.json"))
  for name in ("BASELINE_POINTS", "BASELINE_COLORS", "BASELINE_META", "BASELINE_GLB",
               "MAPPING_BUNDLE_ZIP", "MAP_COLORS"):
    if hasattr(config, name):
      monkeypatch.setattr(
        config, name, str(root / "map" / os.path.basename(getattr(config, name))),
      )


@pytest.fixture(autouse=True)
def _restore_stubbed_packages():
  """!Reload real packages if an earlier test left bare ModuleType stubs behind."""
  critical = (
    "handheld.glb_export.coordinate_frames",
    "handheld.map_manager.scenescape_config",
    "handheld.map_manager.scene_frame",
    "handheld.map_manager.config",
    "handheld.map_manager.baseline_store",
    "handheld.map_manager.map_manager",
  )
  before = {name: sys.modules.get(name) for name in critical}
  yield
  canonical = sys.modules.get("handheld.map_manager.config")
  for name, prior in before.items():
    current = sys.modules.get(name)
    # A stub has no real __file__, or lost public helpers after a partial load.
    if current is None:
      continue
    needs_reload = getattr(current, "__file__", None) is None
    if name.endswith("coordinate_frames") and not hasattr(current, "z_up_scene_placement"):
      needs_reload = True
    if name.endswith("scenescape_config") and not hasattr(current, "load_scenescape_config"):
      needs_reload = True
    if name.endswith("map_manager.map_manager") and not hasattr(current, "MapManager"):
      needs_reload = True
    # baseline_store (and friends) must track the canonical config module; a
    # force-reload of config leaves them reading the developer's real DATA_ROOT.
    if (
      name.endswith("baseline_store")
      and canonical is not None
      and getattr(current, "config", None) is not canonical
    ):
      needs_reload = True
    if needs_reload:
      sys.modules.pop(name, None)
      try:
        importlib.import_module(name)
      except Exception:
        if prior is not None:
          sys.modules[name] = prior


@pytest.fixture(autouse=True)
def _sandbox_user_data(tmp_path, monkeypatch):
  """!No test may read or write the developer's real ~/.local/share/scenescape-handheld.

  Rebinds every path constant that the app derives from DATA_ROOT to a
  per-test temp dir. A test that stubs os.path.isfile (or any other global)
  can then at worst create files in tmp_path, never wipe real scenes.
  """
  root = tmp_path / "data"
  root.mkdir()
  for config in _map_manager_config_clones():
    _sandbox_config_paths(config, root, monkeypatch)
  try:
    from handheld import app_settings
    monkeypatch.setattr(app_settings, "APP_SETTINGS_PATH", str(root / "app_settings.json"))
  except Exception:
    pass
  try:
    from handheld.detection import config as det_config
    monkeypatch.setattr(det_config, "DATA_ROOT", str(root))
    monkeypatch.setattr(det_config, "DETECTION_CONFIG", str(root / "detection.json"))
    monkeypatch.setattr(det_config, "MODELS_DIR", str(root / "models"))
  except Exception:
    pass
  yield
