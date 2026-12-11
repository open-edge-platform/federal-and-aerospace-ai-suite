# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Capture RTAB-Map keyframe RGB + pose priors for offline reconstruction."""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from handheld.detection.pose import matrix_to_extrinsics
from handheld.map_manager import config
from handheld.map_manager.map_manager import get_manager

log = logging.getLogger(__name__)

_instance: SessionRecorder | None = None


class SessionRecorder:
    """!Write keyframe JPEGs and a manifest while SLAM is running."""

    def __init__(self):
        self._lock = threading.Lock()
        self._session_dir: Path | None = None
        self._frames: list[dict] = []
        self._frame_idx = 0

    @property
    def active(self) -> bool:
        with self._lock:
            return self._session_dir is not None

    @property
    def frame_count(self) -> int:
        with self._lock:
            return len(self._frames)

    def begin(self) -> Path | None:
        """!Start a new capture session directory."""
        config.ensure_sessions_dir()
        session_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        session_dir = Path(config.SESSIONS_DIR) / session_id
        frames_dir = session_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)

        intr = get_manager().camera_intrinsics()
        manifest = {
            "session_id": session_id,
            "created_at": datetime.now(UTC).isoformat(),
            "finished_at": None,
            "frame": "map",
            "intrinsics": None,
            "frames": [],
        }
        if intr is not None:
            w, h, fx, fy, cx, cy = intr
            manifest["intrinsics"] = {
                "width": int(w),
                "height": int(h),
                "fx": float(fx),
                "fy": float(fy),
                "cx": float(cx),
                "cy": float(cy),
            }

        with self._lock:
            self._session_dir = session_dir
            self._frames = []
            self._frame_idx = 0
            self._write_manifest_locked(manifest)

        if config.ALIGN_GRAVITY_FROM_IMU:
            from handheld.map_manager.gravity_estimator import get_estimator

            get_estimator().reset()

        log.info("Session capture started: %s", session_dir)
        return session_dir

    def end(self) -> Path | None:
        """!Finalize the active session manifest."""
        with self._lock:
            if self._session_dir is None:
                return None
            session_dir = self._session_dir
            self._session_dir = None
            n = len(self._frames)

        manifest_path = session_dir / "manifest.json"
        try:
            with open(manifest_path, encoding="utf-8") as fh:
                manifest = json.load(fh)
            manifest["finished_at"] = datetime.now(UTC).isoformat()
            manifest["frames"] = self._frames
            with open(manifest_path, "w", encoding="utf-8") as fh:
                json.dump(manifest, fh, indent=2)
        except Exception as exc:
            log.warning("Session finalize failed: %s", exc)

        log.info("Session capture finished: %s (%d keyframes)", session_dir, n)
        return session_dir

    def save_keyframe(
        self,
        ref_id: int,
        bgr: np.ndarray,
        stamp,
        map_T_optical: np.ndarray,
    ) -> bool:
        """!Persist one keyframe JPEG and pose prior."""
        with self._lock:
            if self._session_dir is None:
                return False
            session_dir = self._session_dir

        try:
            import cv2
        except ImportError:
            log.warning("opencv not available — session capture disabled")
            return False

        with self._lock:
            self._frame_idx += 1
            idx = self._frame_idx
            rel_name = f"frames/{idx:06d}.jpg"

        out_path = session_dir / rel_name
        if not cv2.imwrite(str(out_path), bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 92]):
            log.warning("Failed to write keyframe %s", out_path)
            return False

        entry = {
            "index": idx,
            "ref_id": int(ref_id),
            "file": rel_name,
            "stamp_sec": int(stamp.sec),
            "stamp_nsec": int(stamp.nanosec),
            "camera_location": matrix_to_extrinsics(map_T_optical.astype(np.float64)),
        }

        with self._lock:
            self._frames.append(entry)
            manifest_path = session_dir / "manifest.json"
            try:
                with open(manifest_path, encoding="utf-8") as fh:
                    manifest = json.load(fh)
            except Exception:
                manifest = {"session_id": session_dir.name, "frames": []}
            manifest["frames"] = list(self._frames)
            self._write_manifest_locked(manifest, path=manifest_path)

        log.debug("Session keyframe %d (ref_id=%d) → %s", idx, ref_id, rel_name)
        return True

    def _write_manifest_locked(self, manifest: dict, path: Path | None = None) -> None:
        path = path or (self._session_dir / "manifest.json" if self._session_dir else None)
        if path is None:
            return
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)


def latest_completed_session() -> Path | None:
    """!Return the newest session dir with at least one keyframe."""
    config.ensure_sessions_dir()
    candidates: list[tuple[float, Path]] = []
    for name in os.listdir(config.SESSIONS_DIR):
        session_dir = Path(config.SESSIONS_DIR) / name
        manifest = session_dir / "manifest.json"
        if not manifest.is_file():
            continue
        try:
            with open(manifest, encoding="utf-8") as fh:
                data = json.load(fh)
            if not data.get("frames"):
                continue
            mtime = manifest.stat().st_mtime
            candidates.append((mtime, session_dir))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda t: t[0], reverse=True)
    return candidates[0][1]


def clear_sessions() -> None:
    """!Delete all captured session directories and reset recorder state."""
    global _instance

    if _instance is not None:
        with _instance._lock:
            _instance._session_dir = None
            _instance._frames = []
            _instance._frame_idx = 0

    config.ensure_sessions_dir()
    for name in os.listdir(config.SESSIONS_DIR):
        session_dir = Path(config.SESSIONS_DIR) / name
        if not session_dir.exists():
            continue
        try:
            if session_dir.is_dir():
                shutil.rmtree(session_dir)
            else:
                session_dir.unlink()
        except OSError as exc:
            log.warning("Failed to remove session artifact %s: %s", session_dir, exc)


def get_recorder() -> SessionRecorder:
    global _instance
    if _instance is None:
        _instance = SessionRecorder()
    return _instance
