# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Map manager — RTAB cloud preview, baseline cache, floor cal, save/upload."""

import json
import logging
import os
import queue
import tempfile
import threading
import time
from datetime import UTC

import numpy as np

from handheld.app_settings import tag_size_m
from handheld.glb_export.glb_export import cloud_to_glb
from handheld.map_manager import config
from handheld.map_manager.baseline_store import BaselineStore
from handheld.map_manager.cloud_filter import fast_preview_filter, voxel_downsample
from handheld.map_manager.point_colors import colorize_points_from_session, colors_from_cloud
from handheld.map_manager.points_codec import points_to_viewer_bin
from handheld.map_manager.scene_frame import SceneFrame
from handheld.map_manager.scenescape_config import load_scenescape_config
from handheld.map_manager.session_store import has_session, load_session, save_session
from handheld.ui.notify import user_notice

log = logging.getLogger(__name__)


class MapManager:
    """!Central map management service for the handheld viewer."""

    def __init__(self):
        config.ensure_map_dir()
        self._lock = threading.Lock()
        self._store = BaselineStore()
        self._scene = SceneFrame(self._store)
        self._loc_state = "idle"
        self._mapping_enabled = True
        self._slam_running = False
        self._tracking_since: float | None = None
        self._baseline_bin = b""
        self._preview_bin = b""
        self._colors_json = json.dumps(config.load_colors()).encode()
        self._live_pts = np.zeros((0, 3), dtype=np.float32)
        self._live_cloud_pts = np.zeros((0, 3), dtype=np.float32)
        # Latest colored RTAB cloud snapshot (true observed RGB) — mesh export only.
        self._latest_cloud_pts: np.ndarray | None = None
        self._latest_cloud_cols: np.ndarray | None = None
        self._loc_confidence = 0.0
        self._cloud_queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=1)
        self.apriltag_size_m = tag_size_m()
        self._intrinsics: tuple[int, int, float, float, float, float] | None = None
        self._floor_cal_state = "idle"  # idle | scanning | done
        self._floor_cal_pending_mapping = False
        self._floor_cal_mapping_unlock = False
        self._floor_cal_confirmed = False
        self._floor_cal_hint = ""
        self._floor_cal_confidence = 0.0
        self._floor_tap: tuple[float, float, float] | None = None
        self._floor_tap_result: str | None = None
        self._floor_tap_result_at = 0.0
        self._floor_tap_normal: np.ndarray | None = None
        self._floor_tap_origin: np.ndarray | None = None
        self._floor_level_info: dict = {}
        self._map_gen = 0
        self._load_persisted_state()
        threading.Thread(target=self._cloud_worker, daemon=True, name="map-cloud").start()

    # ── State from JS / SLAM lifecycle ────────────────────────────────────────

    @property
    def loc_state(self) -> str:
        with self._lock:
            return self._loc_state

    def set_loc_state(self, state: str) -> None:
        notify_clear = False
        with self._lock:
            prev = self._loc_state
            self._loc_state = state
            notify_clear = prev == "tracking" and state != "tracking"
            if self._store.has_baseline:
                if state == "tracking":
                    self._tracking_since = time.monotonic()
                    if prev in ("lost", "relocating", "idle"):
                        # Pose discontinuity — drop live preview until a fresh cloud arrives.
                        self._map_gen += 1
                        self._live_cloud_pts = np.zeros((0, 3), dtype=np.float32)
                        self._publish_bins_locked()
                elif state in ("lost", "relocating"):
                    self._tracking_since = None
                    self._loc_confidence = 0.0
                    self._publish_bins_locked()
        if notify_clear:
            from handheld.detection.worker import notify_objects_cleared

            notify_objects_cleared("localization inactive")

    def update_loc_confidence(self, inliers: int, is_lost: bool) -> None:
        """!Update adaptive localization confidence from inlier / lost metrics."""
        with self._lock:
            if is_lost or inliers < config.MIN_INLIERS:
                self._loc_confidence = 0.0
            else:
                self._loc_confidence = min(self._loc_confidence + 1.0, 45.0)

    @property
    def mapping_enabled(self) -> bool:
        with self._lock:
            return self._mapping_enabled

    def set_mapping_enabled(self, enabled: bool) -> None:
        with self._lock:
            if enabled and not self._floor_cal_confirmed and self._needs_floor_cal_locked():
                log.warning("Mapping blocked until floor calibration completes")
                enabled = False
            self._mapping_enabled = enabled
            self._publish_bins_locked()

    @property
    def slam_running(self) -> bool:
        with self._lock:
            return self._slam_running

    def set_slam_running(self, running: bool) -> None:
        notify_clear = False
        with self._lock:
            self._slam_running = running
            if not running:
                notify_clear = self._loc_state == "tracking"
                self._loc_state = "idle"
                self._tracking_since = None
        if notify_clear:
            from handheld.detection.worker import notify_objects_cleared

            notify_objects_cleared("localization inactive")

    # ── Floor calibration (pre-mapping) ───────────────────────────────────────

    def _needs_floor_cal_locked(self) -> bool:
        """!Fresh maps need floor plane lock before mapping (not for localize-only on saved map)."""
        if self._floor_confirmed_in_meta_locked():
            return False
        align = self._store.map_frame_align_matrix()
        if self._store.has_baseline and not np.allclose(align, np.eye(4), atol=1e-9):
            return False
        return True

    def _floor_confirmed_in_meta_locked(self) -> bool:
        return bool(self._store.has_baseline and self._store.meta.get("floor_cal_confirmed"))

    def _sync_floor_cal_from_meta_locked(self) -> None:
        meta = self._store.meta
        self._floor_cal_confirmed = bool(meta.get("floor_cal_confirmed"))
        if self._floor_cal_confirmed:
            self._floor_cal_state = "done"
        elif self._floor_cal_state == "done":
            self._floor_cal_state = "idle"
        if "floor_level_mode" in meta:
            self._floor_level_info = {
                "tilt_deg": meta.get("floor_tilt_deg"),
                "level": meta.get("floor_level", True),
                "mode": meta.get("floor_level_mode"),
            }

    def needs_floor_calibration(self, for_mapping: bool) -> bool:
        if not for_mapping:
            return False
        with self._lock:
            return self._needs_floor_cal_locked() and not self._floor_cal_confirmed

    def floor_cal_active(self) -> bool:
        with self._lock:
            return self._floor_cal_state == "scanning"

    def begin_floor_calibration(self, *, pending_mapping: bool) -> None:
        from handheld.map_manager.floor_calibrator import get_calibrator

        with self._lock:
            self._floor_cal_state = "scanning"
            self._floor_cal_pending_mapping = pending_mapping
            self._floor_cal_mapping_unlock = False
            self._floor_cal_hint = "Tap the floor in the camera view"
            self._floor_cal_confidence = 0.0
            self._floor_tap = None
            self._floor_tap_result = None
            self._mapping_enabled = False
        get_calibrator().reset()
        log.info("Floor calibration started (mapping=%s)", pending_mapping)

    def request_floor_tap(self, u: float, v: float) -> bool:
        """!Queue a user tap (normalised image coords) for the next floor-cal tick."""
        with self._lock:
            if self._floor_cal_state != "scanning":
                return False
            self._floor_tap = (float(u), float(v), time.monotonic())
            self._floor_tap_result = None
            self._floor_cal_hint = "Checking that spot…"
        log.info("floor_cal: tap at (%.3f, %.3f)", u, v)
        user_notice("Checking the tapped spot…")
        return True

    def cancel_floor_calibration(self) -> None:
        with self._lock:
            self._floor_cal_state = "idle"
            self._floor_cal_pending_mapping = False
            self._floor_cal_mapping_unlock = False

    def consume_mapping_unlock(self) -> bool:
        with self._lock:
            if not self._floor_cal_mapping_unlock:
                return False
            self._floor_cal_mapping_unlock = False
            return True

    def set_floor_cal_hint(self, hint: str) -> None:
        """!Override the current floor calibration hint (e.g. while waiting for IMU)."""
        with self._lock:
            if self._floor_cal_state == "scanning":
                self._floor_cal_hint = hint

    def floor_cal_status(self) -> dict:
        with self._lock:
            # The persisted flag is what gates calibration; report the same thing
            # so the UI never keeps asking for a floor the map already has.
            confirmed = self._floor_cal_confirmed or self._floor_confirmed_in_meta_locked()
            return {
                "state": self._floor_cal_state,
                "hint": self._floor_cal_hint,
                "confidence": round(self._floor_cal_confidence, 3),
                "confirmed": confirmed,
                "pending_mapping": self._floor_cal_pending_mapping,
                "mapping_unlock": self._floor_cal_mapping_unlock,
                "level": dict(self._floor_level_info),
                # True only while floor cal is active for mapping — not for localization-only
                # SLAM when baseline lacks a confirmed floor frame.
                "required": (
                    self._floor_cal_state == "scanning"
                    or (
                        self._floor_cal_pending_mapping
                        and self._needs_floor_cal_locked()
                        and not confirmed
                    )
                ),
            }

    def process_floor_cal_sample(
        self,
        depth_m: np.ndarray,
        map_T_optical: np.ndarray,
        gravity_up_map: np.ndarray | None,
    ) -> None:
        from handheld.map_manager.floor_calibrator import get_calibrator

        with self._lock:
            if self._floor_cal_state != "scanning":
                return
            intr = self._intrinsics
            tap = self._floor_tap
            self._floor_tap = None
        if intr is None:
            return
        _, _, fx, fy, cx, cy = intr
        calibrator = get_calibrator()
        if tap is not None:
            sample = calibrator.process_tap(
                depth_m,
                map_T_optical,
                (fx, fy, cx, cy),
                (tap[0], tap[1]),
                gravity_up_map,
            )
        else:
            # Automatic detection only tells the user whether a floor is in view;
            # the tap decides which surface becomes z=0 and where the origin is.
            sample = calibrator.process(
                depth_m,
                map_T_optical,
                (fx, fy, cx, cy),
                gravity_up_map,
            )
            if sample.ready:
                sample.ready = False
                sample.hint = "Floor found — tap it to set the origin"
            elif sample.hint == "Hold steady — detecting floor…":
                sample.hint = "Tap the floor in the camera view"
            with self._lock:
                # Keep a rejected tap's reason on screen long enough to read.
                if self._floor_tap_result and time.monotonic() - self._floor_tap_result_at < 4.0:
                    sample.hint = self._floor_tap_result
        with self._lock:
            self._floor_cal_hint = sample.hint
            self._floor_cal_confidence = sample.confidence
            if not sample.ready:
                if tap is not None:
                    self._floor_tap_result = sample.hint
                    self._floor_tap_result_at = time.monotonic()
                    log.info("floor_cal: tap rejected — %s", sample.hint)
                    user_notice(sample.hint, "warning")
                    return
                now = time.monotonic()
                if now - getattr(self, "_floor_cal_last_log", 0.0) >= 2.0:
                    self._floor_cal_last_log = now
                    log.info(
                        "floor_cal: not ready — hint=%r conf=%.2f inlier_ratio=%.2f pointing=%s",
                        sample.hint,
                        sample.confidence,
                        sample.inlier_ratio,
                        sample.pointing_at_floor,
                    )
                return
            if sample.origin_map is not None:
                origin = np.asarray(sample.origin_map, dtype=np.float64)
            else:
                origin = (
                    np.asarray(sample.normal_map, dtype=np.float64) * calibrator.mean_floor_height()
                )
            level = self._level_from_floor_locked(sample.normal_map, origin, gravity_up_map)
            self._scene.lock_from_floor_cal(level.T_scene_map)
            self._store.persist_meta()
            self._floor_cal_confirmed = True
            self._floor_cal_state = "done"
            self._floor_tap_normal = (
                np.asarray(sample.normal_map, dtype=np.float64).reshape(3).copy()
            )
            self._floor_tap_origin = np.asarray(origin, dtype=np.float64).reshape(3).copy()
            if self._floor_cal_pending_mapping:
                self._floor_cal_mapping_unlock = True
            log.info(
                "Floor calibrated: normal=(%.3f, %.3f, %.3f) conf=%.2f mode=%s tilt=%s",
                sample.normal_map[0],
                sample.normal_map[1],
                sample.normal_map[2],
                sample.confidence,
                level.mode,
                "n/a" if level.tilt_deg is None else f"{level.tilt_deg:.2f}°",
            )
        user_notice(
            "Floor set — scene origin placed at the tapped point"
            if sample.origin_map is not None
            else "Floor set",
            "success",
        )

    def _level_from_floor_locked(self, normal, origin, gravity_up):
        """!Apply the level-floor settings; record the outcome for status/meta."""
        from handheld.app_settings import assume_level_floor, floor_snap_deg
        from handheld.map_manager.floor_level import level_scene_frame

        result = level_scene_frame(
            normal,
            origin,
            gravity_up,
            assume_level=assume_level_floor(),
            snap_deg=floor_snap_deg(),
        )
        self._store._meta.update(result.meta)
        info = dict(result.meta)
        info["tilt_deg"] = info.pop("floor_tilt_deg")
        info["level"] = info.pop("floor_level")
        info["mode"] = info.pop("floor_level_mode")
        info.pop("floor_plane_scene", None)
        self._floor_level_info.update(info)
        return result

    def locked_floor_plane(self):
        """!One-shot tap floor as ``(normal, origin, T_scene_map)``, or None."""
        with self._lock:
            if self._floor_tap_normal is None or self._floor_tap_origin is None:
                return None
            if not (self._floor_cal_confirmed or self._floor_confirmed_in_meta_locked()):
                return None
            return (
                self._floor_tap_normal.copy(),
                self._floor_tap_origin.copy(),
                self._store.map_frame_align_matrix().copy(),
            )

    # ── ROS ingest (non-blocking — heavy work on worker threads) ──────────────

    def scene_frame(self) -> SceneFrame:
        """!Scene-frame transform for viewer, detections, and Scenescape publish."""
        return self._scene

    def map_frame_align_matrix(self) -> np.ndarray:
        """!``T_scene_map`` (legacy name ``map_frame_align``)."""
        return self._scene.T_scene_map()

    def map_to_scene_points(self, pts: np.ndarray) -> np.ndarray:
        return self._scene.map_to_scene_points(pts)

    def map_to_scene_pose(self, pose: np.ndarray) -> np.ndarray:
        return self._scene.map_to_scene_pose(pose)

    def ingest_cloud_map(self, pts: np.ndarray, cols: np.ndarray | None = None) -> None:
        """!Queue RTAB-Map /cloud_map for viewer preview and save gather.

        Points remain in the SLAM map frame; ``T_scene_map`` is applied in the viewer.

        A post-loop-closure local rebuild (tiny cloud after a large session map)
        is ignored so Save / Send Map cannot freeze only the loop neighborhood.
        """
        if len(pts) == 0:
            return
        with self._lock:
            if not self._slam_running:
                return
            kept = 0 if self._latest_cloud_pts is None else len(self._latest_cloud_pts)
            if config.is_transient_cloud_collapse(len(pts), kept):
                log.warning(
                    "Ignoring collapsed /cloud_map (%d pts) — keeping session cloud (%d pts)",
                    len(pts),
                    kept,
                )
                return
            self._latest_cloud_pts = pts
            if cols is not None and len(cols) == len(pts):
                self._latest_cloud_cols = cols
            elif self._latest_cloud_cols is not None and len(self._latest_cloud_cols) != len(pts):
                self._latest_cloud_cols = None
        self._put_latest(self._cloud_queue, pts)

    @staticmethod
    def _put_latest(q: queue.Queue, item) -> None:
        try:
            q.put_nowait(item)
        except queue.Full:
            try:
                q.get_nowait()
            except queue.Empty:
                pass
            try:
                q.put_nowait(item)
            except queue.Full:
                pass

    def _cloud_worker(self) -> None:
        while True:
            pts = self._cloud_queue.get()
            if pts is None:
                break
            try:
                with self._lock:
                    gen = getattr(self, "_map_gen", 0)
                preview = fast_preview_filter(pts)
                with self._lock:
                    current_map_gen = getattr(self, "_map_gen", 0)
                    if current_map_gen != gen:
                        continue
                    store = getattr(self, "_store", None)
                    has_baseline = bool(getattr(store, "has_baseline", False))
                    current = self._live_cloud_pts if has_baseline else self._live_pts
                    if config.is_transient_cloud_collapse(len(preview), len(current)):
                        continue
                    if has_baseline:
                        self._live_cloud_pts = preview
                    else:
                        self._live_pts = preview
                    self._publish_bins_locked()
            except Exception as exc:
                log.debug("cloud worker: %s", exc)

    def set_camera_intrinsic(
        self, width: int, height: int, fx: float, fy: float, cx: float, cy: float
    ) -> None:
        with self._lock:
            self._intrinsics = (width, height, fx, fy, cx, cy)

    def camera_intrinsics(self) -> tuple[int, int, float, float, float, float] | None:
        """!Return (width, height, fx, fy, cx, cy) when camera_info has been received."""
        with self._lock:
            return self._intrinsics

    def reset_live(self) -> None:
        """!Clear in-session live clouds; keep persisted baseline or recalled session."""
        with self._lock:
            self._map_gen += 1
            self._live_cloud_pts = np.zeros((0, 3), dtype=np.float32)
            self._latest_cloud_pts = None
            self._latest_cloud_cols = None
            if not self._store.has_baseline and not has_session():
                self._live_pts = np.zeros((0, 3), dtype=np.float32)
            self._publish_bins_locked()
        self._drain_queue(self._cloud_queue)

    def reload_baseline_from_disk(self) -> None:
        """!Re-read the baseline point cloud/metadata after a mapping-bundle recall.

        Refuses while SLAM is running — recalling into an active mapping/
        localization session is not supported yet (no merge/conflict resolution).
        """
        with self._lock:
            if self._slam_running:
                log.warning("reload_baseline_from_disk: skipped — SLAM is running")
                return
            self._store.reload()
            self._sync_floor_cal_from_meta_locked()
            self._live_pts = np.zeros((0, 3), dtype=np.float32)
            self._publish_bins_locked()
        log.info("Baseline reloaded from disk after Scenescape recall")

    def switch_scene(self) -> bool:
        """!Drop all in-memory session state and load the active scene's map.

        Call after ``config.set_active_scene`` so the viewer shows the newly
        opened scene (or nothing for a fresh one) instead of the previous scan.
        Returns False while SLAM is running.
        """
        with self._lock:
            if self._slam_running:
                log.warning("switch_scene: skipped — SLAM is running")
                return False
            self._reset_session_state_locked()
            self._store.reload()
            self._sync_floor_cal_from_meta_locked()
            self._publish_bins_locked()
        self._reset_session_helpers()
        try:
            from handheld.map_manager.tag_observations import get_tag_store

            get_tag_store().clear()
        except Exception:
            log.warning("switch_scene: tag store reset failed", exc_info=True)
        log.info(
            "Switched to scene map %s (%d baseline points)",
            config.MAP_DIR,
            len(self._store.baseline_points),
        )
        return True

    def _reset_session_state_locked(self) -> None:
        self._map_gen += 1
        self._live_pts = np.zeros((0, 3), dtype=np.float32)
        self._live_cloud_pts = np.zeros((0, 3), dtype=np.float32)
        self._latest_cloud_pts = None
        self._latest_cloud_cols = None
        self._tracking_since = None
        self._loc_state = "idle"
        self._slam_running = False
        self._mapping_enabled = True
        self._floor_cal_state = "idle"
        self._floor_cal_pending_mapping = False
        self._floor_cal_mapping_unlock = False
        self._floor_cal_confirmed = False
        self._floor_cal_hint = ""
        self._floor_cal_confidence = 0.0
        self._floor_tap_normal = None
        self._floor_tap_origin = None
        self._floor_level_info = {}

    def _reset_session_helpers(self) -> None:
        self._drain_queue(self._cloud_queue)
        try:
            from handheld.ros import cloud_map_bridge

            cloud_map_bridge.clear_cloud()
        except Exception:
            pass
        if config.ALIGN_GRAVITY_FROM_IMU:
            from handheld.map_manager.gravity_estimator import get_estimator

            get_estimator().reset()
        from handheld.map_manager.floor_calibrator import get_calibrator

        get_calibrator().reset()

    def clear_all_maps(self) -> tuple[bool, str]:
        """!Delete every persisted scan artifact so the scene can be mapped again."""
        from handheld.map_manager.map_wipe import wipe_scene_files
        from handheld.map_manager.session_recorder import clear_sessions
        from handheld.map_manager.session_store import clear_session

        self._store.clear()
        clear_session()
        clear_sessions()
        try:
            from handheld.map_manager.tag_observations import get_tag_store

            get_tag_store().clear()
        except Exception:
            log.warning("clear_all_maps: tag store reset failed", exc_info=True)
        leftover = wipe_scene_files(config.MAP_DIR, config.DATA_ROOT)

        with self._lock:
            self._reset_session_state_locked()
            self._publish_bins_locked()
        self._reset_session_helpers()
        if leftover or os.path.isfile(config.RTABMAP_DB):
            log.error("Map clear left artifacts: %s", leftover or config.RTABMAP_DB)
            return False, "Map clear failed — some scan files could not be removed"
        log.info("All persisted map data cleared, including reconstructed mesh and sessions")
        return True, "Map cleared — mesh and session artifacts removed"

    def autosave_session(self) -> None:
        """!Lightweight save on SLAM stop / app quit — session file only."""
        with self._lock:
            if self._has_committed_baseline_locked():
                pts = self._committed_baseline_points_locked().copy()
            elif len(self._session_points_locked()) > 0:
                pts = self._session_points_locked().copy()
            else:
                return
        try:
            save_session(pts)
        except Exception as exc:
            log.warning("autosave failed: %s", exc)

    @staticmethod
    def _drain_queue(q: queue.Queue) -> None:
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                break

    def map_presence(self) -> dict:
        """!Live baseline presence for the viewer status line.

        Uses the in-memory store so Clear Map cannot keep showing a Saved vN
        line from a stale disk reread while files are still being removed.
        """
        from handheld.map_manager.persistence import live_baseline_presence

        with self._lock:
            return live_baseline_presence(
                self._store.has_baseline,
                self._store.meta,
                len(self._store.baseline_points),
            )

    def _has_committed_baseline_locked(self) -> bool:
        """!True when a saved baseline exists on disk / in the baseline store."""
        return self._store.has_baseline

    def _committed_baseline_points_locked(self) -> np.ndarray:
        """!Return the saved baseline geometry only (never session-only edits)."""
        if not self._store.has_baseline:
            return np.zeros((0, 3), dtype=np.float32)
        return self._store.baseline_points

    def _session_points_locked(self) -> np.ndarray:
        """!Return live session geometry only (pre-commit / transient state)."""
        return self._live_pts

    def _finalize_saved_map_locked(self, pts: np.ndarray) -> None:
        """!Promote the current session result into the committed baseline state."""
        self._live_pts = pts.copy()
        self._live_cloud_pts = pts.copy()
        self._refresh_baseline_view_locked()
        self._publish_bins_locked()

    # ── HTTP getters ──────────────────────────────────────────────────────────

    def get_baseline_bin(self) -> bytes:
        with self._lock:
            return self._baseline_bin

    def get_preview_bin(self) -> bytes:
        with self._lock:
            return self._preview_bin

    def get_colors_json(self) -> bytes:
        with self._lock:
            return self._colors_json

    # ── Save / commit ─────────────────────────────────────────────────────────

    @staticmethod
    def _floor_align_step_for_save(glb_path: str) -> np.ndarray:
        """!Compute floor/gravity align matrix at save without baking into assets."""
        from handheld.glb_export.coordinate_frames import (
            floor_align_step_for_glb,
            floor_align_step_for_up_normal,
        )

        if not config.ALIGN_FLOOR_ON_SAVE:
            return np.eye(4, dtype=np.float64)

        if config.ALIGN_GRAVITY_FROM_IMU:
            from handheld.map_manager.gravity_estimator import get_estimator

            estimator = get_estimator()
            up = estimator.map_up_vector()
            if up is not None:
                log.info(
                    "Floor align step from IMU gravity (%d samples)",
                    estimator.sample_count(),
                )
                return floor_align_step_for_up_normal(up)
            log.info(
                "IMU gravity insufficient (%d/%d samples) — OBB floor step",
                estimator.sample_count(),
                config.IMU_GRAVITY_MIN_SAMPLES,
            )

        step = floor_align_step_for_glb(glb_path)
        if not np.allclose(step, np.eye(4), atol=1e-9):
            log.info("Floor align step from OBB")
        return step

    def _rtab_cloud_points(self, *, min_pts: int = 0) -> np.ndarray:
        """!Best RTAB ``/cloud_map`` snapshot (map frame)."""
        with self._lock:
            candidates = []
            if self._latest_cloud_pts is not None:
                candidates.append(self._latest_cloud_pts.copy())
            if len(self._live_cloud_pts):
                candidates.append(self._live_cloud_pts.copy())
            if len(self._live_pts):
                candidates.append(self._live_pts.copy())
        best = np.zeros((0, 3), dtype=np.float32)
        for pts in candidates:
            if len(pts) > len(best):
                best = pts
        if min_pts and len(best) < min_pts:
            return np.zeros((0, 3), dtype=np.float32)
        return best

    def _gather_map_points(self) -> np.ndarray:
        """!Best-effort full map cloud for commit/export from RTAB ``/cloud_map``."""
        rtab = self._rtab_cloud_points()
        if len(rtab) >= config.RTAB_MIN_GATHER_POINTS:
            return rtab
        if len(rtab) > 0:
            log.warning(
                "save: RTAB cloud sparse (%d pts) — waiting for fuller /cloud_map",
                len(rtab),
            )
            return rtab
        log.warning("save: no RTAB /cloud_map yet — cannot commit")
        return np.zeros((0, 3), dtype=np.float32)

    def _gather_commit_points(self) -> np.ndarray:
        """!Point cloud to freeze as the new baseline on save.

        Anchor on RTAB ``/cloud_map`` only. ``baseline_points.bin`` is a cached
        snapshot of the last RTAB commit — not a parallel edited map.
        """
        gathered = self._gather_map_points()

        pts = voxel_downsample(gathered, config.EXTRACT_VOXEL)
        log.info("save: RTAB gather %d → %d pts", len(gathered), len(pts))
        return pts

    def save_map_local(self, *, on_progress=None) -> tuple[bool, str]:
        """!Persist map to local disk (baseline + session + GLB). No Scenescape upload."""
        import open3d as o3d

        # Localization is read-only for *new geometry*. Remeshing the already-
        # committed point cloud is safe and is how a ballooned Poisson GLB gets
        # rebuilt without starting a mapping session.
        remesh_only = False
        stored = self._store.baseline_points
        if not self.mapping_enabled:
            if len(stored) >= config.RTAB_MIN_GATHER_POINTS:
                remesh_only = True
                pts = stored
                log.info(
                    "save: remeshing committed baseline (%d pts) — no live mapping session",
                    len(pts),
                )
            else:
                return False, "Localization is read-only — switch to mapping mode to save changes"
        else:
            pts = self._gather_commit_points()
            if len(pts) == 0 and len(stored) >= config.RTAB_MIN_GATHER_POINTS:
                remesh_only = True
                pts = stored
                log.info(
                    "save: no live /cloud_map — remeshing committed baseline (%d pts)", len(pts)
                )

        if len(pts) == 0:
            return False, "No map data — scan while localized before saving"
        color_pcd = None
        with self._lock:
            cpts = None if self._latest_cloud_pts is None else self._latest_cloud_pts.copy()
            ccols = None if self._latest_cloud_cols is None else self._latest_cloud_cols.copy()
        export_cols = colors_from_cloud(pts, cpts, ccols)
        if export_cols is None:
            stored_cols = self._store.baseline_colors
            if stored_cols is not None and len(stored_cols) == len(pts):
                export_cols = stored_cols
                log.info("save: using %d persisted mapping colours", len(export_cols))
        if export_cols is None:
            export_cols = colorize_points_from_session(pts)
            stored_pts = self._store.baseline_points
            stored_cols = self._store.baseline_colors
            if stored_cols is not None and len(stored_pts) and len(stored_cols) == len(stored_pts):
                prior_cols = colors_from_cloud(
                    pts,
                    stored_pts,
                    stored_cols,
                    max_dist=2.0 * config.PREVIEW_VOXEL,
                )
                if prior_cols is not None:
                    prior_hit = np.any(prior_cols > 0, axis=1)
                    if export_cols is None:
                        export_cols = prior_cols
                        filled = int(prior_hit.sum())
                    else:
                        unhit = ~np.any(export_cols > 0, axis=1)
                        fill = unhit & prior_hit
                        export_cols[fill] = prior_cols[fill]
                        filled = int(fill.sum())
                    if filled:
                        log.info("save: %d points coloured from the saved map", filled)
        if export_cols is not None:
            color_pcd = o3d.geometry.PointCloud()
            color_pcd.points = o3d.utility.Vector3dVector(pts.astype(np.float64))
            color_pcd.colors = o3d.utility.Vector3dVector(export_cols.astype(np.float64))
            log.info("save: mesh paint source has %d coloured mapped points", len(export_cols))
        else:
            log.warning("save: no mapping RGB available — mesh will be untextured")

        if on_progress:
            on_progress("Creating mesh…")

        tag_note = ""
        try:
            from handheld.map_manager.apriltag_scene_align import place_tags_on_save

            tag_note = place_tags_on_save(self, pts)
            if tag_note:
                log.info("save: %s", tag_note)
        except Exception:
            log.exception("save: tag placement failed")
            tag_note = "Tags not placed"

        fd, glb_path = tempfile.mkstemp(suffix=".glb", prefix="handheld_map_")
        os.close(fd)
        try:
            map_frame_align = self._store.map_frame_align_matrix()
            preferred_up = map_frame_align[:3, :3].T @ np.array([0.0, 0.0, 1.0], dtype=np.float64)
            export_pcd = o3d.geometry.PointCloud()
            export_pcd.points = o3d.utility.Vector3dVector(pts.astype(np.float64))
            if export_cols is not None:
                export_pcd.colors = o3d.utility.Vector3dVector(export_cols.astype(np.float64))
            wrote = cloud_to_glb(
                export_pcd,
                glb_path,
                voxel_size=config.EXTRACT_VOXEL,
                poisson_depth=config.EXPORT_POISSON_DEPTH,
                density_trim_quantile=config.EXPORT_DENSITY_TRIM_QUANTILE,
                sor_neighbors=config.EXPORT_SOR_NEIGHBORS,
                sor_std_ratio=config.EXPORT_SOR_STD_RATIO,
                normal_radius=config.EXPORT_NORMAL_RADIUS,
                normal_max_nn=config.EXPORT_NORMAL_MAX_NN,
                preferred_up=preferred_up,
                max_vertex_distance=config.EXPORT_MESH_MAX_VERTEX_DISTANCE,
                height_margin=config.EXPORT_MESH_HEIGHT_MARGIN,
                color_pcd=color_pcd,
                hole_fill_radius=config.EXPORT_HOLE_FILL_RADIUS_M,
            )
            if not wrote:
                return False, "GLB export failed"

            geom_src = "rtab_cloud" if config.RTAB_MAP_AUTHORITY else "mixed"

            manual_align = self._store.meta.get("align_source") == "manual"
            skip_auto_align = (
                manual_align
                or self._store.meta.get("align_source") == "floor_cal"
                or self._store.meta.get("floor_cal_confirmed")
                or self._floor_cal_confirmed
            )
            if config.ALIGN_FLOOR_ON_SAVE and not skip_auto_align:
                step = self._floor_align_step_for_save(glb_path)
                if not np.allclose(step, np.eye(4), atol=1e-9):
                    map_frame_align = step @ map_frame_align

            meta = self._store.commit(
                pts,
                glb_path,
                scene_uid=self._store.meta.get("scene_uid"),
                map_frame_align=map_frame_align,
                geometry_source=geom_src,
                colors=export_cols,
            )
            session_meta = save_session(pts)
            with self._lock:
                self._finalize_saved_map_locked(pts)

            saved = (
                f"{'Remeshed' if remesh_only else 'Map saved locally'} "
                f"(baseline v{meta['version']}, {session_meta['point_count']} pts)"
            )
            if tag_note:
                saved = f"{saved}. {tag_note}"
            return True, saved
        finally:
            try:
                os.remove(glb_path)
            except OSError:
                pass

    def install_reconstructed_glb(
        self,
        glb_path: str,
        session_id: str | None = None,
    ) -> tuple[bool, str]:
        """!Install a mapping-service GLB as the viewer baseline mesh."""
        import shutil
        from datetime import datetime

        if not os.path.isfile(glb_path) or os.path.getsize(glb_path) < 128:
            return False, "Reconstructed GLB is missing or empty"

        config.ensure_map_dir()
        shutil.copy2(glb_path, config.BASELINE_GLB)

        map_frame_align = self._store.map_frame_align_matrix()
        # The GLB is already registered to the SLAM map frame by map_T_model.
        # Never recompute floor-align from the mesh here: reconstruction artifacts
        # corrupt the OBB estimate and overwrite the valid SLAM map_frame_align.

        note = "MapAnything reconstruction"
        if session_id:
            note += f" from session {session_id}"

        meta_path = config.BASELINE_META
        prev_version = 0
        scene_uid = None
        if os.path.isfile(meta_path):
            try:
                with open(meta_path, encoding="utf-8") as fh:
                    old = json.load(fh)
                prev_version = int(old.get("version", 0))
                scene_uid = old.get("scene_uid")
            except Exception:
                pass

        meta = {
            "version": prev_version + 1,
            "scene_uid": scene_uid,
            "committed_at": datetime.now(UTC).isoformat(),
            "point_count": 0,
            "source": "mapping_service",
            "session_id": session_id,
            "map_frame_align": np.asarray(map_frame_align, dtype=np.float64).reshape(4, 4).tolist(),
            "T_scene_map": np.asarray(map_frame_align, dtype=np.float64).reshape(4, 4).tolist(),
            "scene_frame_frozen": True,
        }
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, indent=2)
        self._store.sync_meta(meta)

        with self._lock:
            self._refresh_baseline_view_locked()
            self._publish_bins_locked()

        size_kb = os.path.getsize(config.BASELINE_GLB) // 1024
        log.info("Installed reconstructed GLB (%d KB): %s", size_kb, note)
        return True, f"Reconstructed mesh installed ({size_kb} KB)"

    def publish_baseline_to_scenescape(self) -> tuple[bool, str]:
        """!Upload current baseline.glb to Scenescape when configured."""
        cfg = load_scenescape_config()
        if not cfg:
            return False, "Scenescape not configured"

        if not os.path.isfile(config.BASELINE_GLB):
            return False, f"No GLB at {config.BASELINE_GLB}"

        try:
            from handheld.map_manager.scenescape_sync import publish_baseline_glb

            log.info("Publishing baseline to Scenescape…")
            scene_uid, sync_msg = publish_baseline_glb(config.BASELINE_GLB)
            if scene_uid:
                self._store.update_scene_uid(scene_uid)
                log.info("Scenescape publish OK: %s", sync_msg)
                return True, sync_msg
            log.error("Scenescape publish failed: %s", sync_msg)
            return False, sync_msg
        except Exception as exc:
            log.error("Scenescape publish failed: %s", exc)
            return False, str(exc)

    def commit_and_upload(self) -> tuple[bool, str]:
        """!Upload to Scenescape, re-saving from live SLAM data when available."""
        ok, msg = self.save_map_local()
        if not ok:
            if os.path.isfile(config.BASELINE_GLB):
                log.info(
                    "No live map to re-save (%s) — uploading existing baseline.glb",
                    msg,
                )
                pub_ok, pub_msg = self.publish_baseline_to_scenescape()
                if pub_ok:
                    return True, pub_msg
                return False, pub_msg
            return False, msg

        if not load_scenescape_config():
            return True, msg

        if not os.path.isfile(config.BASELINE_GLB):
            return True, msg + " (no GLB for upload)"

        pub_ok, pub_msg = self.publish_baseline_to_scenescape()
        if pub_ok:
            return True, msg + f" + {pub_msg}"
        return False, msg + f" — Scenescape: {pub_msg}"

    # ── Internal ──────────────────────────────────────────────────────────────

    def _load_persisted_state(self) -> None:
        """!Recall baseline or last session map on startup."""
        with self._lock:
            self._sync_floor_cal_from_meta_locked()
            if self._store.has_baseline:
                log.info(
                    "Recalled baseline v%d (%d pts)",
                    self._store.meta.get("version", 0),
                    len(self._store.baseline_points),
                )
            elif has_session():
                pts, meta = load_session()
                self._live_pts = pts
                log.info(
                    "Recalled session v%d (%d pts)",
                    meta.get("version", 0),
                    len(pts),
                )
            self._refresh_baseline_view_locked()
            self._publish_bins_locked()

    def _refresh_baseline_view(self) -> None:
        with self._lock:
            self._refresh_baseline_view_locked()

    def _refresh_baseline_view_locked(self) -> None:
        if self._has_committed_baseline_locked():
            self._baseline_bin = points_to_viewer_bin(self._committed_baseline_points_locked())
        else:
            self._baseline_bin = b""
        self._colors_json = json.dumps(config.load_colors()).encode()

    def _publish_bins_locked(self) -> None:
        if self._has_committed_baseline_locked():
            base_pts = self._committed_baseline_points_locked()
        elif len(self._session_points_locked()) > 0:
            base_pts = self._session_points_locked()
        else:
            base_pts = np.zeros((0, 3), dtype=np.float32)

        if len(base_pts) > 0:
            self._baseline_bin = points_to_viewer_bin(base_pts)
        else:
            self._baseline_bin = b""
        # Live /cloud_map preview during an active baseline session.
        if self._has_committed_baseline_locked() and len(self._live_cloud_pts) > 0:
            self._preview_bin = points_to_viewer_bin(self._live_cloud_pts)
        else:
            self._preview_bin = b""


_instance: MapManager | None = None


def get_manager() -> MapManager:
    global _instance
    if _instance is None:
        _instance = MapManager()
    return _instance
