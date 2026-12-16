# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Parse sensor_msgs/PointCloud2 into map-frame XYZ arrays."""

import numpy as np

from handheld.map_manager import config
from handheld.ros.msg_data import as_numpy_uint8


def pointcloud2_to_map_xyz(msg, max_points: int | None = None) -> np.ndarray:
    """!Extract (N,3) float32 map-frame points from a PointCloud2 message."""
    max_points = max_points or config.MAX_EXTRACT_POINTS
    n = msg.width * msg.height
    step = msg.point_step
    if n == 0 or step < 12:
        return np.zeros((0, 3), dtype=np.float32)

    x_off, y_off, z_off = 0, 4, 8
    for f in msg.fields:
        if f.name == "x":
            x_off = f.offset
        elif f.name == "y":
            y_off = f.offset
        elif f.name == "z":
            z_off = f.offset

    endian = "<" if not msg.is_bigendian else ">"
    raw = as_numpy_uint8(msg.data)
    if raw.size < n * step:
        return np.zeros((0, 3), dtype=np.float32)
    rows = raw[: n * step].reshape(n, step)

    stride = max(1, n // max_points)
    rows = rows[::stride]

    def _f32(col_off: int) -> np.ndarray:
        return np.frombuffer(
            np.ascontiguousarray(rows[:, col_off : col_off + 4]).tobytes(),
            dtype=f"{endian}f4",
        )

    x, y, z = _f32(x_off), _f32(y_off), _f32(z_off)
    valid = np.isfinite(x) & np.isfinite(y) & np.isfinite(z)
    pts = np.stack((x[valid], y[valid], z[valid]), axis=1).astype(np.float32)
    return pts


def pointcloud2_to_map_xyz_rgb(
    msg,
    max_points: int | None = None,
) -> tuple[np.ndarray, np.ndarray | None]:
    """!Extract (N,3) map-frame points and (N,3) float RGB [0,1] from a PointCloud2.

    Colours are the true observed colour of each point (PCL-packed rgb field,
    little-endian 0x00RRGGBB).  Returns (pts, None) when the cloud has no rgb
    field.  Used to bake real colour into the saved baseline mesh — never used for
    the geometric diff."""
    max_points = max_points or config.MAX_EXTRACT_POINTS
    n = msg.width * msg.height
    step = msg.point_step
    if n == 0 or step < 12:
        return np.zeros((0, 3), dtype=np.float32), None

    x_off, y_off, z_off = 0, 4, 8
    rgb_off = None
    for f in msg.fields:
        if f.name == "x":
            x_off = f.offset
        elif f.name == "y":
            y_off = f.offset
        elif f.name == "z":
            z_off = f.offset
        elif f.name in ("rgb", "rgba"):
            rgb_off = f.offset

    endian = "<" if not msg.is_bigendian else ">"
    raw = as_numpy_uint8(msg.data)
    if raw.size < n * step:
        return np.zeros((0, 3), dtype=np.float32), None
    rows = raw[: n * step].reshape(n, step)
    stride = max(1, n // max_points)
    rows = rows[::stride]

    def _f32(col_off: int) -> np.ndarray:
        return np.frombuffer(
            np.ascontiguousarray(rows[:, col_off : col_off + 4]).tobytes(),
            dtype=f"{endian}f4",
        )

    x, y, z = _f32(x_off), _f32(y_off), _f32(z_off)
    valid = np.isfinite(x) & np.isfinite(y) & np.isfinite(z)
    pts = np.stack((x[valid], y[valid], z[valid]), axis=1).astype(np.float32)

    cols = None
    if rgb_off is not None:
        # PCL packs rgb as little-endian 0x00RRGGBB → bytes [B, G, R, A].
        b = rows[:, rgb_off + 0].astype(np.float32)
        g = rows[:, rgb_off + 1].astype(np.float32)
        r = rows[:, rgb_off + 2].astype(np.float32)
        cols = np.stack((r[valid], g[valid], b[valid]), axis=1) / 255.0
    return pts, cols
