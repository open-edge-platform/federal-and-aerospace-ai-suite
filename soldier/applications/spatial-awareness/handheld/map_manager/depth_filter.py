# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Depth-image preprocessing before SLAM / cloud ingest."""

import numpy as np

from handheld.map_manager import config


def reject_flying_pixels(depth_m: np.ndarray) -> np.ndarray:
    """!Drop depth pixels that disagree sharply with their neighbours."""
    if config.FLYING_MAX_DELTA_M <= 0:
        return depth_m
    out = depth_m.copy()
    h, w = out.shape
    if h < 3 or w < 3:
        return out

    # Compare each pixel to the median of its 3×3 neighbourhood.
    try:
        import cv2

        valid = out > 0
        if np.count_nonzero(valid) < 9:
            return out
        med = cv2.medianBlur(np.where(valid, out, 0).astype(np.float32), 3)
        bad = valid & (np.abs(out - med) > config.FLYING_MAX_DELTA_M)
        out[bad] = 0.0
    except Exception:
        pass
    return out


def preprocess_depth(depth_m: np.ndarray) -> np.ndarray:
    """!Clamp range and reject flying pixels (no median blur — that rounds edges)."""
    out = depth_m.astype(np.float32, copy=True)
    out[out < config.DEPTH_MIN_M] = 0.0
    out[out > config.DEPTH_MAX_M] = 0.0
    out = reject_flying_pixels(out)
    return out
