# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Live RGB AprilTag detection (tag36h11) → centers in the map frame.

Prefers the official AprilTag detector (``pupil-apriltags``), the same family
iOS uses. OpenCV ArUco is the fallback and misses sparse codes such as tag 1.
Detection runs only while mapping; callers must gate on ``mapping_enabled``.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import numpy as np

from handheld.map_manager.apriltag_align import apparent_tag_size_ok

log = logging.getLogger(__name__)

DEFAULT_FAMILY = "tag36h11"
DEFAULT_TAG_SIZE_M = 0.162


@dataclass(frozen=True)
class TagDetection:
    """!One tag observation; ``localized`` means a 3D pose was solved."""

    tag_id: str
    corners: tuple  # 4×(x,y) image pixels
    localized: bool
    center_optical: np.ndarray = field(default_factory=lambda: np.zeros(3))
    center_map: np.ndarray = field(default_factory=lambda: np.zeros(3))
    apparent_size_m: float = 0.0
    reprojection_error: float = 0.0


_pupil_detector = None
_pupil_unavailable = False
_fallback_empty_log = 0.0


def _aruco_dictionary():
    import cv2

    return cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)


def _official_detector():
    """!Cached pupil-apriltags detector, or None when the package is missing."""
    global _pupil_detector, _pupil_unavailable
    if _pupil_unavailable:
        return None
    if _pupil_detector is not None:
        return _pupil_detector
    try:
        from pupil_apriltags import Detector
    except ImportError:
        _pupil_unavailable = True
        log.info("pupil-apriltags unavailable — AprilTag detection uses OpenCV ArUco")
        return None
    _pupil_detector = Detector(
        families="tag36h11",
        nthreads=2,
        quad_decimate=1.0,
        quad_sigma=0.0,
        refine_edges=True,
        decode_sharpening=0.25,
    )
    return _pupil_detector


def _detect_official(
    gray: np.ndarray, fx: float, fy: float, cx: float, cy: float, tag_size_m: float
):
    """!Official tag36h11 detections, or None when the library is not installed."""
    detector = _official_detector()
    if detector is None:
        return None
    return detector.detect(
        gray,
        estimate_tag_pose=True,
        camera_params=(float(fx), float(fy), float(cx), float(cy)),
        tag_size=float(tag_size_m),
    )


def _detect_corners_opencv(gray: np.ndarray):
    import cv2

    dictionary = _aruco_dictionary()
    params = cv2.aruco.DetectorParameters()
    if hasattr(cv2.aruco, "CORNER_REFINE_APRILTAG"):
        params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_APRILTAG
    # Default 0.03 rejects a large, close tag whose border fills the frame.
    params.minMarkerPerimeterRate = 0.01
    if hasattr(cv2.aruco, "ArucoDetector"):
        detector = cv2.aruco.ArucoDetector(dictionary, params)
        corners, ids, _ = detector.detectMarkers(gray)
    else:
        corners, ids, _ = cv2.aruco.detectMarkers(gray, dictionary, parameters=params)
    if ids is None or len(ids) == 0:
        return [], []
    return corners, [int(i) for i in ids.flatten()]


def _note_fallback_miss() -> None:
    global _fallback_empty_log
    now = time.monotonic()
    if now - _fallback_empty_log < 1.0:
        return
    _fallback_empty_log = now
    log.info("AprilTag OpenCV fallback found no tags")


def _object_points(tag_size_m: float) -> np.ndarray:
    half = tag_size_m / 2.0
    # OpenCV ArUco corner order: TL, TR, BR, BL in the tag plane (z=0).
    return np.array(
        [
            [-half, half, 0.0],
            [half, half, 0.0],
            [half, -half, 0.0],
            [-half, -half, 0.0],
        ],
        dtype=np.float64,
    )


def _corners_tuple(img_pts: np.ndarray) -> tuple:
    pts = np.asarray(img_pts, dtype=np.float64).reshape(-1, 2)
    return tuple((float(p[0]), float(p[1])) for p in pts[:4])


def detect_tags_bgr(
    bgr: np.ndarray,
    *,
    map_T_optical: np.ndarray,
    fx: float,
    fy: float,
    cx: float,
    cy: float,
    tag_size_m: float = DEFAULT_TAG_SIZE_M,
    size_tol_frac: float = 0.35,
) -> list[TagDetection]:
    """!Detect tag36h11 markers; include unlocalized (red) and localized (green).

    @param bgr             BGR uint8 image.
    @param map_T_optical   4×4 map ← optical (camera) pose for this frame.
    @param fx,fy,cx,cy     Color-camera intrinsics in pixels.
    @param tag_size_m      Physical black-square edge length (device setting, default 0.162 m).
    """
    try:
        import cv2
    except ImportError:
        log.warning("OpenCV unavailable — AprilTag detection disabled")
        return []

    if bgr is None or bgr.size == 0:
        return []
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr
    T_mo = np.asarray(map_T_optical, dtype=np.float64).reshape(4, 4)
    official = None
    try:
        official = _detect_official(gray, fx, fy, cx, cy, tag_size_m)
    except Exception:
        log.exception("AprilTag official detector failed; using OpenCV")
    if official is not None:
        return [
            _tag_from_pose(
                tag_id=int(det.tag_id),
                img_pts=np.asarray(det.corners, dtype=np.float64).reshape(-1, 2),
                tvec=None
                if det.pose_t is None
                else np.asarray(det.pose_t, dtype=np.float64).reshape(3),
                T_mo=T_mo,
                fx=fx,
                fy=fy,
                tag_size_m=tag_size_m,
                size_tol_frac=size_tol_frac,
                reprojection_error=float(getattr(det, "pose_err", 0.0) or 0.0),
            )
            for det in official
        ]

    corners, ids = _detect_corners_opencv(gray)
    if not ids:
        _note_fallback_miss()
        return []

    K = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], dtype=np.float64)
    dist = np.zeros(5, dtype=np.float64)
    obj = _object_points(tag_size_m)
    out: list[TagDetection] = []
    for corner, tag_id in zip(corners, ids):
        img_pts = np.asarray(corner, dtype=np.float64).reshape(-1, 2)
        ok, _rvec, tvec = cv2.solvePnP(obj, img_pts, K, dist, flags=cv2.SOLVEPNP_IPPE_SQUARE)
        if not ok:
            ok, _rvec, tvec = cv2.solvePnP(obj, img_pts, K, dist)
        solved = np.asarray(tvec, dtype=np.float64).reshape(3) if ok else None
        out.append(
            _tag_from_pose(
                tag_id=tag_id,
                img_pts=img_pts,
                tvec=solved,
                T_mo=T_mo,
                fx=fx,
                fy=fy,
                tag_size_m=tag_size_m,
                size_tol_frac=size_tol_frac,
            )
        )
    return out


def _tag_from_pose(
    *,
    tag_id: int,
    img_pts: np.ndarray,
    tvec: np.ndarray | None,
    T_mo: np.ndarray,
    fx: float,
    fy: float,
    tag_size_m: float,
    size_tol_frac: float,
    reprojection_error: float = 0.0,
) -> TagDetection:
    corner_t = _corners_tuple(img_pts)
    if tvec is None:
        return TagDetection(tag_id=str(tag_id), corners=corner_t, localized=False)
    diag_px = float(np.linalg.norm(img_pts[0] - img_pts[2]))
    f_mean = 0.5 * (fx + fy)
    z = max(float(tvec[2]), 1e-3)
    apparent = (diag_px / f_mean) * z / np.sqrt(2.0)
    if not apparent_tag_size_ok(apparent, tag_size_m, tol_frac=size_tol_frac):
        log.debug(
            "tag %s rejected: apparent size %.3f m vs expected %.3f m",
            tag_id,
            apparent,
            tag_size_m,
        )
        return TagDetection(tag_id=str(tag_id), corners=corner_t, localized=False)
    center_h = np.array([tvec[0], tvec[1], tvec[2], 1.0], dtype=np.float64)
    center_map = (T_mo @ center_h)[:3]
    return TagDetection(
        tag_id=str(tag_id),
        corners=corner_t,
        localized=True,
        center_optical=tvec.copy(),
        center_map=center_map.copy(),
        apparent_size_m=float(apparent),
        reprojection_error=reprojection_error,
    )
