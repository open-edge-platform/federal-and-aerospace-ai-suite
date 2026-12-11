# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!AprilTag scene alignment — solve T_scene_map and sync CalibrationMarkers."""

from __future__ import annotations

import logging

import numpy as np

from handheld.map_manager.apriltag_align import AlignError, solve_from_correspondences
from handheld.map_manager.map_manager import get_manager
from handheld.map_manager.tag_observations import get_tag_store

log = logging.getLogger(__name__)


def fetch_scene_markers(client, scene_uid: str) -> dict[str, np.ndarray]:
    """!Return ``{apriltag_id: dims xyz}`` for a scene from the manager REST API."""
    markers = client.list_calibration_markers(scene_uid)
    out: dict[str, np.ndarray] = {}
    for row in markers:
        tid = str(row.get("apriltag_id") or "").strip()
        dims = row.get("dims") or []
        if not tid or len(dims) < 3:
            continue
        out[tid] = np.asarray(dims[:3], dtype=np.float64)
    return out


def upsert_scene_markers(
    client,
    scene_uid: str,
    centers_scene: dict[str, np.ndarray],
) -> int:
    """!POST/PUT CalibrationMarker rows for each tag center in scene meters."""
    written = 0
    for tid, xyz in centers_scene.items():
        marker_id = f"{scene_uid}_{tid}"
        payload = {
            "marker_id": marker_id,
            "apriltag_id": str(tid),
            "dims": [float(xyz[0]), float(xyz[1]), float(xyz[2])],
            "scene": scene_uid,
        }
        client.upsert_calibration_marker(payload)
        written += 1
    return written


def _remember_tag_centers(mgr, native: dict[str, np.ndarray]) -> None:
    """!Keep tag centers in baseline metadata so a later upload can match the scene."""
    store = getattr(mgr, "_store", None)
    if store is None or not native:
        return
    meta = getattr(store, "_meta", None)
    if not isinstance(meta, dict):
        return
    meta["tag_centers_map"] = {
        str(tid): np.asarray(xyz, dtype=np.float64).reshape(3).tolist()
        for tid, xyz in native.items()
    }


def align_to_scene_tags(
    *,
    scene_markers: dict[str, np.ndarray] | None = None,
    seed_markers: bool = False,
) -> dict:
    """!Solve and freeze ``T_scene_map`` from live mapping tag observations.

    If *scene_markers* is non-empty, solve Umeyama Sim(3) against those scene
    centers. Otherwise require an existing frozen floor frame and treat this
    device as the first mapper (identity relative to current T; optionally seed
    markers via the caller).

    @return dict with ok, message, scale, rmse_m, tag_ids, seeded.
    """
    store = get_tag_store()
    native = store.centers_map()
    if len(native) < 3:
        return {
            "ok": False,
            "message": f"Need ≥3 AprilTags while mapping (have {len(native)})",
            "unique_tags": len(native),
        }

    mgr = get_manager()
    scene = mgr._scene  # SceneFrame helper
    markers = scene_markers or {}

    try:
        if markers:
            pairs = {}
            for tid, p_native in native.items():
                if tid in markers:
                    pairs[tid] = (p_native, markers[tid])
            if len(pairs) < 3:
                return {
                    "ok": False,
                    "message": (
                        f"Need ≥3 tags that match the scene registry "
                        f"(observed {len(native)}, matched {len(pairs)})"
                    ),
                    "unique_tags": len(native),
                    "matched": len(pairs),
                    "retryable": True,
                }
            result = solve_from_correspondences(pairs)
            source = "apriltag"
            if scene.is_frozen():
                source = "apriltag+floor"
            scene.lock(result.T_scene_native, source=source)
            _remember_tag_centers(mgr, native)
            return {
                "ok": True,
                "message": (
                    f"Aligned to {len(result.tag_ids)} scene tags "
                    f"(s={result.scale:.4f}, RMSE={result.rmse_m:.3f} m)"
                ),
                "scale": result.scale,
                "rmse_m": result.rmse_m,
                "tag_ids": list(result.tag_ids),
                "metric_ok": result.metric_ok,
                "seeded": False,
                "T_scene_map": result.T_scene_native.tolist(),
            }

        # First mapper: keep current T_scene_map (floor cal) and expose tag poses
        # in scene frame for the caller to POST as CalibrationMarkers.
        if not scene.is_frozen():
            return {
                "ok": False,
                "message": "Lock the floor first, then Align to seed scene tags",
                "unique_tags": len(native),
                "floor_required": True,
            }
        T = scene.T_scene_map()
        centers_scene = {
            tid: (T @ np.array([p[0], p[1], p[2], 1.0], dtype=np.float64))[:3]
            for tid, p in native.items()
        }
        # Re-lock with apriltag provenance (same T, records align_source).
        scene.lock(T, source="apriltag+floor")
        _remember_tag_centers(mgr, native)
        return {
            "ok": True,
            "message": f"Scene tags ready to seed ({len(centers_scene)} tags)",
            "scale": float(np.linalg.norm(T[:3, 0])),
            "rmse_m": 0.0,
            "tag_ids": sorted(centers_scene.keys()),
            "metric_ok": True,
            "seeded": bool(seed_markers),
            "centers_scene": {k: v.tolist() for k, v in centers_scene.items()},
            "T_scene_map": T.tolist(),
        }
    except AlignError as exc:
        return {"ok": False, "message": str(exc), "unique_tags": len(native)}
    except Exception as exc:
        log.exception("align_to_scene_tags failed")
        return {"ok": False, "message": str(exc), "unique_tags": len(native)}


def _scene_centers_json(centers: dict) -> dict[str, list[float]]:
    return {str(tid): [float(p[0]), float(p[1]), float(p[2])] for tid, p in centers.items()}


def _linked_markers():
    """!``(client, scene_uid, markers)``. Markers is None when the scene cannot be read."""
    from handheld.map_manager.scenescape_config import build_scene_client, load_scenescape_config

    cfg = load_scenescape_config() or {}
    scene_uid = str(cfg.get("scene_uid") or "").strip()
    if not scene_uid:
        return None, "", None
    client = build_scene_client(cfg)
    if client is None:
        return None, scene_uid, None
    try:
        return client, scene_uid, fetch_scene_markers(client, scene_uid)
    except Exception as exc:
        log.warning("Could not fetch scene markers at save: %s", exc)
        return None, scene_uid, None


def place_tags_on_save(mgr, mesh_pts) -> str:
    """!Place tags from the whole walk and lock ``T_scene_map`` before the mesh commit.

    The mesh is still saved when tags cannot be placed. Marker rows are written
    only for a leader whose scene has none yet. The leader may reuse the one-shot
    tap floor plane; otherwise tag centers define the floor via SVD.
    """
    from handheld.map_manager.tag_observations import get_tag_store
    from handheld.map_manager.tag_placement import place_tags, placeable_centers

    samples = get_tag_store().map_samples()
    client, scene_uid, markers = _linked_markers()
    centers = placeable_centers(samples, mesh_pts)
    floor_plane = mgr.locked_floor_plane()
    result = place_tags(
        samples,
        mesh_pts,
        markers,
        floor_plane=floor_plane if not markers else None,
        centers=centers,
    )
    if result.T_scene_map is None:
        return result.message

    mgr._scene.lock(result.T_scene_map, source="apriltag+floor")
    get_tag_store().set_placed(result.centers_map)
    _remember_tag_centers(mgr, result.centers_map)
    meta = mgr._store._meta
    meta["tag_centers_scene"] = _scene_centers_json(result.centers_scene)
    if not result.seed:
        meta["tag_markers_pending"] = False
        return result.message

    if client is not None and scene_uid and markers is not None:
        try:
            n = upsert_scene_markers(client, scene_uid, result.centers_scene)
            meta["tag_markers_pending"] = False
            return f"{result.message}; seeded {n} markers"
        except Exception as exc:
            log.exception("Marker seed failed for scene %s", scene_uid)
            meta["tag_markers_pending"] = True
            return f"{result.message}; marker seed will retry on upload ({exc})"

    meta["tag_markers_pending"] = True
    return f"{result.message}; markers will be written when the scene is linked"


def seed_pending_markers(client, scene_uid: str) -> str:
    """!Write leader markers on a later upload if the scene is still empty."""
    mgr = get_manager()
    store = getattr(mgr, "_store", None)
    meta = getattr(store, "_meta", None) if store is not None else None
    if not isinstance(meta, dict) or not meta.get("tag_markers_pending"):
        return ""
    try:
        existing = fetch_scene_markers(client, scene_uid)
    except Exception as exc:
        log.warning("Could not check markers before seed: %s", exc)
        return ""
    if existing:
        meta["tag_markers_pending"] = False
        try:
            store.persist_meta()
        except Exception:
            log.exception("Could not clear pending marker flag")
        return ""
    raw = meta.get("tag_centers_scene") or {}
    centers = {str(tid): np.asarray(xyz, dtype=np.float64).reshape(3) for tid, xyz in raw.items()}
    if len(centers) < 3:
        return ""
    try:
        n = upsert_scene_markers(client, scene_uid, centers)
    except Exception as exc:
        log.exception("Deferred marker seed failed for scene %s", scene_uid)
        return f"marker seed failed: {exc}"
    meta["tag_markers_pending"] = False
    try:
        store.persist_meta()
    except Exception:
        log.exception("Could not persist marker seed")
    return f"seeded {n} markers"
