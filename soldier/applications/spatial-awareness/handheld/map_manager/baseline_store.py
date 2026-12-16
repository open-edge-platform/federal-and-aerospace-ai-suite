# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Local write-through cache for committed map baselines."""

import json
import logging
import os
import shutil
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from handheld.map_manager import config
from handheld.map_manager.points_codec import (
    load_colors_bin,
    load_points_bin,
    save_colors_bin,
    save_points_bin,
)
from handheld.map_manager.scene_frame import sync_scene_frame_meta

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger(__name__)


class BaselineStore:
    """!Persists baseline point cloud, GLB, and metadata on disk."""

    def __init__(self):
        config.ensure_map_dir()
        self._baseline_pts = load_points_bin(config.BASELINE_POINTS)
        self._baseline_cols = load_colors_bin(config.BASELINE_COLORS, len(self._baseline_pts))
        self._meta = self._load_meta()

    @property
    def has_baseline(self) -> bool:
        return len(self._baseline_pts) > 0

    def reload(self) -> None:
        """!Re-read baseline points + metadata from disk (e.g. after a mapping-bundle recall)."""
        self._baseline_pts = load_points_bin(config.BASELINE_POINTS)
        self._baseline_cols = load_colors_bin(config.BASELINE_COLORS, len(self._baseline_pts))
        self._meta = self._load_meta()

    @property
    def baseline_points(self) -> "np.ndarray":
        return self._baseline_pts

    @property
    def baseline_colors(self) -> "np.ndarray | None":
        return self._baseline_cols

    @property
    def meta(self) -> dict:
        return dict(self._meta)

    def _load_meta(self) -> dict:
        if not os.path.isfile(config.BASELINE_META):
            return {"version": 0, "scene_uid": None, "committed_at": None}
        try:
            with open(config.BASELINE_META, encoding="utf-8") as fh:
                meta = json.load(fh)
            return sync_scene_frame_meta(meta)
        except Exception as exc:
            log.warning("baseline_meta load failed: %s", exc)
            return {"version": 0, "scene_uid": None, "committed_at": None}

    def map_frame_align_matrix(self) -> "np.ndarray":
        """!Cumulative SLAM map → baseline/display frame (4×4)."""
        import numpy as np

        raw = self._meta.get("map_frame_align")
        if raw is None:
            return np.eye(4, dtype=np.float64)
        try:
            return np.asarray(raw, dtype=np.float64).reshape(4, 4)
        except (TypeError, ValueError):
            return np.eye(4, dtype=np.float64)

    def set_map_frame_align(self, mat: "np.ndarray") -> None:
        """!Replace cumulative map→scene alignment (legacy name ``map_frame_align``)."""
        import numpy as np

        mat_list = np.asarray(mat, dtype=np.float64).reshape(4, 4).tolist()
        self._meta["map_frame_align"] = mat_list
        self._meta["T_scene_map"] = mat_list
        sync_scene_frame_meta(self._meta)

    def persist_meta(self) -> None:
        """!Write current metadata to disk without bumping baseline version."""
        with open(config.BASELINE_META, "w", encoding="utf-8") as fh:
            json.dump(self._meta, fh, indent=2)

    def set_baseline_points(self, pts: "np.ndarray") -> None:
        """!Replace in-memory baseline points and write baseline.bin."""
        import numpy as np

        self._baseline_pts = np.asarray(pts, dtype=np.float32)
        save_points_bin(config.BASELINE_POINTS, self._baseline_pts)

    def commit(
        self,
        points_map_frame: "np.ndarray",
        glb_src_path: str,
        scene_uid: str | None = None,
        *,
        map_frame_align: "np.ndarray | None" = None,
        geometry_source: str | None = None,
        colors: "np.ndarray | None" = None,
    ) -> dict:
        """!Freeze a new baseline from the given map-frame point cloud."""
        import numpy as np

        pts = np.asarray(points_map_frame, dtype=np.float32)
        save_points_bin(config.BASELINE_POINTS, pts)
        self._baseline_pts = pts
        if colors is not None and len(colors) == len(pts):
            save_colors_bin(config.BASELINE_COLORS, colors)
            self._baseline_cols = np.asarray(colors, dtype=np.float32)[:, :3]
        else:
            self._baseline_cols = load_colors_bin(config.BASELINE_COLORS, len(pts))

        if glb_src_path and os.path.isfile(glb_src_path):
            shutil.copy2(glb_src_path, config.BASELINE_GLB)
            shutil.copy2(glb_src_path, os.path.join(config.MAP_DIR, "contributor.glb"))

        version = int(self._meta.get("version", 0)) + 1
        prev_align = self._meta.get("map_frame_align")
        # Carry alignment provenance forward.  ``save_map_local`` /
        # ``install_reconstructed_glb`` only re-run the floor/gravity auto-align step
        # when the map is NOT already floor-cal/manual aligned.  That step computes a
        # *full* leveling transform from the raw geometry and composes it onto the
        # existing align (``step @ map_frame_align``).  If these guard fields are lost
        # here, the next save no longer knows the map is already level and double-
        # applies the leveling — rotating the whole scene by ~2× the floor angle and
        # destroying the map ("geometry shuffled in 3D").  Preserve them like scene_uid.
        prev_align_source = self._meta.get("align_source")
        prev_floor_cal_confirmed = self._meta.get("floor_cal_confirmed")
        prev_tag_centers = self._meta.get("tag_centers_map")
        prev_tag_scene = self._meta.get("tag_centers_scene")
        prev_tag_pending = self._meta.get("tag_markers_pending")
        self._meta = {
            "version": version,
            "scene_uid": scene_uid,
            "committed_at": datetime.now(UTC).isoformat(),
            "point_count": int(len(pts)),
        }
        if geometry_source:
            self._meta["geometry_source"] = geometry_source
        if prev_align_source is not None:
            self._meta["align_source"] = prev_align_source
        if prev_floor_cal_confirmed is not None:
            self._meta["floor_cal_confirmed"] = prev_floor_cal_confirmed
        if prev_tag_centers is not None:
            self._meta["tag_centers_map"] = prev_tag_centers
        if prev_tag_scene is not None:
            self._meta["tag_centers_scene"] = prev_tag_scene
        if prev_tag_pending is not None:
            self._meta["tag_markers_pending"] = prev_tag_pending
        if map_frame_align is not None:
            self._meta["map_frame_align"] = (
                np.asarray(map_frame_align, dtype=np.float64).reshape(4, 4).tolist()
            )
        elif prev_align is not None:
            self._meta["map_frame_align"] = prev_align
        sync_scene_frame_meta(self._meta)
        self._meta["scene_frame_frozen"] = True
        with open(config.BASELINE_META, "w", encoding="utf-8") as fh:
            json.dump(self._meta, fh, indent=2)
        log.info(
            "Baseline committed v%d (%d points, scene=%s)",
            version,
            len(pts),
            scene_uid,
        )
        return dict(self._meta)

    def sync_meta(self, meta: dict) -> None:
        """!Replace in-memory metadata (e.g. after GLB-only install)."""
        self._meta = dict(meta)

    def update_scene_uid(self, scene_uid: str) -> None:
        """!Persist Scenescape scene UUID without bumping baseline version."""
        self._meta["scene_uid"] = scene_uid
        with open(config.BASELINE_META, "w", encoding="utf-8") as fh:
            json.dump(self._meta, fh, indent=2)

    def clear(self) -> None:
        """!Remove committed baseline files and reset in-memory state."""
        from pathlib import Path

        import numpy as np

        self._baseline_pts = np.zeros((0, 3), dtype=np.float32)
        self._baseline_cols = None
        self._meta = {"version": 0, "scene_uid": None, "committed_at": None}
        # Remove canonical baseline artifacts first.
        for path in (
            config.BASELINE_POINTS,
            config.BASELINE_COLORS,
            config.BASELINE_META,
            config.BASELINE_GLB,
            config.MAPPING_BUNDLE_ZIP,
        ):
            try:
                os.remove(path)
            except FileNotFoundError:
                continue
            except OSError as exc:
                log.warning("Failed removing baseline artifact %s: %s", path, exc)

        # Also remove any stale GLB files left in the map dir.
        # This prevents old reconstructed meshes from lingering in UI after clear.
        map_dir = Path(config.MAP_DIR)
        if map_dir.is_dir():
            for path in map_dir.glob("*.glb"):
                try:
                    path.unlink()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    log.warning("Failed removing stale mesh artifact %s: %s", path, exc)
        log.info("Baseline cleared")
