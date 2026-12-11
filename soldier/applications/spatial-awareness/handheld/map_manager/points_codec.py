# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Encode map-frame XYZ points for the Three.js viewer."""

import numpy as np


def points_to_viewer_bin(pts: np.ndarray, max_points: int = 500_000) -> bytes:
    """!Convert (N,3) map-frame points to little-endian Float32 viewer bytes.

    Points are emitted natively in Scenescape's z-up right-handed frame (the same
    REP-103 map frame RTAB-Map uses) — the viewer renders this frame directly, so
    no axis swap happens here or anywhere else in the pipeline."""
    if pts is None or len(pts) == 0:
        return b""
    pts = np.asarray(pts, dtype=np.float32)
    if len(pts) > max_points:
        stride = max(1, len(pts) // max_points)
        pts = pts[::stride]
    return np.ascontiguousarray(pts).tobytes()


def load_points_bin(path: str) -> np.ndarray:
    if not path or not __import__("os").path.isfile(path):
        return np.zeros((0, 3), dtype=np.float32)
    raw = np.fromfile(path, dtype=np.float32)
    if raw.size < 3:
        return np.zeros((0, 3), dtype=np.float32)
    return raw.reshape(-1, 3)


def save_points_bin(path: str, pts: np.ndarray) -> None:
    pts = np.asarray(pts, dtype=np.float32)
    if len(pts) == 0:
        open(path, "wb").close()
        return
    pts.tofile(path)


def load_colors_bin(path: str, n_points: int) -> np.ndarray | None:
    """!Load Nx3 float RGB in [0, 1], or None if missing/mismatched."""
    import os

    if not path or not os.path.isfile(path) or n_points <= 0:
        return None
    raw = np.fromfile(path, dtype=np.uint8)
    if raw.size != n_points * 3:
        return None
    return raw.reshape(n_points, 3).astype(np.float32) / 255.0


def save_colors_bin(path: str, cols: np.ndarray) -> None:
    cols = np.asarray(cols, dtype=np.float64)
    if len(cols) == 0:
        open(path, "wb").close()
        return
    rgb = np.clip(np.rint(cols[:, :3] * 255.0), 0, 255).astype(np.uint8)
    rgb.tofile(path)
