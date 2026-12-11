# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Process manager for a ros2 launch file (camera or SLAM)."""

from __future__ import annotations

import logging
import os
import re
import signal
import subprocess  # nosec: B404 # used for local process management
import threading
import time
from collections import deque

log = logging.getLogger(__name__)


class RosLaunchProcess:
    """!Manages a single ``ros2 launch`` subprocess."""

    # Substrings that identify known-benign high-volume ERROR lines. Messages
    # matching any entry are silenced so they never reach the in-app log panel.
    _SUPPRESS = (
        # In localization-only mode the visual-word dictionary is frozen; any
        # feature whose descriptor doesn't match an existing word triggers this
        # every frame.  Entirely benign — rtabmap handles the miss gracefully.
        "VWDictionary",
        # Emitted every frame while the camera is occluded: visual odometry is lost
        # so no odometry is published, and incremental SLAM cannot place the frame.
        # This is the EXPECTED behaviour during a cover/lost period — rtabmap
        # resumes and relocalizes (loop closure) once odometry recovers on uncover.
        "no odometry is provided",
        # Logged when ros2 launch receives SIGINT (our clean shutdown signal) and
        # the child processes exit with signal -2.  Exit code -2 = SIGINT = clean
        # shutdown.  Other deaths (for example SIGSEGV, exit code -11) stay visible.
        "exit code -2",
        # D455 RealSense sensor hardware metric — ASIC temperature read fails on
        # some firmware versions.  Completely benign; depth/IMU/color all work.
        "Asic Temperature value is not valid",
        # Transient USB endpoint contention at camera startup — another process
        # briefly held the endpoint; the driver retries and succeeds automatically.
        "get_xu(ctrl=1) failed! Last Error: Device or resource busy",
        # Expected after enable_depth toggle / profile change; not actionable.
        "re-enable the stream for the change to take effect",
        # Many D455 units ship without factory IMU calibration tables.
        "IMU Calibration is not available",
        # Harmless parameter mismatch; rtabmap disables UseOdomFeatures itself.
        "Mem/UseOdomFeatures is enabled",
        # High-frequency republish noise while the graph is empty / changing.
        "Graph has changed! The whole cloud is regenerated",
    )

    # Substrings in INFO/WARN lines worth capturing for diagnostics.  These are
    # normally swallowed by the drain (only ERROR/FATAL are logged).  Matching
    # any entry causes the line to be forwarded at INFO level so WM load and loop
    # closure accept/reject events appear in handheld.log without the full
    # per-frame RTAB-Map verbosity.
    _CAPTURE_INFO = (
        "Working Memory",
        "loop closure",
        "Loop closure",
        "Localization",
        "Relocali",
        # Vocabulary loading failure: stored node features reference word IDs that
        # don't exist in the DB's Word table.  This happens when a previous
        # localization session (with IncrementalMemory=false at startup) saved an
        # empty vocabulary back to rtabmap.db, overwriting the original.  BoW
        # search returns similarity=0 for every frame → no loop closure ever fires.
        # When this appears the DB must be deleted and the area remapped.
        "doesn't match loaded words",
        # Map fragmentation: when visual odometry resets (high variance) RTAB-Map
        # starts a new, unlinked map session.  Capturing this lets us correlate the
        # "points don't show up" display lag with session splits and verify that
        # raising Odom/ResetCountdown actually reduces fragmentation.
        "triggering a new map",
        "High variance detected",
    )

    def __init__(
        self, launch_file: str, args: list[str] | None = None, graceful_timeout: float = 5.0
    ):
        """!
        @param launch_file      Absolute path to the .launch.py file.
        @param args             Extra launch arguments, e.g. ["viz:=false"].
        @param graceful_timeout Seconds to wait after SIGINT for a clean shutdown
                                before escalating.  SLAM needs a generous window so
                                rtabmap can serialize its map to rtabmap.db.
        """
        self._launch_file = launch_file
        self._args = args or []
        self._graceful_timeout = graceful_timeout
        self._proc: subprocess.Popen | None = None
        self._stopped = False
        self._lock = threading.Lock()
        self._seen_errors: set[str] = set()  # dedup across restarts

    @property
    def running(self) -> bool:
        """!True if the process is alive."""
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def _launch_env(self) -> dict:
        """!Environment for the ``ros2 launch`` child process."""
        env = os.environ.copy()
        # Force Qt into offscreen mode so any shutdown dialogs (e.g. rtabmap's
        # "Save the new database?" QMessageBox) are never rendered on-screen.
        env["QT_QPA_PLATFORM"] = "offscreen"
        # Disable Fast DDS SHM transport so a SIGKILL'd process can't corrupt
        # the shared-memory segment and kill other participants (e.g. camera).
        env["FASTDDS_BUILTIN_TRANSPORTS"] = "UDPv4"
        return env

    def start(self):
        """!Start the launch file if not already running."""
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return
            self._stopped = False
            env = self._launch_env()
            self._proc = subprocess.Popen(
                ["ros2", "launch", self._launch_file] + self._args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,  # own process group; killpg won't reach the app
                env=env,
            )
            threading.Thread(target=self._drain, daemon=True).start()
            log.info("Started %s (pid %d)", os.path.basename(self._launch_file), self._proc.pid)

    def stop(self):
        """!Gracefully terminate the launch process and its children.

        Shutdown signal order matters for SLAM: rclcpp installs a clean-shutdown
        handler for SIGINT (not SIGTERM), and rtabmap only serializes its map to
        rtabmap.db during that clean shutdown.  Sending SIGTERM/SIGKILL first kills
        rtabmap before it writes the DB, so the saved map is unusable for
        relocalization on the next launch.  We therefore send SIGINT and wait a
        generous window for the DB write, only escalating if the process hangs.
        """
        with self._lock:
            proc = self._proc
        if proc is None:
            return
        with self._lock:
            self._stopped = True
        stop_process_group(
            proc,
            os.path.basename(self._launch_file),
            self._graceful_timeout,
        )

    @staticmethod
    def _group_alive(pgid: int) -> bool:
        """!True while any process (launch or child node) remains in *pgid*."""
        try:
            os.killpg(pgid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    @classmethod
    def _wait_group_gone(cls, pgid: int, timeout: float) -> bool:
        """!Poll until every process in *pgid* has exited or *timeout* elapses."""
        deadline = time.monotonic() + timeout
        while cls._group_alive(pgid):
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)
        return True

    def restart(self) -> None:
        """!Fully stop the launch (group verified empty) and start it again."""
        self.stop()
        self.start()

    def _on_exit(self, returncode: int):
        """!Called from the drain thread when the process exits unexpectedly.
        Subclasses may override to restart or signal the UI.
        """
        pass

    def _on_output_line(self, line: str) -> None:
        """!Hook for subclasses to inspect launch output lines."""
        del line

    @staticmethod
    def _dedupe_key(line: str, marker: str) -> str:
        """!Stable key for repeating ROS lines whose only difference is a timestamp."""
        frag = line[line.find(marker) :] if marker in line else line
        frag = re.sub(r"\[\d+(?:\.\d+)?\]", "[ts]", frag)
        frag = re.sub(r"\d{2}/\d{2}\s+\d{2}:\d{2}:\d{2},\d+", "ts", frag)
        frag = re.sub(r"\d\.\d+e\+\d+", "N", frag)
        frag = re.sub(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?", "ts", frag)
        return frag[:160]

    def _drain(self):
        """!Drain stdout so the pipe never blocks; log ERROR/WARN lines and suppress repeats."""
        recent_output: deque[str] = deque(maxlen=25)
        for line in self._proc.stdout:
            line = line.rstrip()
            if "process has died" in line and not any(pat in line for pat in self._SUPPRESS):
                log.error("[ros] Output preceding process failure:\n%s", "\n".join(recent_output))
            recent_output.append(line)
            try:
                self._on_output_line(line)
            except Exception:
                pass
            if "ERROR" in line or "FATAL" in line or "WARN" in line:
                # Drop known-benign high-volume messages before any further processing.
                if any(pat in line for pat in self._SUPPRESS):
                    continue
                # Trim the timestamp prefix and deduplicate across all restarts of this
                # process so restarting SLAM in loc-only mode doesn't re-flood the log.
                if "FATAL" in line:
                    marker = "FATAL"
                    level = log.error
                elif "ERROR" in line:
                    marker = "ERROR"
                    level = log.error
                else:
                    marker = "WARN"
                    level = log.warning
                key = self._dedupe_key(line, marker)
                if key not in self._seen_errors:
                    self._seen_errors.add(key)
                    level("[ros] %s", line)
            elif any(pat in line for pat in self._CAPTURE_INFO):
                # Forward selected INFO lines (WM load, loop closure events) so
                # localization failures are visible in handheld.log without the full
                # per-frame RTAB-Map verbosity.  Deduplicate to keep the log clean.
                key = self._dedupe_key(line[-160:], "INFO")
                if key not in self._seen_errors:
                    self._seen_errors.add(key)
                    log.info("[ros] %s", line)
        rc = self._proc.wait()
        with self._lock:
            stopped_intentionally = self._stopped
        if not stopped_intentionally:
            log.warning("%s exited unexpectedly (rc=%d)", os.path.basename(self._launch_file), rc)
            self._on_exit(rc)


def stop_process_group(
    proc: subprocess.Popen,
    name: str,
    graceful_timeout: float = 5.0,
) -> None:
    """!Gracefully stop a subprocess and every child in its owned process group."""
    # All callers start the process with start_new_session=True, making its PID
    # the process-group ID even if the launch parent has already exited.
    pgid = proc.pid

    try:
        os.killpg(pgid, signal.SIGINT)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=graceful_timeout)
        if RosLaunchProcess._wait_group_gone(pgid, timeout=graceful_timeout):
            log.info("Stopped %s (clean shutdown)", name)
            return
        log.warning("%s exited but a child is still alive — escalating to SIGTERM", name)
    except subprocess.TimeoutExpired:
        log.warning(
            "%s did not exit %.0fs after SIGINT — escalating to SIGTERM", name, graceful_timeout
        )

    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    if RosLaunchProcess._wait_group_gone(pgid, timeout=5):
        log.info("Stopped %s (SIGTERM)", name)
        return

    log.warning("%s still alive — SIGKILL", name)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    if not RosLaunchProcess._wait_group_gone(pgid, timeout=10):
        log.error("%s did not exit after SIGKILL", name)
    log.info("Stopped %s (SIGKILL)", name)
