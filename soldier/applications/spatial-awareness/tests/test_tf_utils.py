# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

_ROOT = Path(__file__).resolve().parents[1]


def _ensure_pkg(name: str, path: Path | None = None) -> None:
  if name in sys.modules:
    return
  pkg = types.ModuleType(name)
  if path is not None:
    pkg.__path__ = [str(path)]
  sys.modules[name] = pkg


def _load_tf_utils():
  _ensure_pkg("handheld", _ROOT / "handheld")
  _ensure_pkg("handheld.map_manager", _ROOT / "handheld" / "map_manager")

  if "handheld.map_manager.config" not in sys.modules:
    cfg_path = _ROOT / "handheld" / "map_manager" / "config.py"
    spec = importlib.util.spec_from_file_location("handheld.map_manager.config", cfg_path)
    cfg = importlib.util.module_from_spec(spec)
    sys.modules["handheld.map_manager.config"] = cfg
    spec.loader.exec_module(cfg)

  if "rclpy" not in sys.modules:
    rclpy = types.ModuleType("rclpy")
    duration = types.ModuleType("rclpy.duration")
    rtime = types.ModuleType("rclpy.time")

    class Duration:
      def __init__(self, seconds=0, nanoseconds=0):
        self.nanoseconds = int(seconds * 1_000_000_000) + int(nanoseconds)

    class Time:
      def __init__(self, seconds=0, nanoseconds=0):
        self.seconds = seconds
        self.nanoseconds = nanoseconds

    duration.Duration = Duration
    rtime.Time = Time
    rclpy.duration = duration
    rclpy.time = rtime
    sys.modules["rclpy"] = rclpy
    sys.modules["rclpy.duration"] = duration
    sys.modules["rclpy.time"] = rtime

  name = "tf_utils_under_test"
  if name in sys.modules:
    return sys.modules[name]
  path = _ROOT / "handheld" / "map_manager" / "tf_utils.py"
  spec = importlib.util.spec_from_file_location(name, path)
  mod = importlib.util.module_from_spec(spec)
  sys.modules[name] = mod
  spec.loader.exec_module(mod)
  return mod


class _Tr:
  def __init__(self, x=1.0, y=2.0, z=3.0):
    self.x = x
    self.y = y
    self.z = z


class _Ro:
  def __init__(self):
    self.x = 0.0
    self.y = 0.0
    self.z = 0.0
    self.w = 1.0


class _Tf:
  def __init__(self):
    self.transform = SimpleNamespace(translation=_Tr(), rotation=_Ro())


class _FakeBuffer:
  def __init__(self, available, delay_if_timeout=False):
    self.available = set(available)
    self.calls = []
    self.delay_if_timeout = delay_if_timeout

  def lookup_transform(self, target, source, stamp_time, timeout=None):
    ns = int(getattr(timeout, "nanoseconds", 0) or 0)
    self.calls.append((source, ns))
    if ns > 0:
      if self.delay_if_timeout:
        time.sleep(ns / 1e9)
      raise AssertionError(f"blocking TF timeout {ns} ns")
    if source not in self.available:
      raise RuntimeError(f"missing {source}")
    return _Tf()


@pytest.fixture
def tf_utils(monkeypatch):
  # The fake rclpy must not outlive this test: later tests use
  # importorskip("rclpy") to decide whether the real MapManager can load.
  had_rclpy = "rclpy" in sys.modules
  mod = _load_tf_utils()
  mod.reset_optical_frame_pin()
  yield mod
  mod.reset_optical_frame_pin()
  if not had_rclpy:
    for name in ("rclpy", "rclpy.duration", "rclpy.time"):
      sys.modules.pop(name, None)


def test_lookup_optical_never_waits_and_returns_pose(tf_utils):
  buf = _FakeBuffer({"camera_color_optical_frame"})
  stamp = SimpleNamespace(sec=1, nanosec=0)
  pose = tf_utils.lookup_map_T_optical(buf, stamp, node=None)
  assert pose is not None
  np.testing.assert_allclose(pose[:3, 3], [1.0, 2.0, 3.0])
  assert all(ns == 0 for _, ns in buf.calls)


def test_lookup_optical_pins_working_frame(tf_utils):
  buf = _FakeBuffer({"camera_color_optical_frame"})
  stamp = SimpleNamespace(sec=1, nanosec=0)
  assert tf_utils.lookup_map_T_optical(buf, stamp, node=None) is not None
  first_tries = [name for name, _ in buf.calls]
  assert first_tries[-1] == "camera_color_optical_frame"

  buf.calls.clear()
  assert tf_utils.lookup_map_T_optical(buf, stamp, node=None) is not None
  assert buf.calls[0][0] == "camera_color_optical_frame"


def test_lookup_optical_is_fast_when_stamp_missing(tf_utils):
  buf = _FakeBuffer(set(), delay_if_timeout=True)
  stamp = SimpleNamespace(sec=1, nanosec=0)
  t0 = time.monotonic()
  pose = tf_utils.lookup_map_T_optical(buf, stamp, node=None)
  elapsed = time.monotonic() - t0
  assert pose is None
  assert elapsed < 0.05
  assert all(ns == 0 for _, ns in buf.calls)


def test_lookup_map_T_frame_does_not_block(tf_utils):
  buf = _FakeBuffer({"camera_link"})
  stamp = SimpleNamespace(sec=1, nanosec=0)
  pose = tf_utils.lookup_map_T_frame(buf, stamp, None, "camera_link")
  assert pose is not None
  assert all(ns == 0 for _, ns in buf.calls)
