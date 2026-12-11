# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Lightweight preview filtering — RTAB-Map already denoises the cloud."""

import numpy as np
import open3d as o3d

from handheld.map_manager import config


def voxel_downsample(pts: np.ndarray, voxel_size: float) -> np.ndarray:
    """!Voxel-downsample a point cloud to a uniform density."""
    if len(pts) == 0:
        return pts
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(np.asarray(pts, dtype=np.float64))
    pcd = pcd.voxel_down_sample(float(voxel_size))
    return np.asarray(pcd.points, dtype=np.float32)


def fast_preview_filter(pts: np.ndarray) -> np.ndarray:
    """!Voxel downsample for display. No SOR — that blocked the ROS thread for seconds."""
    if len(pts) == 0:
        return pts
    out = voxel_downsample(pts, config.PREVIEW_VOXEL)
    cap = config.PREVIEW_MAX_POINTS
    if len(out) > cap:
        out = out[:: max(1, len(out) // cap)]
    return out
