# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Recover RGB for mapped points from RTAB /cloud_map or session keyframes."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)


def colors_from_cloud(
    pts: np.ndarray,
    cloud_pts: np.ndarray | None,
    cloud_cols: np.ndarray | None,
    max_dist: float | None = None,
) -> np.ndarray | None:
    """!Nearest-neighbour RGB from a coloured /cloud_map onto *pts*.

    With ``max_dist`` set, points farther than that from any source point are
    left black (0, 0, 0) so callers can fill them from another source.
    """
    if cloud_pts is None or cloud_cols is None:
        return None
    if len(cloud_pts) == 0 or len(cloud_cols) != len(cloud_pts) or len(pts) == 0:
        return None
    try:
        import open3d as o3d
    except ImportError:
        return None
    src = o3d.geometry.PointCloud()
    src.points = o3d.utility.Vector3dVector(np.asarray(cloud_pts, dtype=np.float64)[:, :3])
    src.colors = o3d.utility.Vector3dVector(
        np.clip(np.asarray(cloud_cols, dtype=np.float64)[:, :3], 0, 1)
    )
    tree = o3d.geometry.KDTreeFlann(src)
    cols = np.asarray(src.colors)
    out = np.zeros((len(pts), 3), dtype=np.float32)
    max_d2 = None if max_dist is None else float(max_dist) ** 2
    for i, p in enumerate(np.asarray(pts, dtype=np.float64)):
        _, idx, d2 = tree.search_knn_vector_3d(p, 1)
        if max_d2 is not None and d2[0] > max_d2:
            continue
        out[i] = cols[idx[0]]
    return out


def colorize_points_from_session(
    pts: np.ndarray, session_dir: Path | None = None
) -> np.ndarray | None:
    """!Project session keyframe JPEGs onto mapped points (optical Z-forward)."""
    if len(pts) == 0:
        return None
    if session_dir is None:
        from handheld.map_manager.session_recorder import latest_completed_session

        session_dir = latest_completed_session()
    if session_dir is None:
        return None
    manifest_path = Path(session_dir) / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
    except Exception as exc:
        log.warning("session colorize: manifest read failed: %s", exc)
        return None
    frames = manifest.get("frames") or []
    intr = manifest.get("intrinsics") or {}
    fx, fy = float(intr.get("fx") or 0), float(intr.get("fy") or 0)
    cx, cy = float(intr.get("cx") or 0), float(intr.get("cy") or 0)
    width, height = int(intr.get("width") or 0), int(intr.get("height") or 0)
    if not frames or fx <= 0 or fy <= 0 or width <= 0 or height <= 0:
        return None
    try:
        import cv2
    except ImportError:
        log.warning("session colorize: OpenCV not available")
        return None
    from handheld.map_manager.mesh_align import location_to_matrix

    acc = np.zeros((len(pts), 3), dtype=np.float64)
    hits = np.zeros(len(pts), dtype=np.int32)
    pts_h = np.hstack([np.asarray(pts, dtype=np.float64)[:, :3], np.ones((len(pts), 1))])
    used = 0
    for frame in frames:
        rel = frame.get("file")
        loc = frame.get("camera_location")
        if not rel or not loc:
            continue
        img_path = Path(session_dir) / rel
        if not img_path.is_file():
            continue
        bgr = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
        if bgr is None:
            continue
        h, w = bgr.shape[:2]
        map_T_opt = location_to_matrix(loc)
        try:
            opt_T_map = np.linalg.inv(map_T_opt)
        except np.linalg.LinAlgError:
            continue
        cam = (opt_T_map @ pts_h.T).T
        z = cam[:, 2]
        valid = z > 0.2
        u = np.rint(fx * cam[:, 0] / np.where(valid, z, 1.0) + cx).astype(np.int32)
        v = np.rint(fy * cam[:, 1] / np.where(valid, z, 1.0) + cy).astype(np.int32)
        valid &= (u >= 0) & (u < w) & (v >= 0) & (v < h) & (z < 8.0)
        if not np.any(valid):
            continue
        rgb = bgr[v[valid], u[valid], ::-1].astype(np.float64)
        acc[valid] += rgb
        hits[valid] += 1
        used += 1
    ok = hits > 0
    if not np.any(ok) or used == 0:
        log.warning("session colorize: no projections hit (%d frames)", len(frames))
        return None
    out = np.zeros((len(pts), 3), dtype=np.float32)
    out[ok] = (acc[ok] / hits[ok, None] / 255.0).astype(np.float32)
    log.info(
        "session colorize: %d/%d points from %d keyframes in %s",
        int(ok.sum()),
        len(pts),
        used,
        session_dir.name,
    )
    return out
