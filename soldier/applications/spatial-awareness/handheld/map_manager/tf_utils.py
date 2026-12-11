# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!TF helpers for timestamped map→optical poses.

Lookups are always non-blocking (timeout=0).  tf2_ros.Buffer.can_transform()
sleeps 20 ms ticks for the full timeout when the exact stamp is missing —
3 optical frame names × (50 ms + 150 ms) = ~600 ms per detection publish,
which dropped live detection from ~30 fps to ~2 fps while localized.
"""

import logging

import numpy as np

from handheld.map_manager import config

log = logging.getLogger(__name__)

_pinned_optical: str | None = None


def reset_optical_frame_pin() -> None:
    """!Clear the last successful optical frame (tests / camera restart)."""
    global _pinned_optical
    _pinned_optical = None


def _optical_frame_order() -> tuple[str, ...]:
    pinned = _pinned_optical
    frames = tuple(config.OPTICAL_FRAMES)
    if pinned and pinned in frames:
        return (pinned,) + tuple(f for f in frames if f != pinned)
    return frames


def _quat_to_matrix(x: float, y: float, z: float, w: float) -> np.ndarray:
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return np.array(
        [
            [1 - 2 * (yy + zz), 2 * (xy - wz), 2 * (xz + wy)],
            [2 * (xy + wz), 1 - 2 * (xx + zz), 2 * (yz - wx)],
            [2 * (xz - wy), 2 * (yz + wx), 1 - 2 * (xx + yy)],
        ],
        dtype=np.float64,
    )


def transform_to_matrix(tr, ro) -> np.ndarray:
    m = np.eye(4, dtype=np.float64)
    m[:3, :3] = _quat_to_matrix(ro.x, ro.y, ro.z, ro.w)
    m[:3, 3] = [tr.x, tr.y, tr.z]
    return m


_ZERO_TIMEOUT = None


def _zero_timeout():
    global _ZERO_TIMEOUT
    if _ZERO_TIMEOUT is None:
        import rclpy.duration

        _ZERO_TIMEOUT = rclpy.duration.Duration(seconds=0, nanoseconds=0)
    return _ZERO_TIMEOUT


def _lookup_map_T(buffer, frame_id: str, stamp_time) -> np.ndarray | None:
    """!Non-blocking map→frame lookup.  Returns None if TF is not in the buffer."""
    try:
        tf = buffer.lookup_transform(
            "map",
            frame_id,
            stamp_time,
            timeout=_zero_timeout(),
        )
    except Exception:
        return None
    return transform_to_matrix(tf.transform.translation, tf.transform.rotation)


def lookup_map_T_frame(buffer, stamp, node, frame_id: str) -> np.ndarray | None:
    """!Return map→*frame_id* 4×4 at *stamp*, or None if TF is unavailable."""
    import rclpy.time

    if not frame_id:
        return None
    t = rclpy.time.Time(seconds=stamp.sec, nanoseconds=stamp.nanosec)
    pose = _lookup_map_T(buffer, frame_id, t)
    if pose is not None:
        return pose
    t_latest = rclpy.time.Time(seconds=0, nanoseconds=0)
    return _lookup_map_T(buffer, frame_id, t_latest)


def lookup_map_T_optical(buffer, stamp, node) -> np.ndarray | None:
    """!Return map→optical 4×4 at *stamp*, or None if TF is unavailable.

    Tries exact timestamp first (for accuracy), then the latest sample, never
    waiting for TF — the caller already has an odom-chain fallback.
    """
    import rclpy.time

    global _pinned_optical

    t = rclpy.time.Time(seconds=stamp.sec, nanoseconds=stamp.nanosec)
    t_latest = rclpy.time.Time(seconds=0, nanoseconds=0)
    frames = _optical_frame_order()

    for when in (t, t_latest):
        for optical in frames:
            pose = _lookup_map_T(buffer, optical, when)
            if pose is None:
                continue
            if _pinned_optical != optical:
                _pinned_optical = optical
                log.info("TF map→optical using frame %s", optical)
            return pose

    return None
