# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Single-instance guard: a second launch must not start (and must not kill
the first instance's camera driver or ROS nodes)."""

import os
import subprocess
import sys
import textwrap

import pytest

from handheld import main as hmain


def test_lock_acquired_then_blocks_second_holder(tmp_path):
  lock = str(tmp_path / "app.lock")
  assert hmain.acquire_instance_lock(lock) is None
  with open(lock) as f:
    assert int(f.read().strip()) == os.getpid()

  # A separate process must see the lock as held and report our PID.
  probe = textwrap.dedent(f"""
    import sys
    sys.path.insert(0, {repr(os.path.dirname(os.path.dirname(hmain.__file__)))})
    from handheld import main as hmain
    print(hmain.acquire_instance_lock({lock!r}))
  """)
  out = subprocess.check_output([sys.executable, "-c", probe], text=True,
                                timeout=30).strip()
  assert out == str(os.getpid())

  # Releasing (process exit, or here an explicit close) frees it again.
  os.close(hmain._instance_lock_fd)
  hmain._instance_lock_fd = None
  out = subprocess.check_output([sys.executable, "-c", probe], text=True,
                                timeout=30).strip()
  assert out == "None"


def test_main_exits_without_starting_qt_when_locked(tmp_path, monkeypatch):
  lock = str(tmp_path / "app.lock")
  monkeypatch.setattr(hmain, "_LOCK_PATH", lock)
  # If the guard failed we'd hit QApplication; make that an obvious error.
  monkeypatch.setattr(hmain, "_configure_qt_ime_for_osk",
                      lambda: pytest.fail("second instance proceeded past guard"))

  # Hold the lock from another process so main() sees it as foreign.
  holder = subprocess.Popen(
    [sys.executable, "-c", textwrap.dedent(f"""
      import fcntl, os, sys, time
      fd = os.open({lock!r}, os.O_RDWR | os.O_CREAT)
      fcntl.flock(fd, fcntl.LOCK_EX)
      os.write(fd, f"{{os.getpid()}}\\n".encode())
      print("locked", flush=True)
      time.sleep(60)
    """)], stdout=subprocess.PIPE, text=True)
  try:
    assert holder.stdout.readline().strip() == "locked"
    with pytest.raises(SystemExit) as exc:
      hmain.main()
    assert exc.value.code == 0
  finally:
    try:
      holder.kill()
    except PermissionError:
      # Sandboxed runners may deny SIGKILL; terminate then wait.
      holder.terminate()
    holder.wait(timeout=10)
