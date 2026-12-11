# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Scene-frame level: decide what "up" is from the floor plane and gravity.

Two measurements of the vertical exist: the one-shot tapped floor plane and
IMU gravity (gravity_estimator.py). They agree on a level floor and differ by
the slope on terrain.

* ``assume_level_floor`` (default): scene +Z is the floor normal. Gravity is
  only reported. Right for indoor spaces and independent of IMU calibration.
* otherwise: scene +Z is gravity. If the floor is within ``snap_deg`` of
  level the discrepancy is treated as sensor error and the floor is snapped
  to z = 0 (scene +Z := floor normal, which carries the larger baseline).
  Beyond the snap angle the slope is real: the floor is a tilted plane
  through the origin, published as ``floor_plane_scene`` for consumers that
  must not assume z = 0.

The tapped origin is placed at (0, 0, 0) in the scene frame.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from handheld.glb_export.coordinate_frames import rotation_align_normal_to_z


@dataclass
class LevelResult:
    T_scene_map: np.ndarray
    tilt_deg: float | None  # floor normal vs gravity; None without gravity
    level: bool  # floor is z = 0 in the scene frame
    mode: str  # "assume_level" | "snapped" | "sloped" | "no_gravity"
    floor_normal_scene: np.ndarray  # unit; (0,0,1) when level
    meta: dict = field(default_factory=dict)


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64).reshape(3)
    return v / max(float(np.linalg.norm(v)), 1e-9)


def angle_deg(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.degrees(np.arccos(np.clip(float(np.dot(_unit(a), _unit(b))), -1.0, 1.0))))


def level_scene_frame(
    floor_normal: np.ndarray,
    origin: np.ndarray,
    gravity_up: np.ndarray | None,
    *,
    assume_level: bool,
    snap_deg: float,
) -> LevelResult:
    """!Build ``T_scene_map`` from the floor plane (map frame) and gravity (map frame)."""
    n = _unit(floor_normal)
    o = np.asarray(origin, dtype=np.float64).reshape(3)
    g = None
    if gravity_up is not None:
        g = _unit(gravity_up)
        if float(np.dot(g, n)) < 0.0:
            g = -g
    tilt = angle_deg(n, g) if g is not None else None

    if assume_level:
        up, mode, level = n, "assume_level", True
    elif g is None:
        up, mode, level = n, "no_gravity", True
    elif tilt <= float(snap_deg):
        up, mode, level = n, "snapped", True
    else:
        up, mode, level = g, "sloped", False

    R = rotation_align_normal_to_z(up)
    T = np.eye(4, dtype=np.float64)
    T[:3, :3] = R
    T[:3, 3] = -(R @ o)
    floor_scene = np.array([0.0, 0.0, 1.0]) if level else _unit(R @ n)
    meta = {
        "floor_level": level,
        "floor_level_mode": mode,
        "floor_tilt_deg": None if tilt is None else round(tilt, 2),
        "floor_plane_scene": {"normal": [float(x) for x in floor_scene], "d": 0.0},
    }
    return LevelResult(
        T_scene_map=T,
        tilt_deg=tilt,
        level=level,
        mode=mode,
        floor_normal_scene=floor_scene,
        meta=meta,
    )
