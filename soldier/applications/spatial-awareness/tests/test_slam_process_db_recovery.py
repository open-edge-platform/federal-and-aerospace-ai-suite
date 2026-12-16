# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]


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


if "handheld" not in sys.modules:
  pkg = types.ModuleType("handheld")
  pkg.__path__ = [str(_ROOT / "handheld")]
  sys.modules["handheld"] = pkg

if "handheld.ros" not in sys.modules:
  pkg = types.ModuleType("handheld.ros")
  pkg.__path__ = [str(_ROOT / "handheld" / "ros")]
  sys.modules["handheld.ros"] = pkg

if "handheld.map_manager" not in sys.modules:
  pkg = types.ModuleType("handheld.map_manager")
  pkg.__path__ = [str(_ROOT / "handheld" / "map_manager")]
  sys.modules["handheld.map_manager"] = pkg

_load_module("handheld/map_manager/config.py", "handheld.map_manager.config")
_load_module("handheld/ros/launch_process.py", "handheld.ros.launch_process")
_sp = _load_module("handheld/ros/slam_process.py", "handheld.ros.slam_process")
SlamProcess = _sp.SlamProcess
RosLaunchProcess = sys.modules["handheld.ros.launch_process"].RosLaunchProcess


def test_detects_db_word_mismatch_error_line():
  proc = SlamProcess()
  proc._on_output_line(
    "[rtabmap-2] [ERROR] DBDriverSqlite3.cpp:3858::loadWordsQuery() "
    "Query (1333) doesn't match loaded words (420)",
  )

  bad, detail = proc.consume_db_corruption()
  assert bad is True
  assert "doesn't match loaded words" in detail

  # Flag is one-shot so startup loops don't repeatedly trigger recovery.
  bad2, _ = proc.consume_db_corruption()
  assert bad2 is False


def test_quarantine_db_moves_file(tmp_path, monkeypatch):
  db = tmp_path / "rtabmap.db"
  db.write_bytes(b"x" * 1024)

  from handheld.map_manager import config
  monkeypatch.setattr(config, "RTABMAP_DB", str(db))

  dst = SlamProcess.quarantine_db()
  assert dst is not None
  assert not db.exists()
  assert Path(dst).exists()
  assert str(dst).startswith(str(db) + ".corrupt-")


def test_launch_env_points_rtabmap_at_scene_database(monkeypatch):
  from handheld.map_manager import config
  scene_db = "/tmp/scene-archive/rtabmap.db"
  monkeypatch.setattr(config, "RTABMAP_DB", scene_db)
  env = SlamProcess()._launch_env()
  assert env["SCENESCAPE_RTABMAP_DB"] == scene_db


def test_launch_env_uses_igpu_by_default():
  proc = SlamProcess()
  assert proc.opencl_gpu is True
  env = proc._launch_env()
  assert env["OPENCV_OPENCL_DEVICE"] == ":GPU:0"
  assert "OPENCV_OPENCL_RUNTIME" not in env
  assert "OPENCV_FOR_THREADS_NUM" not in env
  assert "OMP_NUM_THREADS" not in env


def test_launch_env_disables_opencl_on_cpu():
  proc = SlamProcess()
  proc._opencl_gpu = False
  env = proc._launch_env()
  assert env["OPENCV_OPENCL_DEVICE"] == "disabled"
  assert env["OPENCV_OPENCL_RUNTIME"] == "disabled"
  assert env["OPENCV_FOR_THREADS_NUM"] == "2"
  assert env["OMP_NUM_THREADS"] == "2"


def test_start_stores_opencl_gpu(monkeypatch):
  proc = SlamProcess()
  monkeypatch.setattr(RosLaunchProcess, "start", lambda self: None)

  proc.start(opencl_gpu=True)
  assert proc.opencl_gpu is True
  env = proc._launch_env()
  assert env["OPENCV_OPENCL_DEVICE"] == ":GPU:0"
  assert "OPENCV_OPENCL_RUNTIME" not in env

  proc.start(opencl_gpu=False)
  assert proc.opencl_gpu is False
  env = proc._launch_env()
  assert env["OPENCV_OPENCL_DEVICE"] == "disabled"
  assert env["OPENCV_OPENCL_RUNTIME"] == "disabled"

  proc.start(opencl_gpu=True)
  proc.start()  # omit — keep last session device (corrupt-DB relaunch)
  assert proc.opencl_gpu is True


@pytest.mark.parametrize("load_db", [False, True])
def test_start_configures_rtabmap_launch(monkeypatch, load_db):
  proc = SlamProcess()
  monkeypatch.setattr(RosLaunchProcess, "start", lambda self: None)
  proc.start(load_db=load_db)
  assert proc._launch_file.endswith("launch/slam.launch.py")
  assert proc._args == ["viz:=false", f"load_db:={str(load_db).lower()}"]


def test_unsupported_backend_is_rejected(monkeypatch):
  proc = SlamProcess()
  monkeypatch.setattr(RosLaunchProcess, "start", lambda self: pytest.fail("unexpected launch"))
  with pytest.raises(ValueError, match="Unsupported SLAM backend"):
    proc.start(backend="unknown")


def test_empty_scene_starts_in_mapping_mode():
  assert _sp.mapping_on_start(False, False) is True
  assert _sp.mapping_on_start(True, False) is True


def test_saved_database_honors_mapping_toggle():
  assert _sp.mapping_on_start(False, True) is False
  assert _sp.mapping_on_start(True, True) is True
