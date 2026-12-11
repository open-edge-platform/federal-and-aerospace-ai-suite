# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Metric depth sampling for 2D detections."""

from __future__ import annotations

import numpy as np

from handheld.map_manager import config as map_config
from handheld.map_manager.depth_filter import preprocess_depth


def _bbox_slice(
    depth_m: np.ndarray,
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    inset_frac: float,
) -> np.ndarray | None:
    h, w = depth_m.shape
    inset_frac = float(np.clip(inset_frac, 0.0, 0.45))
    x0 = x + width * inset_frac
    y0 = y + height * inset_frac
    x1 = x + width * (1.0 - inset_frac)
    y1 = y + height * (1.0 - inset_frac)

    ix0 = int(max(0, np.floor(min(x0, x1))))
    ix1 = int(min(w, np.ceil(max(x0, x1))))
    iy0 = int(max(0, np.floor(min(y0, y1))))
    iy1 = int(min(h, np.ceil(max(y0, y1))))
    if ix1 <= ix0 or iy1 <= iy0:
        return None
    return depth_m[iy0:iy1, ix0:ix1]


def _smooth_depth_patch(patch: np.ndarray, ksize: int) -> np.ndarray:
    """!Apply a median filter over the bbox patch to suppress depth speckle."""
    ksize = int(ksize)
    if ksize <= 1:
        return patch

    try:
        import cv2
    except ImportError:
        return patch

    if ksize % 2 == 0:
        ksize += 1

    valid = patch > 0
    if np.count_nonzero(valid) < ksize * ksize:
        return patch

    filled = patch.astype(np.float32, copy=True)
    filled[~valid] = float(np.median(filled[valid]))
    smoothed = cv2.medianBlur(filled, ksize)
    smoothed[~valid] = 0.0
    return smoothed


def bbox_closest_depth_m(
    depth_m: np.ndarray,
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    inset_frac: float = 0.12,
    smooth_ksize: int = 5,
    closest_percentile: float = 10.0,
    min_valid_pixels: int = 12,
) -> float | None:
    """!Estimate closest visible depth (metres) inside a detection bbox.

    Pipeline:
      1. Global preprocess — range clamp + flying-pixel rejection.
      2. Crop the bbox (with inset) to avoid background bleed at edges.
      3. Median-filter the patch to smooth sensor noise.
      4. Take a low percentile of valid depths as a robust minimum (closest face).

    A raw minimum is sensitive to single flying pixels; the percentile keeps the
    nearest-surface intent while averaging speckle in the foreground cluster.
    """
    if depth_m is None or depth_m.ndim != 2:
        return None

    work = preprocess_depth(depth_m)
    patch = _bbox_slice(work, x, y, width, height, inset_frac=inset_frac)
    if patch is None:
        return None

    patch = _smooth_depth_patch(patch, smooth_ksize)
    valid = patch[(patch >= map_config.DEPTH_MIN_M) & (patch <= map_config.DEPTH_MAX_M)]
    if valid.size < min_valid_pixels:
        return None

    pct = float(np.clip(closest_percentile, 1.0, 50.0))
    return float(np.percentile(valid, pct))


def bbox_center_depth_m(
    depth_m: np.ndarray,
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    roi_frac: float = 0.35,
) -> float | None:
    """!Legacy centre-ROI median depth — prefer bbox_closest_depth_m()."""
    if depth_m is None or depth_m.ndim != 2:
        return None

    work = preprocess_depth(depth_m)
    h, w = work.shape
    if w <= 0 or h <= 0:
        return None

    cx = x + width * 0.5
    cy = y + height * 0.5
    half_w = max(2.0, width * roi_frac * 0.5)
    half_h = max(2.0, height * roi_frac * 0.5)

    x0 = int(max(0, np.floor(cx - half_w)))
    x1 = int(min(w, np.ceil(cx + half_w)))
    y0 = int(max(0, np.floor(cy - half_h)))
    y1 = int(min(h, np.ceil(cy + half_h)))
    if x1 <= x0 or y1 <= y0:
        return None

    patch = work[y0:y1, x0:x1]
    valid = patch[(patch >= map_config.DEPTH_MIN_M) & (patch <= map_config.DEPTH_MAX_M)]
    if valid.size == 0:
        return None

    return float(np.median(valid))
