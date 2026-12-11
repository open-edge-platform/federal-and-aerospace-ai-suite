# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!SLAM launch process wrapper."""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime

from handheld.map_manager import config
from handheld.ros.launch_process import RosLaunchProcess
from handheld.ui.notify import user_notice

log = logging.getLogger(__name__)


def mapping_on_start(requested: bool, has_saved_db: bool) -> bool:
    """!Map when this scene has no usable database; otherwise honor the toggle."""
    if not has_saved_db:
        return True
    return bool(requested)


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
# A fresh rtabmap.db with only schema + parameters is a few hundred KB but holds
# no map.  Require a higher floor so has_saved_db() doesn't report a usable map
# when the previous session never actually persisted one (e.g. it was killed
# before a clean shutdown could serialize Working Memory).
_MIN_DB_BYTES = 512 * 1024
# Any non-trivial DB file — used to detect "map exists" for localization defaults.
_MIN_DB_PRESENT_BYTES = 64 * 1024
# CPU-side ORB (localization) must not take every core — OpenVINO GPU inference
# still needs host threads for scheduling, letterbox, and ROS callbacks.  2 is
# enough for 640×480 / 600-feature odometry at 30 Hz on this handheld.
_CPU_ORB_THREADS = "2"


class SlamProcess(RosLaunchProcess):
    """!Manages the RTAB-Map SLAM ros2 launch."""

    def __init__(self):
        super().__init__(
            os.path.join(_REPO_ROOT, "launch", "slam.launch.py"),
            args=["viz:=false"],
            # rtabmap must serialize the whole map to rtabmap.db on SIGINT; a
            # room-scale map plus GTSAM optimization can take well over 5 s.
            graceful_timeout=30.0,
        )
        self._db_corrupt = False
        self._db_corrupt_line = ""
        self._opencl_gpu = True
        self._backend = "rtabmap"

    @property
    def backend(self) -> str:
        """!Backend selected by the most recent ``start`` (``rtabmap`` until then)."""
        return self._backend

    @property
    def opencl_gpu(self) -> bool:
        """!True when the live RTAB-Map process is using iGPU OpenCL for ORB."""
        return self._opencl_gpu

    @staticmethod
    def _db_size() -> int:
        path = config.RTABMAP_DB
        return os.path.getsize(path) if os.path.isfile(path) else 0

    @staticmethod
    def has_saved_db() -> bool:
        """!True when RTAB-Map has a usable resume database."""
        return SlamProcess._db_size() >= _MIN_DB_BYTES

    @staticmethod
    def has_db_file() -> bool:
        """!True when rtabmap.db exists with enough data to attempt localization."""
        return SlamProcess._db_size() >= _MIN_DB_PRESENT_BYTES

    def _on_output_line(self, line: str) -> None:
        if "loadWordsQuery() Query" in line and "doesn't match loaded words" in line:
            self._db_corrupt = True
            self._db_corrupt_line = line

    def consume_db_corruption(self) -> tuple[bool, str]:
        """!Return and clear the latest DB corruption flag from launch output."""
        bad = self._db_corrupt
        detail = self._db_corrupt_line
        self._db_corrupt = False
        self._db_corrupt_line = ""
        return bad, detail

    @staticmethod
    def quarantine_db() -> str | None:
        """!Move the current rtabmap.db aside so the next launch starts fresh."""
        path = config.RTABMAP_DB
        if not os.path.isfile(path):
            return None
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        dst = f"{path}.corrupt-{stamp}"
        os.replace(path, dst)
        log.warning("Quarantined corrupt rtabmap.db to %s", dst)
        return dst

    def stop(self):
        """!Stop SLAM and confirm the resume artifact was written."""
        before = self._db_size()
        super().stop()
        after = self._db_size()
        persisted = after >= _MIN_DB_BYTES
        log.info(
            "rtabmap.db: %.1f MB → %.1f MB after shutdown (%s)",
            before / 1e6,
            after / 1e6,
            "map persisted" if persisted else "WARNING: no usable map saved",
        )
        if persisted:
            user_notice(f"Map saved ({after / 1e6:.1f} MB)", "success")
        else:
            user_notice("Map was not saved — too little was mapped to keep", "warning")

    def start(
        self,
        localization_only: bool = False,
        load_db: bool | None = None,
        *,
        opencl_gpu: bool | None = None,
        backend: str | None = None,
    ):
        """!Start the device SLAM backend.

        RTAB-Map ignores ``localization_only``. ``set_mode_localization`` destroys
        its vocabulary (see slam.launch.py), so that backend always maps and the
        Python map manager gates geometry instead.

        ``opencl_gpu`` selects the ORB device for the RTAB-Map launch. Pass False
        to force CPU ORB. Omit it to keep the last session's device.
        """
        from handheld.app_settings import slam_backend

        if opencl_gpu is not None:
            self._opencl_gpu = bool(opencl_gpu)
        if backend is None:
            self._backend = slam_backend()
        else:
            self._backend = slam_backend({"slam_backend": backend})
        if load_db is None:
            load_db = self.has_saved_db()
        self._db_corrupt = False
        self._db_corrupt_line = ""
        ldb = "true" if load_db else "false"
        log.info(
            "SLAM backend=rtabmap database_path=%s load_db=%s max_depth=%.2f m",
            config.RTABMAP_DB,
            ldb,
            config.DEPTH_MAX_M,
        )
        self._launch_file = os.path.join(_REPO_ROOT, "launch", "slam.launch.py")
        self._args = [
            "viz:=false",
            f"load_db:={ldb}",
        ]
        super().start()

    def _launch_env(self) -> dict:
        """!ORB on iGPU by default; CPU only when ``opencl_gpu`` is False."""
        env = super()._launch_env()
        # The launch file reads this at startup. It must be the scene archive
        # path (config.RTABMAP_DB), the same file the mapping bundle uploads.
        env["SCENESCAPE_RTABMAP_DB"] = config.RTABMAP_DB
        # Same depth cutoff as cloud export, so SLAM never keeps depth the mesh would discard.
        env["SCENESCAPE_MAX_DEPTH_M"] = f"{config.DEPTH_MAX_M:.3f}"
        if self._opencl_gpu:
            env["OPENCV_OPENCL_DEVICE"] = ":GPU:0"
            env.pop("OPENCV_OPENCL_RUNTIME", None)
            env.pop("OPENCV_FOR_THREADS_NUM", None)
            env.pop("OMP_NUM_THREADS", None)
            log.info("SLAM: OpenCV OpenCL :GPU:0 — odometry/loop-closure ORB on iGPU")
        else:
            env["OPENCV_OPENCL_DEVICE"] = "disabled"
            env["OPENCV_OPENCL_RUNTIME"] = "disabled"
            env["OPENCV_FOR_THREADS_NUM"] = _CPU_ORB_THREADS
            env["OMP_NUM_THREADS"] = _CPU_ORB_THREADS
            log.info(
                "SLAM: OpenCV OpenCL disabled — odometry/loop-closure ORB on CPU "
                "(OpenCV/OMP threads=%s)",
                _CPU_ORB_THREADS,
            )
        return env
