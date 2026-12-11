# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Umeyama Sim(3) alignment of AprilTag centers into the scene frame.

Given corresponding tag centers in the native SLAM frame and in the scene
frame, solve ``p_scene ≈ s R p_native + t`` and return a 4×4 transform with
uniform scale baked into the linear block.

Detection itself lives elsewhere (live RGB only). This module is pure math.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Product default: apply Sim(3) even when |s-1| is large; abort only on bad RMSE.
DEFAULT_SCALE_LOOSE = 0.5
DEFAULT_SCALE_TIGHT = 0.02  # |s-1| ≤ this → treat as metric (still store s)
DEFAULT_MAX_RMSE_M = 0.15
DEFAULT_MIN_TAGS = 3
DEFAULT_COLLINEAR_EPS = 1e-4


class AlignError(ValueError):
    """!Raised when tag correspondences cannot produce a usable Sim(3)."""


@dataclass(frozen=True)
class AlignResult:
    """!Solved similarity and diagnostics."""

    T_scene_native: np.ndarray  # 4×4, linear block = s R
    scale: float
    rmse_m: float
    tag_ids: tuple[str, ...]
    metric_ok: bool  # |s-1| within tight band

    @property
    def matrix(self) -> np.ndarray:
        return self.T_scene_native


def _as_nx3(points, *, name: str) -> np.ndarray:
    arr = np.asarray(points, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 3:
        raise AlignError(f"{name} must be N×3, got shape {arr.shape}")
    if arr.shape[0] < DEFAULT_MIN_TAGS:
        raise AlignError(f"need ≥{DEFAULT_MIN_TAGS} tags, got {arr.shape[0]}")
    return arr


def points_collinear(points: np.ndarray, eps: float = DEFAULT_COLLINEAR_EPS) -> bool:
    """!True when all points lie on (or very near) a single line."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if pts.shape[0] < 3:
        return True
    origin = pts[0]
    vecs = pts[1:] - origin
    # Cross products of consecutive span vectors; all near-zero ⇒ collinear.
    crosses = np.cross(vecs[:-1], vecs[1:])
    if crosses.ndim == 1:
        crosses = crosses.reshape(1, 3)
    norms = np.linalg.norm(crosses, axis=1)
    span = float(np.linalg.norm(vecs, axis=1).max())
    if span < eps:
        return True
    return bool(np.all(norms < eps * max(span, 1.0)))


def umeyama_sim3(
    native: np.ndarray,
    scene: np.ndarray,
    *,
    max_rmse_m: float = DEFAULT_MAX_RMSE_M,
    scale_tight: float = DEFAULT_SCALE_TIGHT,
    scale_loose_min: float = DEFAULT_SCALE_LOOSE,
    scale_loose_max: float = 2.0,
) -> AlignResult:
    """!Solve Sim(3) mapping *native* centers → *scene* centers (Umeyama).

    @param native  N×3 tag centers in the SLAM / ARKit frame.
    @param scene   N×3 corresponding centers in the scene frame (same order).
    @return        AlignResult with 4×4 ``T_scene_native`` (scale in linear part).
    @raises AlignError on collinear sets, degenerate scale, or high RMSE.
    """
    X = _as_nx3(native, name="native")
    Y = _as_nx3(scene, name="scene")
    if X.shape[0] != Y.shape[0]:
        raise AlignError(f"native/scene count mismatch: {X.shape[0]} vs {Y.shape[0]}")
    if points_collinear(X) or points_collinear(Y):
        raise AlignError("tag centers are collinear — need ≥3 non-collinear tags")

    n = X.shape[0]
    mu_x = X.mean(axis=0)
    mu_y = Y.mean(axis=0)
    Xc = X - mu_x
    Yc = Y - mu_y

    var_x = float(np.sum(Xc * Xc) / n)
    if var_x < 1e-12:
        raise AlignError("native tag spread is degenerate")

    # Covariance Σ_yx = (1/n) Ycᵀ Xc  →  3×3
    cov = (Yc.T @ Xc) / n
    U, S, Vt = np.linalg.svd(cov)
    d = np.linalg.det(U @ Vt)
    D = np.diag([1.0, 1.0, 1.0 if d >= 0.0 else -1.0])
    R = U @ D @ Vt
    if np.linalg.det(R) < 0:
        # Numerical guard (should already be handled by D).
        D[2, 2] = -1.0
        R = U @ D @ Vt

    s = float(np.trace(np.diag(S) @ D) / var_x)
    if not (scale_loose_min <= s <= scale_loose_max):
        raise AlignError(
            f"scale {s:.4f} outside [{scale_loose_min:.2f}, {scale_loose_max:.2f}] "
            "— check apriltag_size and tag placement"
        )

    t = mu_y - s * (R @ mu_x)
    T = np.eye(4, dtype=np.float64)
    T[:3, :3] = s * R
    T[:3, 3] = t

    pred = (s * (X @ R.T)) + t
    rmse = float(np.sqrt(np.mean(np.sum((pred - Y) ** 2, axis=1))))
    if rmse > max_rmse_m:
        raise AlignError(f"alignment RMSE {rmse:.3f} m exceeds {max_rmse_m:.3f} m")

    return AlignResult(
        T_scene_native=T,
        scale=s,
        rmse_m=rmse,
        tag_ids=(),
        metric_ok=abs(s - 1.0) <= scale_tight,
    )


def solve_from_correspondences(
    pairs: dict[str, tuple[np.ndarray, np.ndarray]],
    *,
    max_rmse_m: float = DEFAULT_MAX_RMSE_M,
) -> AlignResult:
    """!Solve from ``{tag_id: (p_native, p_scene)}`` with ≥3 non-collinear tags.

    @param pairs  Tag id → (native XYZ, scene XYZ) meters.
    """
    if len(pairs) < DEFAULT_MIN_TAGS:
        raise AlignError(f"need ≥{DEFAULT_MIN_TAGS} corresponding tags, got {len(pairs)}")
    ids = sorted(pairs.keys())
    native = np.vstack([np.asarray(pairs[i][0], dtype=np.float64).reshape(3) for i in ids])
    scene = np.vstack([np.asarray(pairs[i][1], dtype=np.float64).reshape(3) for i in ids])
    result = umeyama_sim3(native, scene, max_rmse_m=max_rmse_m)
    return AlignResult(
        T_scene_native=result.T_scene_native,
        scale=result.scale,
        rmse_m=result.rmse_m,
        tag_ids=tuple(ids),
        metric_ok=result.metric_ok,
    )


def cached_tags_match_scene(
    centers_native: dict,
    T_scene_native,
    scene_markers: dict,
    *,
    max_rmse_m: float = DEFAULT_MAX_RMSE_M,
    min_tags: int = DEFAULT_MIN_TAGS,
) -> tuple[bool, float, int]:
    """!True when cached native tag centers land on the scene markers.

    Applies the saved ``T_scene_native`` and compares corresponding ids. A fresh
    Umeyama solve is not used: that would accept any three tags. Returns
    ``(ok, rmse_m, matched_count)``. ``ok`` is false when fewer than *min_tags*
    ids correspond.
    """
    T = np.asarray(T_scene_native, dtype=np.float64).reshape(4, 4)
    residuals = []
    for tid, native in centers_native.items():
        key = str(tid)
        if key not in scene_markers:
            continue
        point = np.asarray(native, dtype=np.float64).reshape(3)
        pred = (T @ np.array([point[0], point[1], point[2], 1.0]))[:3]
        scene = np.asarray(scene_markers[key], dtype=np.float64).reshape(3)
        residuals.append(pred - scene)
    matched = len(residuals)
    if matched < min_tags:
        return False, float("inf"), matched
    err = np.vstack(residuals)
    rmse = float(np.sqrt(np.mean(np.sum(err * err, axis=1))))
    return rmse <= max_rmse_m, rmse, matched


def glb_replace_allowed(meta: dict, scene_markers: dict | None) -> tuple[bool, str]:
    """!Whether a saved map may replace the scene GLB.

    Cached tag centers that match the scene registry are enough. A saved
    ``apriltag`` align source covers maps saved before centers were stored.
    A scene with no AprilTags has no frame to align to, so the device's
    floor-calibrated frame becomes the scene frame. ``scene_markers`` is None
    when the registry could not be read.
    """
    source = str((meta or {}).get("align_source") or "")
    if scene_markers is None:
        if source.startswith("apriltag"):
            return True, "saved AprilTag alignment"
        return False, "Could not read the scene's AprilTags — check the connection and try again"
    raw_centers = (meta or {}).get("tag_centers_map") or {}
    centers = {}
    if isinstance(raw_centers, dict):
        for tid, xyz in raw_centers.items():
            try:
                centers[str(tid)] = np.asarray(xyz, dtype=np.float64).reshape(3)
            except (TypeError, ValueError):
                continue
    T = (meta or {}).get("T_scene_map") or (meta or {}).get("map_frame_align")
    markers = {
        str(k): np.asarray(v, dtype=np.float64).reshape(3) for k, v in (scene_markers or {}).items()
    }
    if centers and markers and T is not None:
        ok, rmse, matched = cached_tags_match_scene(centers, T, markers)
        if matched >= DEFAULT_MIN_TAGS:
            if ok:
                return True, (
                    f"cached AprilTags match the scene ({matched} tags, RMSE={rmse:.3f} m)"
                )
            return False, "Align with AprilTags before using this mesh as the scene map"
    if source.startswith("apriltag"):
        return True, "saved AprilTag alignment"
    if not markers:
        return True, "scene has no AprilTags — using this map's floor-calibrated frame"
    return False, "Align with AprilTags before using this mesh as the scene map"


def inter_tag_scale_ratio(
    native: np.ndarray,
    scene: np.ndarray,
) -> float:
    """!Median pairwise-distance ratio scene/native (independent scale check)."""
    X = _as_nx3(native, name="native")
    Y = _as_nx3(scene, name="scene")
    n = X.shape[0]
    ratios = []
    for i in range(n):
        for j in range(i + 1, n):
            dn = float(np.linalg.norm(X[i] - X[j]))
            ds = float(np.linalg.norm(Y[i] - Y[j]))
            if dn > 1e-6:
                ratios.append(ds / dn)
    if not ratios:
        raise AlignError("no usable inter-tag baselines")
    return float(np.median(ratios))


def apparent_tag_size_ok(
    apparent_m: float,
    expected_m: float,
    *,
    tol_frac: float = 0.25,
) -> bool:
    """!True when PnP-implied tag edge length is near the known physical size."""
    if expected_m <= 0 or apparent_m <= 0:
        return False
    return abs(apparent_m - expected_m) / expected_m <= tol_frac
