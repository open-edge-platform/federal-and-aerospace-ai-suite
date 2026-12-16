# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Place AprilTags when a map is saved.

Sightings accumulate for the whole walk. A tag is kept only when its samples
agree and its center lies in the saved mesh. Those centers define the floor
plane. The first scene writes that plane's positions once; a later scene
solves against the stored markers and does not write them again.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from handheld.glb_export.coordinate_frames import align_matrix_from_up_normal
from handheld.map_manager.apriltag_align import (
    DEFAULT_MIN_TAGS,
    AlignError,
    solve_from_correspondences,
)

MIN_SAMPLES = 5
INLIER_RADIUS_M = 0.08
MAX_SPREAD_M = 0.15
MESH_MARGIN_M = 0.5
PLANE_INLIER_M = 0.08


@dataclass
class TagPlacement:
    """!Result of a save-time placement. ``T`` is None when tags were not placed."""

    centers_map: dict[str, np.ndarray]
    T_scene_map: np.ndarray | None
    centers_scene: dict[str, np.ndarray]
    seed: bool
    message: str


def _median_center(points: np.ndarray) -> np.ndarray:
    return np.median(points, axis=0)


def robust_center(points: np.ndarray) -> np.ndarray | None:
    """!Median, then the mean of samples within ``INLIER_RADIUS_M``."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if pts.shape[0] < MIN_SAMPLES:
        return None
    med = _median_center(pts)
    dist = np.linalg.norm(pts - med, axis=1)
    if float(np.median(dist)) > MAX_SPREAD_M:
        return None
    inliers = pts[dist <= INLIER_RADIUS_M]
    if inliers.shape[0] < MIN_SAMPLES:
        return None
    spread = float(np.max(np.linalg.norm(inliers - med, axis=1)))
    if spread > MAX_SPREAD_M:
        return None
    return np.mean(inliers, axis=0)


def centers_in_mesh(
    centers: dict[str, np.ndarray],
    mesh_pts: np.ndarray,
    *,
    margin_m: float = MESH_MARGIN_M,
) -> dict[str, np.ndarray]:
    """!Drop centers more than ``margin_m`` outside the mesh bounds."""
    pts = np.asarray(mesh_pts, dtype=np.float64).reshape(-1, 3)
    if pts.shape[0] == 0 or not centers:
        return {}
    lo = pts.min(axis=0) - margin_m
    hi = pts.max(axis=0) + margin_m
    kept = {}
    for tid, center in centers.items():
        c = np.asarray(center, dtype=np.float64).reshape(3)
        if np.all(c >= lo) and np.all(c <= hi):
            kept[str(tid)] = c
    return kept


def _fit_plane(points: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """!Return (unit normal, centroid). Normal prefers +Z."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if pts.shape[0] < 3:
        return None
    centroid = pts.mean(axis=0)
    _, _, vt = np.linalg.svd(pts - centroid, full_matrices=False)
    normal = vt[-1]
    n = float(np.linalg.norm(normal))
    if n < 1e-9:
        return None
    normal = normal / n
    if normal[2] < 0.0:
        normal = -normal
    return normal, centroid


def floor_inliers(
    centers: dict[str, np.ndarray],
) -> tuple[dict[str, np.ndarray], np.ndarray, np.ndarray] | None:
    """!Refit once and drop centers farther than ``PLANE_INLIER_M`` from the plane."""
    if len(centers) < DEFAULT_MIN_TAGS:
        return None
    pts = np.vstack(list(centers.values()))
    fitted = _fit_plane(pts)
    if fitted is None:
        return None
    normal, _centroid = fitted
    kept = {}
    for tid, center in centers.items():
        dist = abs(float(np.dot(normal, center - _centroid)))
        if dist <= PLANE_INLIER_M:
            kept[tid] = center
    if len(kept) < DEFAULT_MIN_TAGS:
        return None
    refit = _fit_plane(np.vstack(list(kept.values())))
    if refit is None:
        return None
    return kept, refit[0], refit[1]


def transform_from_floor_plane(
    centers: dict[str, np.ndarray],
) -> tuple[np.ndarray, dict[str, np.ndarray]] | None:
    """!Rigid map→scene transform that lays the tag plane on scene z = 0."""
    fitted = floor_inliers(centers)
    if fitted is None:
        return None
    kept, normal, centroid = fitted
    rotation = align_matrix_from_up_normal(normal, source="apriltag floor")
    rotated = rotation[:3, :3] @ centroid
    translation = np.eye(4, dtype=np.float64)
    translation[2, 3] = -float(rotated[2])
    transform = translation @ rotation
    scene = {}
    for tid, center in kept.items():
        hom = np.array([center[0], center[1], center[2], 1.0], dtype=np.float64)
        scene[tid] = (transform @ hom)[:3]
    return transform, scene


def apply_T(transform: np.ndarray, centers: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    out = {}
    mat = np.asarray(transform, dtype=np.float64).reshape(4, 4)
    for tid, center in centers.items():
        hom = np.array([center[0], center[1], center[2], 1.0], dtype=np.float64)
        out[str(tid)] = (mat @ hom)[:3]
    return out


def placeable_centers(
    samples: dict[str, list[np.ndarray]],
    mesh_pts: np.ndarray,
) -> dict[str, np.ndarray]:
    """!Robust centre per tag, restricted to tags that lie in the saved mesh."""
    robust = {}
    for tid, points in samples.items():
        center = robust_center(np.asarray(points, dtype=np.float64))
        if center is not None:
            robust[str(tid)] = center
    return centers_in_mesh(robust, mesh_pts)


def place_tags(
    samples: dict[str, list[np.ndarray]],
    mesh_pts: np.ndarray,
    scene_markers: dict[str, np.ndarray] | None,
    floor_plane: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None,
    centers: dict[str, np.ndarray] | None = None,
) -> TagPlacement:
    """!Filter samples, then either seed a new floor or solve against markers.

    ``scene_markers`` is None when the scene registry could not be read. An
    empty dict means the scene has no markers yet, so this session is the leader.
    ``floor_plane`` is ``(normal, origin, T_scene_map)`` from the one-shot floor
    lock; a leader uses it instead of fitting a plane to three tag centres, which
    also keeps tags on a sloped floor instead of rejecting them.
    """
    kept = centers if centers is not None else placeable_centers(samples, mesh_pts)
    if len(kept) < DEFAULT_MIN_TAGS:
        return TagPlacement(
            centers_map=kept,
            T_scene_map=None,
            centers_scene={},
            seed=False,
            message=f"Tags not placed (have {len(kept)} in the mesh, need {DEFAULT_MIN_TAGS})",
        )

    markers = scene_markers or {}
    if scene_markers:
        pairs = {}
        for tid, native in kept.items():
            if tid in markers:
                pairs[tid] = (native, np.asarray(markers[tid], dtype=np.float64).reshape(3))
        if len(pairs) < DEFAULT_MIN_TAGS:
            return TagPlacement(
                centers_map=kept,
                T_scene_map=None,
                centers_scene={},
                seed=False,
                message=(
                    f"Tags not placed ({len(pairs)} match the scene, need {DEFAULT_MIN_TAGS})"
                ),
            )
        try:
            result = solve_from_correspondences(pairs)
        except AlignError as exc:
            return TagPlacement(
                centers_map=kept,
                T_scene_map=None,
                centers_scene={},
                seed=False,
                message=f"Tags not placed ({exc})",
            )
        return TagPlacement(
            centers_map={tid: kept[tid] for tid in pairs},
            T_scene_map=result.T_scene_native,
            centers_scene=apply_T(result.T_scene_native, {tid: kept[tid] for tid in pairs}),
            seed=False,
            message=(
                f"Aligned to {len(pairs)} floor tags "
                f"(s={result.scale:.3f}, RMSE={result.rmse_m:.3f} m)"
            ),
        )

    if floor_plane is not None:
        normal, origin, T = floor_plane
        on_floor = {
            tid: c
            for tid, c in kept.items()
            if abs(float(np.dot(c - origin, normal))) <= PLANE_INLIER_M
        }
        if len(on_floor) < DEFAULT_MIN_TAGS:
            return TagPlacement(
                centers_map=kept,
                T_scene_map=None,
                centers_scene={},
                seed=False,
                message=f"Tags not placed ({len(on_floor)} of {len(kept)} lie on the floor)",
            )
        return TagPlacement(
            centers_map=on_floor,
            T_scene_map=np.asarray(T, dtype=np.float64).reshape(4, 4),
            centers_scene=apply_T(T, on_floor),
            seed=True,
            message=f"Floor set from the walk; {len(on_floor)} tags placed on it",
        )

    leader = transform_from_floor_plane(kept)
    if leader is None:
        return TagPlacement(
            centers_map=kept,
            T_scene_map=None,
            centers_scene={},
            seed=False,
            message="Tags not placed (they are not on one floor plane)",
        )
    transform, scene = leader
    return TagPlacement(
        centers_map={tid: kept[tid] for tid in scene},
        T_scene_map=transform,
        centers_scene=scene,
        seed=True,
        message=f"Floor set from {len(scene)} tags",
    )
