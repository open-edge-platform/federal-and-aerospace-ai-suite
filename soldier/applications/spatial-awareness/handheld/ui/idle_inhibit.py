# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Prevent screen dimming and system sleep while the app runs."""

import logging
import os
import shutil
import signal
import subprocess  # nosec: B404 # used for local process management
import threading

log = logging.getLogger(__name__)

_proc: subprocess.Popen | None = None


def start(reason: str = "Scenescape Handheld mapping") -> bool:
    """!Hold an idle/sleep inhibitor for the session. Returns True if active."""
    global _proc
    if _proc is not None and _proc.poll() is None:
        return True
    if not shutil.which("systemd-inhibit"):
        log.debug("systemd-inhibit not available — screen may dim when idle")
        return False
    try:
        _proc = subprocess.Popen(
            [
                "systemd-inhibit",
                "--what=idle:sleep",
                "--who=Scenescape Handheld",
                f"--why={reason}",
                "--mode=block",
                "sleep",
                "infinity",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        log.info("Idle/sleep inhibitor active")
        return True
    except OSError as e:
        log.warning("Could not start idle inhibitor: %s", e)
        return False


def stop() -> None:
    """!Release the idle/sleep inhibitor."""
    global _proc
    proc = _proc
    _proc = None
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except PermissionError:
        # Sandboxed CI / restricted environments cannot signal process groups.
        try:
            proc.terminate()
        except Exception:
            pass
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    threading.Thread(
        target=proc.wait,
        daemon=True,
        name="idle-inhibit-reaper",
    ).start()
