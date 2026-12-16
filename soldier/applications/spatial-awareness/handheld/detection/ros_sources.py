# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!ROS subscriptions that feed the detection worker."""

import logging
import threading

import numpy as np

from handheld.ros.msg_data import as_numpy_uint8

log = logging.getLogger(__name__)

_active = False
_latest_bgr: np.ndarray | None = None
_latest_color_stamp = None
_latest_jpeg: bytes | None = None
_jpeg_stamp_ns: int = -1
_lock = threading.Lock()


def _stamp_to_ns(stamp) -> int:
    return int(stamp.sec) * 1_000_000_000 + int(stamp.nanosec)


def set_active(active: bool) -> None:
    """!Enable/disable colour-frame buffering for detection."""
    global _active
    with _lock:
        _active = bool(active)


def _bgr_from_msg(msg) -> np.ndarray | None:
    encoding = (msg.encoding or "").lower()
    if encoding not in ("bgr8", "rgb8", "rgba8", "bgra8"):
        log.debug("detection: unsupported colour encoding %s", msg.encoding)
        return None
    channels = 3 if encoding in ("bgr8", "rgb8") else 4
    arr = as_numpy_uint8(msg.data).reshape(msg.height, msg.width, channels)
    # Copy out of the ROS/loaned buffer before the callback returns.
    if encoding == "rgb8":
        return np.ascontiguousarray(arr[:, :, ::-1])
    if encoding == "rgba8":
        return np.ascontiguousarray(arr[:, :, [2, 1, 0]])
    if encoding == "bgra8":
        return np.ascontiguousarray(arr[:, :, :3])
    return arr.copy()


def snapshot_color(min_stamp_ns: int | None = None):
    """!Return (bgr, stamp) for the latest colour frame.

    If ``min_stamp_ns`` is provided, only returns a frame newer than that stamp.
    """
    with _lock:
        if _latest_bgr is None or _latest_color_stamp is None:
            return None, None
        stamp_ns = _stamp_to_ns(_latest_color_stamp)
        if min_stamp_ns is not None and stamp_ns <= int(min_stamp_ns):
            return None, None
        # Copy so the ROS callback can replace the cached frame while inference runs.
        bgr = _latest_bgr.copy()
        stamp = _latest_color_stamp
    return bgr, stamp


def snapshot_color_jpeg(min_stamp_ns: int | None = None):
    """!Return (jpeg, stamp) for the latest color frame, encoding on demand."""
    global _latest_jpeg, _jpeg_stamp_ns
    with _lock:
        if _latest_bgr is None or _latest_color_stamp is None:
            return None, None
        stamp = _latest_color_stamp
        stamp_ns = _stamp_to_ns(stamp)
        if min_stamp_ns is not None and stamp_ns <= int(min_stamp_ns):
            return None, None
        if _latest_jpeg is not None and _jpeg_stamp_ns == stamp_ns:
            return _latest_jpeg, stamp
        bgr = _latest_bgr.copy()

    try:
        import cv2

        ok, encoded = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 80])
        jpeg = bytes(encoded) if ok else None
    except Exception as exc:
        log.debug("detection: jpeg encode failed: %s", exc)
        return None, None

    with _lock:
        if _latest_color_stamp is not None and _stamp_to_ns(_latest_color_stamp) == stamp_ns:
            _latest_jpeg = jpeg
            _jpeg_stamp_ns = stamp_ns
    return jpeg, stamp


def start(node, color_topic: str) -> None:
    """!Subscribe to the RGB camera stream (latest frame only)."""
    global _latest_bgr, _latest_color_stamp, _latest_jpeg, _jpeg_stamp_ns

    try:
        from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
        from sensor_msgs.msg import Image
    except ImportError:
        log.warning("detection ROS deps missing — colour subscription disabled")
        return

    sensor_qos = QoSProfile(
        reliability=ReliabilityPolicy.BEST_EFFORT,
        durability=DurabilityPolicy.VOLATILE,
        history=HistoryPolicy.KEEP_LAST,
        depth=1,
    )

    def _on_color(msg: Image):
        global _latest_bgr, _latest_color_stamp, _latest_jpeg, _jpeg_stamp_ns
        try:
            bgr = _bgr_from_msg(msg)
        except Exception as exc:
            log.debug("detection: colour frame cache failed: %s", exc)
            return
        if bgr is None:
            return
        with _lock:
            _latest_bgr = bgr
            _latest_color_stamp = msg.header.stamp
            _latest_jpeg = None
            _jpeg_stamp_ns = -1

    node.create_subscription(Image, color_topic, _on_color, sensor_qos)
    log.info("detection: subscribed to %s", color_topic)
