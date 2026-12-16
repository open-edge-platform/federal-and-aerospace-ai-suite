# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Depth-stream watchdog: health requires a sustained frame rate, and a wedged
driver is restarted with its whole process group reaped."""

import io
import os
import signal
import subprocess
import sys
import time
import types
from unittest.mock import Mock

import pytest

from handheld.ros import camera_process as cp
from handheld.ros.launch_process import RosLaunchProcess, stop_process_group
from handheld.ui import idle_inhibit


def _require_process_group_signals():
  """!Skip when the runner blocks killpg (common in sandboxed CI)."""
  probe = subprocess.Popen(
    ["bash", "-c", "sleep 30"],
    start_new_session=True,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
  )
  try:
    os.killpg(probe.pid, 0)
  except PermissionError:
    pytest.skip("process-group signals are not permitted in this environment")
  finally:
    try:
      os.killpg(probe.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
      try:
        probe.kill()
      except Exception:
        pass
    try:
      probe.wait(timeout=5)
    except Exception:
      pass


def test_rosbridge_uses_an_owned_process_group(monkeypatch):
  from handheld import main

  proc = types.SimpleNamespace(stderr=io.BytesIO())
  popen = Mock(return_value=proc)
  monkeypatch.setattr(main, "rosbridge_port", lambda: 9123)
  monkeypatch.setattr(main.subprocess, "Popen", popen)

  assert main._start_rosbridge() is proc
  assert popen.call_args.kwargs["start_new_session"] is True
  args = popen.call_args.args[0]
  assert "address:=127.0.0.1" in args
  assert "port:=9123" in args


def test_idle_inhibitor_stops_its_process_group(tmp_path, monkeypatch):
  _require_process_group_signals()
  script = tmp_path / "inhibitor.sh"
  child_file = tmp_path / "child.pid"
  script.write_text(
    "#!/bin/bash\n"
    "sleep 120 &\n"
    "echo $! > '%s'\n"
    "wait\n" % child_file
  )
  script.chmod(0o755)
  proc = subprocess.Popen(
    ["bash", str(script)], start_new_session=True,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
  )
  deadline = time.monotonic() + 5
  while not child_file.exists() and time.monotonic() < deadline:
    time.sleep(0.05)
  child = int(child_file.read_text().strip())
  monkeypatch.setattr(idle_inhibit, "_proc", proc)

  started_at = time.monotonic()
  idle_inhibit.stop()
  assert time.monotonic() - started_at < 0.5

  deadline = time.monotonic() + 3
  while time.monotonic() < deadline:
    try:
      os.killpg(proc.pid, 0)
    except ProcessLookupError:
      break
    time.sleep(0.05)

  with pytest.raises(ProcessLookupError):
    os.killpg(proc.pid, 0)
  with pytest.raises(ProcessLookupError):
    os.kill(child, 0)


def test_idle_inhibitor_starts_an_owned_process_group(monkeypatch):
  proc = Mock()
  proc.poll.return_value = None
  popen = Mock(return_value=proc)
  monkeypatch.setattr(idle_inhibit.shutil, "which", lambda _: "/usr/bin/systemd-inhibit")
  monkeypatch.setattr(idle_inhibit.subprocess, "Popen", popen)
  monkeypatch.setattr(idle_inhibit, "_proc", None)

  assert idle_inhibit.start()
  assert popen.call_args.kwargs["start_new_session"] is True


def test_shutdown_rclpy_releases_workers_and_context(monkeypatch):
  from handheld import main

  stop_worker = Mock()
  detection_worker = types.ModuleType("handheld.detection.worker")
  detection_worker.stop_worker = stop_worker
  monkeypatch.setitem(
    sys.modules, "handheld.detection.worker", detection_worker,
  )
  rclpy = types.SimpleNamespace(ok=Mock(return_value=True), shutdown=Mock())
  monkeypatch.setitem(sys.modules, "rclpy", rclpy)

  executor = Mock()
  node = Mock()
  thread = Mock()
  thread.is_alive.return_value = False
  monkeypatch.setattr(main, "_rclpy_executors", [executor])
  monkeypatch.setattr(main, "_rclpy_nodes", [node])
  monkeypatch.setattr(main, "_rclpy_threads", [thread])

  main._shutdown_rclpy()

  stop_worker.assert_called_once_with()
  executor.shutdown.assert_called_once_with(timeout_sec=5.0)
  thread.join.assert_called_once_with(timeout=5.0)
  node.destroy_node.assert_called_once_with()
  rclpy.shutdown.assert_called_once_with()


def test_shutdown_worker_continues_after_a_failed_step():
  pytest.importorskip("PySide6.QtWidgets")
  from handheld.ui.startup import ShutdownWorker

  completed = []

  def fail_step():
    completed.append("first")
    raise RuntimeError("expected test failure")

  worker = ShutdownWorker([
    ("first", fail_step),
    ("second", lambda: completed.append("second")),
  ])
  worker.run()

  assert completed == ["first", "second"]


def test_window_and_gallery_exit_request_managed_shutdown():
  pytest.importorskip("PySide6.QtWidgets")
  from handheld.ui.window import HandheldWindow, JsBridge

  request_shutdown = Mock()
  window = types.SimpleNamespace(
    _request_shutdown=request_shutdown, _close_allowed=False,
  )
  event = Mock()
  HandheldWindow.closeEvent(window, event)
  event.ignore.assert_called_once_with()
  request_shutdown.assert_called_once_with()

  request_shutdown.reset_mock()
  bridge = types.SimpleNamespace(_request_shutdown=request_shutdown)
  JsBridge.closeApp(bridge)
  request_shutdown.assert_called_once_with()


def _hz_output(rates):
  return "".join(f"average rate: {r:.3f}\n\tmin: 0.03s max: 0.04s\n" for r in rates)


def test_depth_rate_parses_last_average(monkeypatch):
  def fake_run(cmd, **kw):
    assert cmd[:3] == ["ros2", "topic", "hz"]
    assert kw["env"]["PYTHONUNBUFFERED"] == "1"
    raise subprocess.TimeoutExpired(cmd, kw["timeout"], output=_hz_output([12.0, 29.5]))

  monkeypatch.setattr(cp.subprocess, "run", fake_run)
  assert cp.CameraProcess.depth_rate_hz(2.0) == pytest.approx(29.5)
  assert cp.CameraProcess.depth_publishing()


def test_depth_rate_zero_when_no_frames(monkeypatch):
  def fake_run(cmd, **kw):
    raise subprocess.TimeoutExpired(cmd, kw["timeout"], output="")

  monkeypatch.setattr(cp.subprocess, "run", fake_run)
  assert cp.CameraProcess.depth_rate_hz(2.0) == 0.0
  assert not cp.CameraProcess.depth_publishing()


def test_retry_frames_are_not_healthy(monkeypatch):
  """A wedged module emitting a lone frame per retry (~0.2 Hz) is not live."""
  def fake_run(cmd, **kw):
    raise subprocess.TimeoutExpired(cmd, kw["timeout"], output=_hz_output([0.2]))

  monkeypatch.setattr(cp.subprocess, "run", fake_run)
  assert not cp.CameraProcess.wait_depth_ready(timeout=0.5)


def test_reset_depth_stream_reports_wedged_driver(monkeypatch):
  def fake_run(cmd, **kw):
    raise subprocess.TimeoutExpired(cmd, kw["timeout"])

  monkeypatch.setattr(cp.subprocess, "run", fake_run)
  assert cp.CameraProcess.reset_depth_stream() is False


def test_recover_restarts_driver_when_toggle_fails(monkeypatch):
  proc = cp.CameraProcess()
  calls = []
  monkeypatch.setattr(cp.CameraProcess, "depth_rate_hz", staticmethod(lambda window=2.0: 0.0))
  monkeypatch.setattr(cp.CameraProcess, "reset_depth_stream", staticmethod(lambda: False))
  monkeypatch.setattr(cp.CameraProcess, "wait_depth_ready", staticmethod(lambda timeout=0: calls.append("wait") or False))
  monkeypatch.setattr(cp.CameraProcess, "wait_ready", staticmethod(lambda timeout=0: True))
  monkeypatch.setattr(proc, "_restart_launch", lambda: calls.append("restart"))
  monkeypatch.setattr("handheld.ui.notify.user_notice", lambda *a, **k: None)
  monkeypatch.setattr("time.sleep", lambda s: None)

  proc._depth_reset_armed = True
  proc._recover_depth()
  assert "restart" in calls
  assert proc._depth_restarts == 1
  assert proc._depth_reset_armed is False


def test_recover_skips_reset_when_depth_is_healthy(monkeypatch):
  proc = cp.CameraProcess()
  monkeypatch.setattr(cp.CameraProcess, "depth_rate_hz", staticmethod(lambda window=2.0: 28.0))
  monkeypatch.setattr(cp.CameraProcess, "reset_depth_stream",
                      staticmethod(lambda: pytest.fail("reset should not run")))
  monkeypatch.setattr("time.sleep", lambda s: None)
  proc._depth_reset_armed = True
  proc._recover_depth()
  assert proc._depth_reset_armed is False


def test_stop_reaps_child_that_ignores_sigterm(tmp_path):
  """A child node that ignores SIGINT/SIGTERM must not outlive stop().

  Mirrors the field failure: the launch process exits on SIGTERM but the
  RealSense driver (wedged depth module) keeps running in the same group.
  """
  _require_process_group_signals()
  script = tmp_path / "launch.sh"
  script.write_text(
    "#!/bin/bash\n"
    "bash -c \"trap '' INT TERM; while :; do sleep 0.2; done\" &\n"
    "echo $! > '%s'\n"
    "wait\n" % (tmp_path / "child.pid")
  )
  script.chmod(0o755)

  lp = RosLaunchProcess("unused.launch.py", graceful_timeout=0.3)
  with lp._lock:
    lp._proc = subprocess.Popen(
      ["bash", str(script)], start_new_session=True,
      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
  pgid = os.getpgid(lp._proc.pid)
  deadline = time.monotonic() + 5
  while not (tmp_path / "child.pid").exists() and time.monotonic() < deadline:
    time.sleep(0.05)
  child = int((tmp_path / "child.pid").read_text().strip())
  assert cp.RosLaunchProcess._group_alive(pgid)

  lp.stop()

  with pytest.raises(ProcessLookupError):
    os.killpg(pgid, 0)
  with pytest.raises(ProcessLookupError):
    os.kill(child, 0)


def test_stop_reaps_child_after_launch_parent_exits(tmp_path):
  _require_process_group_signals()
  script = tmp_path / "launch.sh"
  child_file = tmp_path / "child.pid"
  script.write_text(
    "#!/bin/bash\n"
    "bash -c \"trap '' INT TERM; while :; do sleep 0.2; done\" &\n"
    "echo $! > '%s'\n"
    "exit 0\n" % child_file
  )
  script.chmod(0o755)
  proc = subprocess.Popen(
    ["bash", str(script)], start_new_session=True,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
  )
  proc.wait(timeout=5)
  deadline = time.monotonic() + 5
  while not child_file.exists() and time.monotonic() < deadline:
    time.sleep(0.05)
  child = int(child_file.read_text().strip())
  assert RosLaunchProcess._group_alive(proc.pid)

  stop_process_group(proc, "orphaned launch", graceful_timeout=0.2)

  with pytest.raises(ProcessLookupError):
    os.killpg(proc.pid, 0)
  with pytest.raises(ProcessLookupError):
    os.kill(child, 0)
