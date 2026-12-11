# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Pre-mapping floor plane detection from depth + IMU (AR-style calibration)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

from handheld.glb_export.coordinate_frames import rotation_align_normal_to_z
from handheld.map_manager import config

log = logging.getLogger(__name__)


@dataclass
class FloorCalSample:
    confidence: float
    inlier_ratio: float
    normal_map: np.ndarray
    hint: str
    pointing_at_floor: bool
    ready: bool
    # Set by a user tap: the floor point that becomes the scene origin.
    origin_map: np.ndarray | None = None


# Tap plane fit: pixels around the tap used for a one-shot RANSAC plane.
TAP_SEED_HALF_PX = 24
TAP_SEED_MIN_POINTS = 80
TAP_SEED_MIN_INLIER_RATIO = 0.6


def _backproject_optical(
    depth_m: np.ndarray,
    fx: float,
    fy: float,
    cx: float,
    cy: float,
    *,
    row_start_frac: float = 0.35,
    stride: int = 4,
) -> np.ndarray:
    """!Return N×3 points in the optical frame (Z forward, dense floor region)."""
    h, w = depth_m.shape
    row0 = int(h * row_start_frac)
    zs = depth_m[row0:h:stride, ::stride]
    valid = (zs >= config.DEPTH_MIN_M) & (zs <= config.FLOOR_CAL_MAX_DEPTH_M)
    if np.count_nonzero(valid) < config.FLOOR_CAL_MIN_POINTS // 4:
        return np.zeros((0, 3), dtype=np.float64)

    v_idx, u_idx = np.nonzero(valid)
    v_idx = v_idx * stride + row0
    u_idx = u_idx * stride
    z = zs[valid].astype(np.float64)
    x = (u_idx.astype(np.float64) - cx) * z / fx
    y = (v_idx.astype(np.float64) - cy) * z / fy
    return np.stack([x, y, z], axis=1)


def _transform_points(map_T_optical: np.ndarray, pts_optical: np.ndarray) -> np.ndarray:
    if len(pts_optical) == 0:
        return pts_optical
    rot = map_T_optical[:3, :3]
    trans = map_T_optical[:3, 3]
    return (pts_optical @ rot.T) + trans


def _backproject_window(
    depth_m: np.ndarray,
    fx: float,
    fy: float,
    cx: float,
    cy: float,
    u: int,
    v: int,
    half: int,
) -> np.ndarray:
    """!Full-resolution optical-frame points from a square window around (u, v)."""
    h, w = depth_m.shape
    r0, r1 = max(0, v - half), min(h, v + half + 1)
    c0, c1 = max(0, u - half), min(w, u + half + 1)
    zs = depth_m[r0:r1, c0:c1]
    valid = (zs >= config.DEPTH_MIN_M) & (zs <= config.FLOOR_CAL_MAX_DEPTH_M)
    if not np.any(valid):
        return np.zeros((0, 3), dtype=np.float64)
    v_idx, u_idx = np.nonzero(valid)
    z = zs[valid].astype(np.float64)
    x = ((u_idx + c0).astype(np.float64) - cx) * z / fx
    y = ((v_idx + r0).astype(np.float64) - cy) * z / fy
    return np.stack([x, y, z], axis=1)


def _fit_plane_svd(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """!Least-squares plane through ``pts``: (unit normal, centroid)."""
    centroid = pts.mean(axis=0)
    _, _, vt = np.linalg.svd(pts - centroid, full_matrices=False)
    normal = vt[-1]
    return normal / max(float(np.linalg.norm(normal)), 1e-9), centroid


def _camera_forward_map(map_T_optical: np.ndarray) -> np.ndarray:
    """!Optical +Z axis expressed in the map frame."""
    rot = map_T_optical[:3, :3]
    fwd = rot @ np.array([0.0, 0.0, 1.0], dtype=np.float64)
    n = float(np.linalg.norm(fwd))
    return fwd / n if n > 1e-9 else fwd


def _fit_plane_ransac(
    pts: np.ndarray,
    *,
    iterations: int | None = None,
    threshold_m: float | None = None,
) -> tuple[np.ndarray | None, float, float]:
    """!Return (unit normal, inlier ratio, plane offset d) where n·x = d for floor points."""
    n_pts = len(pts)
    if n_pts < 3:
        return None, 0.0, 0.0
    iters = iterations or config.FLOOR_CAL_RANSAC_ITERS
    thresh = threshold_m or config.FLOOR_CAL_PLANE_THRESH_M
    rng = np.random.default_rng()

    best_inliers = 0
    best_normal = None
    best_p0 = pts[0]

    for _ in range(iters):
        idx = rng.choice(n_pts, size=3, replace=False)
        p0, p1, p2 = pts[idx[0]], pts[idx[1]], pts[idx[2]]
        v1, v2 = p1 - p0, p2 - p0
        n = np.cross(v1, v2)
        norm = float(np.linalg.norm(n))
        if norm < 1e-9:
            continue
        n = n / norm
        dist = np.abs((pts - p0) @ n)
        inliers = int(np.count_nonzero(dist < thresh))
        if inliers > best_inliers:
            best_inliers = inliers
            best_normal = n
            best_p0 = p0

    if best_normal is None or best_inliers < config.FLOOR_CAL_MIN_INLIERS:
        return None, 0.0, 0.0

    # Compute plane offset d = n · centroid_of_inliers for a robust height estimate.
    inlier_mask = np.abs((pts - best_p0) @ best_normal) < thresh
    centroid = pts[inlier_mask].mean(axis=0) if np.any(inlier_mask) else best_p0
    d = float(np.dot(best_normal, centroid))

    ratio = best_inliers / n_pts
    return best_normal, ratio, d


class FloorCalibrator:
    """!Accumulate floor plane observations until confidence is high enough."""

    def __init__(self):
        self._normal_buf: list[np.ndarray] = []
        self._conf_buf: list[float] = []
        self._height_buf: list[float] = []
        self._plane_d = 0.0

    def reset(self) -> None:
        self._normal_buf.clear()
        self._conf_buf.clear()
        self._height_buf.clear()
        self._plane_d = 0.0

    def process(
        self,
        depth_m: np.ndarray,
        map_T_optical: np.ndarray,
        intrinsics: tuple[float, float, float, float],
        gravity_up_map: np.ndarray | None = None,
    ) -> FloorCalSample:
        fx, fy, cx, cy = intrinsics
        pts_opt = _backproject_optical(depth_m, fx, fy, cx, cy)
        if len(pts_opt) < config.FLOOR_CAL_MIN_POINTS // 4:
            return FloorCalSample(
                confidence=0.0,
                inlier_ratio=0.0,
                normal_map=np.array([0.0, 0.0, 1.0]),
                hint="Point the camera at the floor",
                pointing_at_floor=False,
                ready=False,
            )

        pts_map = _transform_points(map_T_optical, pts_opt)
        cam_fwd = _camera_forward_map(map_T_optical)
        pointing = True
        if gravity_up_map is not None:
            g = gravity_up_map / max(float(np.linalg.norm(gravity_up_map)), 1e-9)
            # Looking at floor: camera forward opposes gravity (down ≈ -up).
            tilt = float(np.dot(cam_fwd, g))
            pointing = tilt < -config.FLOOR_CAL_MIN_DOWN_DOT
            if not pointing:
                return FloorCalSample(
                    confidence=0.0,
                    inlier_ratio=0.0,
                    normal_map=g,
                    hint="Tilt the camera down toward the floor",
                    pointing_at_floor=False,
                    ready=False,
                )
        else:
            g = np.array([0.0, 0.0, 1.0], dtype=np.float64)

        normal, inlier_ratio, plane_d = _fit_plane_ransac(pts_map)
        if normal is None:
            return FloorCalSample(
                confidence=0.0,
                inlier_ratio=0.0,
                normal_map=g,
                hint="Scan a flat floor area — hold steady",
                pointing_at_floor=pointing,
                ready=False,
            )

        grav_ok = True
        if gravity_up_map is not None:
            # Plane normals are sign-ambiguous. Orient toward measured gravity rather
            # than map +Z, which is not reliable until this calibration is complete.
            if float(np.dot(normal, g)) < 0.0:
                normal = -normal
                plane_d = -plane_d
            ang = np.degrees(np.arccos(np.clip(float(np.dot(normal, g)), -1.0, 1.0)))
            grav_ok = ang <= config.FLOOR_CAL_GRAVITY_MAX_DEG
        elif normal[2] < 0.0:
            # Synthetic/no-IMU fallback: keep a deterministic sign while averaging.
            normal = -normal
            plane_d = -plane_d

        if not grav_ok:
            return FloorCalSample(
                confidence=0.0,
                inlier_ratio=inlier_ratio,
                normal_map=normal,
                hint=f"Floor differs from gravity by {ang:.0f} deg — try a different spot",
                pointing_at_floor=pointing,
                ready=False,
            )

        confidence = inlier_ratio * (
            0.5 + 0.5 * min(1.0, len(pts_map) / config.FLOOR_CAL_MIN_POINTS)
        )
        # Stability is the floor normal in the camera, not the SLAM map. A map
        # reset or a gravity-up vector with negative Z used to swing this buffer
        # by ~180 deg, so a good plane never counted as steady.
        rot = map_T_optical[:3, :3]
        normal_cam = rot.T @ normal
        normal_cam /= max(float(np.linalg.norm(normal_cam)), 1e-9)
        self._normal_buf.append(normal_cam)
        self._conf_buf.append(confidence)
        self._height_buf.append(plane_d)
        self._plane_d = plane_d
        if len(self._normal_buf) > config.FLOOR_CAL_BUFFER_FRAMES:
            self._normal_buf.pop(0)
            self._conf_buf.pop(0)
            self._height_buf.pop(0)

        mean_cam = np.mean(self._normal_buf, axis=0)
        mean_cam /= max(float(np.linalg.norm(mean_cam)), 1e-9)

        mean_conf = float(np.mean(self._conf_buf))
        stable = len(self._normal_buf) >= config.FLOOR_CAL_MIN_FRAMES
        if stable:
            spread = max(
                float(np.degrees(np.arccos(np.clip(float(np.dot(n, mean_cam)), -1.0, 1.0))))
                for n in self._normal_buf
            )
            stable = spread <= config.FLOOR_CAL_NORMAL_SPREAD_DEG

        ready = (
            stable
            and mean_conf >= config.FLOOR_CAL_MIN_CONFIDENCE
            and inlier_ratio >= config.FLOOR_CAL_MIN_INLIER_RATIO
        )

        hint = "Hold steady — detecting floor…"
        if ready:
            hint = "Floor locked"
        elif mean_conf < 0.3:
            hint = "Point at a clear, flat floor area"

        return FloorCalSample(
            confidence=mean_conf,
            inlier_ratio=inlier_ratio,
            normal_map=normal,
            hint=hint,
            pointing_at_floor=pointing,
            ready=ready,
        )

    def mean_floor_height(self) -> float:
        """!Return d = n·centroid for the latest floor plane (in the map frame)."""
        if self._height_buf:
            return float(self._plane_d)
        return 0.0

    def process_tap(
        self,
        depth_m: np.ndarray,
        map_T_optical: np.ndarray,
        intrinsics: tuple[float, float, float, float],
        uv: tuple[float, float],
        gravity_up_map: np.ndarray | None = None,
    ) -> FloorCalSample:
        """!Fit the floor plane the user tapped; ``uv`` is normalised image coords.

        One-shot RANSAC around the tap. On success ``origin_map`` is the tapped
        point projected onto the plane.
        """
        fx, fy, cx, cy = intrinsics
        h, w = depth_m.shape
        u = int(round(min(max(uv[0], 0.0), 1.0) * (w - 1)))
        v = int(round(min(max(uv[1], 0.0), 1.0) * (h - 1)))
        g = None
        if gravity_up_map is not None:
            g = gravity_up_map / max(float(np.linalg.norm(gravity_up_map)), 1e-9)

        def _fail(hint: str) -> FloorCalSample:
            return FloorCalSample(
                confidence=0.0,
                inlier_ratio=0.0,
                normal_map=g if g is not None else np.array([0.0, 0.0, 1.0]),
                hint=hint,
                pointing_at_floor=True,
                ready=False,
            )

        seed_opt = _backproject_window(depth_m, fx, fy, cx, cy, u, v, TAP_SEED_HALF_PX)
        if len(seed_opt) < TAP_SEED_MIN_POINTS:
            return _fail("No depth under that tap — tap a floor area closer to you")
        seed_map = _transform_points(map_T_optical, seed_opt)
        normal, ratio, _d = _fit_plane_ransac(seed_map, iterations=60)
        if normal is None or ratio < TAP_SEED_MIN_INLIER_RATIO:
            return _fail("That spot is not flat — tap open floor")

        if g is not None:
            if float(np.dot(normal, g)) < 0.0:
                normal = -normal
            ang = float(np.degrees(np.arccos(np.clip(float(np.dot(normal, g)), -1.0, 1.0))))
            if ang > config.FLOOR_CAL_GRAVITY_MAX_DEG:
                return _fail(f"That surface tilts {ang:.0f}° from level — tap the floor")
        elif normal[2] < 0.0:
            normal = -normal

        # Depth at the tap itself, projected onto the fitted plane.
        z0 = float(depth_m[v, u])
        if not (config.DEPTH_MIN_M <= z0 <= config.FLOOR_CAL_MAX_DEPTH_M):
            z0 = float(np.median(seed_opt[:, 2]))
        p_opt = np.array([(u - cx) * z0 / fx, (v - cy) * z0 / fy, z0], dtype=np.float64)
        p_map = _transform_points(map_T_optical, p_opt[None, :])[0]
        seed_c = seed_map.mean(axis=0)
        p_map = p_map - normal * float(np.dot(p_map - seed_c, normal))

        self._plane_d = float(np.dot(normal, p_map))
        self._height_buf = [self._plane_d]
        return FloorCalSample(
            confidence=1.0,
            inlier_ratio=float(ratio),
            normal_map=normal,
            hint="Floor set",
            pointing_at_floor=True,
            ready=True,
            origin_map=p_map,
        )

    def alignment_matrix_at(self, normal_map: np.ndarray, origin_map: np.ndarray) -> np.ndarray:
        """!4×4 that levels ``normal_map`` to +Z and puts ``origin_map`` at (0, 0, 0)."""
        normal = np.asarray(normal_map, dtype=np.float64).reshape(3)
        nrm = float(np.linalg.norm(normal))
        mat = np.eye(4, dtype=np.float64)
        if nrm >= 1e-9:
            mat[:3, :3] = rotation_align_normal_to_z(normal / nrm)
        mat[:3, 3] = -(mat[:3, :3] @ np.asarray(origin_map, dtype=np.float64).reshape(3))
        log.info(
            "floor tap align: normal=(%.3f, %.3f, %.3f) origin=(%.2f, %.2f, %.2f)",
            *(normal / nrm if nrm >= 1e-9 else normal),
            *origin_map,
        )
        return mat

    def alignment_matrix(self, normal_map: np.ndarray) -> np.ndarray:
        """!4×4 that levels ``normal_map`` to +Z with the latest plane at z = 0."""
        normal = np.asarray(normal_map, dtype=np.float64).reshape(3)
        nrm = float(np.linalg.norm(normal))
        return self.alignment_matrix_at(normal, normal / nrm * self.mean_floor_height())


_instance: FloorCalibrator | None = None


def get_calibrator() -> FloorCalibrator:
    global _instance
    if _instance is None:
        _instance = FloorCalibrator()
    return _instance
