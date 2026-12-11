# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Scene frame contract — single transform for display and Scenescape publish.

See docs/developer-guide/map-scene-architecture.md.  SLAM geometry and poses remain in the
RTAB ``map`` frame.  ``T_scene_map`` (stored as ``map_frame_align`` / ``T_scene_map``
in baseline metadata) is applied only when crossing to the viewer, object
tracking, MQTT/REST publish, and Scenescape upload.

    T_scene_entity = T_scene_map @ T_map_entity
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from handheld.glb_export.coordinate_frames import transform_points, transform_pose

if TYPE_CHECKING:
    from handheld.map_manager.baseline_store import BaselineStore

# Persisted metadata keys (``map_frame_align`` kept for existing clients/JS).
META_T_SCENE_MAP = "T_scene_map"
META_T_LEGACY = "map_frame_align"
META_FROZEN = "scene_frame_frozen"
META_SOURCE = "align_source"


def sync_scene_frame_meta(meta: dict) -> dict:
    """!Ensure ``T_scene_map`` and ``map_frame_align`` stay in sync."""
    if META_T_LEGACY in meta and META_T_SCENE_MAP not in meta:
        meta[META_T_SCENE_MAP] = meta[META_T_LEGACY]
    elif META_T_SCENE_MAP in meta and META_T_LEGACY not in meta:
        meta[META_T_LEGACY] = meta[META_T_SCENE_MAP]
    return meta


class SceneFrame:
    """!Read/write ``T_scene_map`` for one baseline store."""

    def __init__(self, store: BaselineStore) -> None:
        self._store = store

    def T_scene_map(self) -> np.ndarray:
        """!Rigid map → scene transform (4×4)."""
        return self._store.map_frame_align_matrix()

    def is_frozen(self) -> bool:
        """!True when ``T_scene_map`` must not be auto-updated mid-session."""
        meta = self._store.meta
        if meta.get(META_FROZEN):
            return True
        # Legacy maps: floor-cal or manual align treated as frozen.
        return bool(
            meta.get("floor_cal_confirmed")
            or meta.get(META_SOURCE) in ("floor_cal", "manual", "apriltag", "apriltag+floor")
        )

    def map_to_scene_points(self, pts: np.ndarray) -> np.ndarray:
        """!Apply ``T_scene_map`` to N×3 map-frame points."""
        T = self.T_scene_map()
        if len(pts) == 0 or np.allclose(T, np.eye(4), atol=1e-9):
            return pts
        return transform_points(pts, T)

    def map_to_scene_pose(self, map_T_entity: np.ndarray) -> np.ndarray:
        """!Apply ``T_scene_map`` to a 4×4 map-frame pose."""
        T = self.T_scene_map()
        if np.allclose(T, np.eye(4), atol=1e-9):
            return map_T_entity
        return transform_pose(map_T_entity, T)

    def lock(self, T_scene_map: np.ndarray, *, source: str) -> None:
        """!Set and freeze ``T_scene_map`` (floor cal, save, or manual edit)."""
        mat = np.asarray(T_scene_map, dtype=np.float64).reshape(4, 4)
        self._store.set_map_frame_align(mat)
        meta = self._store._meta
        meta[META_SOURCE] = source
        meta[META_FROZEN] = True
        meta[META_T_SCENE_MAP] = mat.tolist()
        # Uniform scale baked into the linear block (Sim(3) from AprilTag align).
        try:
            s = float(np.linalg.norm(mat[:3, 0]))
            meta["align_scale"] = s
        except Exception:
            pass
        if source == "floor_cal":
            meta["floor_cal_confirmed"] = True
        elif source.startswith("apriltag"):
            meta["floor_cal_confirmed"] = True

    def lock_from_floor_cal(self, T_scene_map: np.ndarray) -> None:
        self.lock(T_scene_map, source="floor_cal")

    def lock_manual(self, T_scene_map: np.ndarray) -> None:
        self.lock(T_scene_map, source="manual")
