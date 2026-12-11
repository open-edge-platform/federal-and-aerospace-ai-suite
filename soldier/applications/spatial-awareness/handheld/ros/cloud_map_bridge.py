# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!ROS 2 subscriber that caches the latest /rtabmap/cloud_map PointCloud2
and serves it to the file server via a shared bytearray.

Uses BEST_EFFORT/VOLATILE QoS to match rtabmap's publisher (qos=1 in the
rtabmap_ros launch, which maps to rclcpp::SensorDataQoS — BEST_EFFORT/VOLATILE).
A TRANSIENT_LOCAL subscriber would never connect to a VOLATILE publisher.
"""

import logging
import threading

from handheld.ros.msg_data import as_numpy_uint8

log = logging.getLogger(__name__)

# Shared state — written by the ROS callback, read by the HTTP handler.
_lock = threading.Lock()
_cloud_bin: bytes = b""  # raw little-endian Float32 array (x,y,z triples)
_cloud_json: bytes = b"null"  # legacy JSON, kept for compat
_last_count: int = 0
_node_ref = None
_expect_cloud = False


def set_expect_cloud(expect: bool) -> None:
    """!When True, the 30 s silence warning only fires if SLAM is supposed to be running."""
    global _expect_cloud
    _expect_cloud = expect


def get_cloud_bin() -> bytes:
    """!Return the latest cloud as raw little-endian Float32 bytes (or b'')."""
    with _lock:
        return _cloud_bin


def has_cloud() -> bool:
    """!True when at least one point triple is cached."""
    with _lock:
        return len(_cloud_bin) >= 12


def clear_cloud() -> None:
    """!Drop cached cloud_map so the viewer cannot recall a cleared map."""
    global _cloud_bin, _cloud_json, _last_count
    with _lock:
        _cloud_bin = b""
        _cloud_json = b"null"
        _last_count = 0


def get_cloud_json() -> bytes:
    """!Return the latest cloud as JSON (legacy; use get_cloud_bin() instead)."""
    with _lock:
        return _cloud_json


def get_topic_list() -> list[str]:
    """!Return a list of currently advertised topic names (for diagnostics)."""
    if _node_ref is None:
        return []
    try:
        return [name for name, _ in _node_ref.get_topic_names_and_types()]
    except Exception:
        return []


def start(node):
    """!Attach a /rtabmap/cloud_map subscription to an existing rclpy Node."""
    try:
        from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
        from sensor_msgs.msg import PointCloud2
    except ImportError:
        log.warning("rclpy/sensor_msgs not available — cloud_map bridge disabled")
        return

    global _node_ref
    _node_ref = node

    qos = QoSProfile(
        reliability=ReliabilityPolicy.BEST_EFFORT,
        durability=DurabilityPolicy.VOLATILE,
        history=HistoryPolicy.KEEP_LAST,
        depth=1,
    )
    # rtabmap is launched without a ROS namespace so it publishes to /cloud_map
    # (not /rtabmap/cloud_map which would require namespace='rtabmap' in the Node).
    node.create_subscription(PointCloud2, "/cloud_map", _on_cloud, qos)
    log.info("cloud_map_bridge: subscribed to /cloud_map (BEST_EFFORT/VOLATILE)")

    # Warn if no message received after 30 s while SLAM should be publishing.
    def _warn_if_silent():
        import time

        time.sleep(30)
        with _lock:
            silent = _last_count == 0
        if silent and _expect_cloud:
            topics = get_topic_list()
            cloud_topics = [t for t in topics if "cloud" in t or "map" in t]
            log.warning(
                "cloud_map: no message in 30 s while SLAM running. cloud/map topics: %s",
                cloud_topics,
            )

    threading.Thread(target=_warn_if_silent, daemon=True).start()


def _on_cloud(msg):
    """!Convert PointCloud2 → raw Float32 binary (x,y,z triples) and cache it.

    Uses numpy for vectorised field extraction and coordinate transform.
    ~100× faster than the previous Python loop for large clouds (360k pts).
    """

    import numpy as np

    n = msg.width * msg.height
    step = msg.point_step
    if n == 0 or step < 12:
        return

    x_off, y_off, z_off = 0, 4, 8
    for f in msg.fields:
        if f.name == "x":
            x_off = f.offset
        elif f.name == "y":
            y_off = f.offset
        elif f.name == "z":
            z_off = f.offset

    endian = "<" if not msg.is_bigendian else ">"

    # View raw bytes as (n, step) uint8 matrix — zero-copy on the underlying buffer
    raw = as_numpy_uint8(msg.data)
    if raw.size < n * step:
        return
    rows = raw[: n * step].reshape(n, step)

    # Downsample to ≤500 k points before extracting fields
    MAX = 500_000
    stride = max(1, n // MAX)
    rows = rows[::stride]

    def _f32(col_off: int) -> np.ndarray:
        """Extract a float32 field at byte offset col_off from each row."""
        return np.frombuffer(
            np.ascontiguousarray(rows[:, col_off : col_off + 4]).tobytes(),
            dtype=f"{endian}f4",
        )

    ox = _f32(x_off)
    oy = _f32(y_off)
    oz = _f32(z_off)

    # Drop NaN/Inf points (structured holes in organised clouds)
    valid = np.isfinite(ox) & np.isfinite(oy) & np.isfinite(oz)
    ox, oy, oz = ox[valid], oy[valid], oz[valid]

    # Emit natively in the map frame (REP-103 / Scenescape z-up right-handed).
    # The viewer renders this frame directly — no axis swap.
    out = np.empty((len(ox), 3), dtype=np.float32)
    out[:, 0] = ox
    out[:, 1] = oy
    out[:, 2] = oz

    bin_data = out.tobytes()  # already float32 LE on x86
    pt_count = len(ox)
    from handheld.map_manager.config import is_transient_cloud_collapse

    with _lock:
        global _cloud_bin, _cloud_json, _last_count
        if is_transient_cloud_collapse(pt_count, _last_count):
            log.warning(
                "Ignoring collapsed /cloud_map (%d pts) — keeping session cloud (%d pts)",
                pt_count,
                _last_count,
            )
            return
        _cloud_bin = bin_data
        _cloud_json = b"null"  # legacy endpoint no longer populated (saves memory)
        first = _last_count == 0 and pt_count > 0
        changed = first or abs(pt_count - _last_count) > max(100, _last_count * 0.05)
        if changed:
            log.info("cloud_map: %d points (%d KB)", pt_count, len(bin_data) // 1024)
            _last_count = pt_count
