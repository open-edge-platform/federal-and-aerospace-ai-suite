# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Camera launch process wrapper."""

import logging
import os
import re
import subprocess  # nosec: B404 # used for local process management
import threading

from handheld.ros.launch_process import RosLaunchProcess

log = logging.getLogger(__name__)
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_RESTART_DELAY = 5.0  # seconds before attempting camera restart (USB needs time to release)
_COLOR_TOPIC = "/camera/camera/color/image_raw"
_DEPTH_TOPIC = "/camera/camera/aligned_depth_to_color/image_raw"
_CAMERA_NODE = "/camera/camera"
# Aligned depth normally streams at the colour rate (~30 Hz); anything below
# this is a stalled module emitting retry frames, not a usable stream.
_DEPTH_MIN_HZ = 10.0
_MAX_DEPTH_RESTARTS = 2
# librealsense hardware notifications that mean the depth module has stopped
# delivering frames even though the driver keeps the topic advertised.
_DEPTH_FAULT_MARKERS = (
    "Depth stream start failure",
    "Frames didn't arrived within 5 seconds",
)


class MultipleRealSenseDevicesError(RuntimeError):
    """!Raised when the single-camera handheld detects multiple devices."""


class NoRealSenseDeviceError(RuntimeError):
    """!Raised when the handheld detects no RealSense device."""


class CameraProcess(RosLaunchProcess):
    """!Manages the RealSense camera ros2 launch. Auto-restarts on crash."""

    def __init__(self):
        super().__init__(os.path.join(_REPO_ROOT, "launch", "camera.launch.py"))
        self._depth_reset_armed = False
        self._depth_restarts = 0
        # Startup (ensure_depth_stream) and the output watchdog (_recover_depth)
        # can both react to the same fault; serialise them so the driver is never
        # toggled twice at once and the second path re-measures before acting.
        self._depth_reset_lock = threading.Lock()

    @staticmethod
    def check_single_device() -> None:
        """!Reject ambiguous multi-camera RealSense setups before ROS launch."""
        try:
            result = subprocess.run(
                ["rs-enumerate-devices"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except FileNotFoundError:
            log.warning("rs-enumerate-devices unavailable; skipping device-count preflight")
            return
        except Exception as exc:
            log.warning("RealSense device-count preflight failed: %s", exc)
            return

        serials = re.findall(r"^\s*Serial Number\s*:\s*(\S+)", result.stdout, re.MULTILINE)

        # rs-enumerate-devices exits non-zero both when no device is attached (its
        # own "no device" message) and on genuine tool errors — only treat it as
        # unusable when no serials were found *and* the process actually failed.
        if result.returncode != 0 and not serials:
            if "no device" not in result.stdout.lower():
                log.warning(
                    "rs-enumerate-devices failed (rc=%s); skipping device-count preflight",
                    result.returncode,
                )
                return

        if len(serials) > 1:
            raise MultipleRealSenseDevicesError(
                "Multiple RealSense devices are connected, but the handheld supports "
                f"only one: {', '.join(serials)}. Disconnect the extra camera."
            )
        if serials:
            log.info("RealSense device selected: %s", serials[0])
        else:
            raise NoRealSenseDeviceError(
                "No RealSense device is connected. Plug in one camera and try again."
            )

    @staticmethod
    def _topic_advertised(topic: str, timeout: float = 4.0) -> bool:
        env = os.environ.copy()
        env["FASTDDS_BUILTIN_TRANSPORTS"] = "UDPv4"
        try:
            result = subprocess.run(
                ["ros2", "topic", "list"],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
            return result.returncode == 0 and topic in result.stdout
        except Exception:
            return False

    @staticmethod
    def wait_ready(timeout: float = 25.0) -> bool:
        """!Block until the color camera topic is advertised (or *timeout*)."""
        import time

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if CameraProcess._topic_advertised(_COLOR_TOPIC):
                log.info("Camera ready (%s)", _COLOR_TOPIC)
                return True
            time.sleep(0.25)
        log.warning("Camera not ready after %.0f s", timeout)
        return False

    @staticmethod
    def depth_rate_hz(window: float = 2.0) -> float:
        """!Measured aligned-depth publish rate over *window* seconds (0 if dead).

        A wedged D4xx depth module still advertises the topic and can emit a lone
        frame each time the driver retries the stream, so a single ``echo --once``
        is not proof of health.  Sample the rate with ``ros2 topic hz`` instead.
        """
        env = os.environ.copy()
        env["FASTDDS_BUILTIN_TRANSPORTS"] = "UDPv4"
        env["PYTHONUNBUFFERED"] = "1"  # hz output must survive the timeout kill
        cmd = ["ros2", "topic", "hz", _DEPTH_TOPIC, "--window", "30"]
        try:
            result = subprocess.run(
                cmd, env=env, capture_output=True, text=True, timeout=window + 1.5
            )
            out = result.stdout
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout or ""
            if isinstance(out, bytes):
                out = out.decode(errors="replace")
        except Exception:
            return 0.0
        rates = re.findall(r"average rate:\s*([0-9.]+)", out)
        return float(rates[-1]) if rates else 0.0

    @staticmethod
    def depth_publishing(timeout: float = 4.0) -> bool:
        """!True when aligned depth streams at a usable rate within *timeout*."""
        return CameraProcess.depth_rate_hz(window=min(timeout, 3.0)) >= _DEPTH_MIN_HZ

    @staticmethod
    def wait_depth_ready(timeout: float = 12.0) -> bool:
        """!Block until aligned depth is streaming steadily, not merely advertised."""
        import time

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            hz = CameraProcess.depth_rate_hz(window=min(3.0, max(1.0, remaining)))
            if hz >= _DEPTH_MIN_HZ:
                log.info("Aligned depth publishing at %.0f Hz (%s)", hz, _DEPTH_TOPIC)
                return True
        log.warning("Aligned depth not streaming after %.0f s", timeout)
        return False

    @staticmethod
    def reset_depth_stream() -> bool:
        """!Toggle the RealSense depth stream off/on; False if the driver is wedged.

        When the depth module failed to start, the driver's parameter callback can
        block indefinitely, so ``ros2 param set`` times out.  Callers must then
        restart the driver process instead of retrying the toggle.
        """
        env = os.environ.copy()
        env["FASTDDS_BUILTIN_TRANSPORTS"] = "UDPv4"
        try:
            for name, value in (
                ("enable_depth", "false"),
                ("enable_depth", "true"),
                ("align_depth.enable", "true"),
            ):
                result = subprocess.run(
                    ["ros2", "param", "set", _CAMERA_NODE, name, value],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=6,
                )
                if result.returncode != 0:
                    raise RuntimeError(result.stderr.strip() or result.stdout.strip())
            log.info("RealSense depth stream reset and alignment enabled")
            return True
        except subprocess.TimeoutExpired:
            log.warning("RealSense driver did not answer the depth toggle — it is wedged")
            return False
        except Exception as exc:
            log.warning("Could not reset RealSense depth stream: %s", exc)
            return False

    def ensure_depth_stream(self, timeout: float = 12.0) -> bool:
        """!Ensure aligned depth is live; toggle, then restart the driver if needed."""
        with self._depth_reset_lock:
            if self.wait_depth_ready(timeout=min(4.0, timeout)):
                return True
            log.warning("Aligned depth missing — resetting RealSense depth stream")
            if self.reset_depth_stream() and self.wait_depth_ready(timeout=timeout):
                return True
            log.error("RealSense depth still not streaming — restarting the camera driver")
            self._restart_launch()
            return self.wait_ready() and self.wait_depth_ready(timeout=timeout)

    def ensure_depth_stream_async(self, probe: float = 3.0) -> bool:
        """!Quick depth probe; on failure recover in the background and return False.

        Depth is only needed once mapping starts, so launch must not wait out the
        toggle/restart escalation (up to a minute). The watchdog path posts
        notices as it recovers.
        """
        if self.depth_rate_hz(window=probe) >= _DEPTH_MIN_HZ:
            return True
        if not self._depth_reset_armed:
            self._depth_reset_armed = True
            log.info("Aligned depth not streaming at launch — recovering in background")
            threading.Thread(
                target=self._recover_depth, daemon=True, name="realsense-depth-reset"
            ).start()
        return False

    def _on_output_line(self, line: str) -> None:
        """!Auto-recover when the depth stream fails to start or stalls."""
        if self._depth_reset_armed:
            return
        if not any(marker in line for marker in _DEPTH_FAULT_MARKERS):
            return
        self._depth_reset_armed = True
        threading.Thread(
            target=self._recover_depth, daemon=True, name="realsense-depth-reset"
        ).start()

    def _recover_depth(self) -> None:
        import time

        from handheld.ui.notify import user_notice

        time.sleep(1.5)
        with self._depth_reset_lock:
            self._recover_depth_locked(user_notice)

    def _recover_depth_locked(self, user_notice) -> None:
        hz = self.depth_rate_hz(window=2.0)
        if hz >= _DEPTH_MIN_HZ:
            log.info(
                "RealSense reported a stream fault but depth streams at %.0f Hz — no reset needed",
                hz,
            )
            self._depth_reset_armed = False
            return
        log.warning("RealSense depth unhealthy (%.1f Hz) — attempting depth stream reset", hz)
        user_notice("Depth camera stalled — recovering", "warning")
        if self.reset_depth_stream() and self.wait_depth_ready(timeout=10.0):
            log.info("RealSense depth recovered after reset")
            user_notice("Depth camera recovered", "success")
            self._depth_reset_armed = False
            self._depth_restarts = 0
            return
        if self._depth_restarts < _MAX_DEPTH_RESTARTS:
            self._depth_restarts += 1
            log.error("RealSense depth still not streaming — restarting the camera driver")
            user_notice("Depth camera not responding — restarting camera", "warning")
            self._restart_launch()
            if self.wait_ready() and self.wait_depth_ready(timeout=15.0):
                log.info("RealSense depth recovered after driver restart")
                user_notice("Depth camera recovered", "success")
                self._depth_restarts = 0
            self._depth_reset_armed = False
            return
        log.error("RealSense depth still missing after restart — remount the camera USB")
        user_notice("Depth camera failed — unplug and reconnect the RealSense", "error")

    def _restart_launch(self) -> None:
        """!Stop the camera launch (verifying the driver died) and start it again.

        ``stop()`` marks the process as intentionally stopped so the drain thread
        does not race us with its own ``_on_exit`` restart, and it escalates to
        SIGKILL until the whole process group is gone — a driver with a wedged
        depth module ignores SIGINT/SIGTERM and would otherwise keep the USB device
        open, leaving the fresh driver without depth.
        """
        import time

        self.stop()
        time.sleep(_RESTART_DELAY)
        self.start()

    def _on_exit(self, returncode: int):
        """!Restart camera after a short delay if it exited unexpectedly."""

        def _restart():
            import time

            time.sleep(_RESTART_DELAY)
            log.info("camera_process: restarting after unexpected exit")
            with self._lock:
                self._stopped = False
            self._depth_reset_armed = False
            self.start()

        threading.Thread(target=_restart, daemon=True).start()
