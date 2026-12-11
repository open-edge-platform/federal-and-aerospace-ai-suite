# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Build Scenescape detector MQTT payloads."""

from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np

from handheld.detection.pose import matrix_to_extrinsics
from handheld.detection.ranging import bbox_closest_depth_m


@dataclass(frozen=True)
class Detection:
    category: str
    confidence: float
    x: float
    y: float
    width: float
    height: float
    distance: float | None = None


def stamp_to_iso8601(stamp) -> str:
    """!Convert an rclpy Time stamp to UTC ISO-8601."""
    sec = float(stamp.sec) + float(stamp.nanosec) * 1e-9
    dt = datetime.fromtimestamp(sec, tz=UTC)
    text = dt.isoformat(timespec="milliseconds")
    return text.replace("+00:00", "Z")


def utc_now_stamp():
    """!Synthetic ROS-like stamp for detector messages with no live camera frame."""
    now = datetime.now(UTC).timestamp()
    sec = int(now)
    return SimpleNamespace(sec=sec, nanosec=int((now - sec) * 1e9))


def build_clear_objects_payload(
    *, camera_id: str, scene_T_optical: np.ndarray | None = None
) -> dict:
    """!Detector message with no objects so Scenescape can expire lingering tracks.

    The controller treats an empty ``objects`` map as “clear every tracked class”.
    """
    return build_detector_payload(
        camera_id=camera_id,
        stamp=utc_now_stamp(),
        detections=[],
        scene_T_optical=scene_T_optical,
        tracked_classes=None,
    )


def enrich_detections_with_depth(
    detections: list[Detection],
    depth_m: np.ndarray | None,
    *,
    ranging: dict | None = None,
) -> list[Detection]:
    """!Attach metric distance from aligned depth when available."""
    if depth_m is None:
        return detections

    ranging = ranging or {}
    kwargs = {
        "inset_frac": float(ranging.get("inset_frac", 0.12)),
        "smooth_ksize": int(ranging.get("smooth_ksize", 5)),
        "closest_percentile": float(ranging.get("closest_percentile", 10.0)),
        "min_valid_pixels": int(ranging.get("min_valid_pixels", 12)),
    }

    out: list[Detection] = []
    for det in detections:
        distance = bbox_closest_depth_m(
            depth_m,
            det.x,
            det.y,
            det.width,
            det.height,
            **kwargs,
        )
        out.append(
            Detection(
                category=det.category,
                confidence=det.confidence,
                x=det.x,
                y=det.y,
                width=det.width,
                height=det.height,
                distance=distance,
            )
        )
    return out


def build_detector_payload(
    *,
    camera_id: str,
    stamp,
    detections: list[Detection],
    scene_T_optical: np.ndarray | None,
    tracked_classes: list[str] | None = None,
    ttl_s: float | None = None,
    intrinsics: dict | None = None,
    resolution: dict | list | tuple | None = None,
) -> dict:
    """!Return a detector message dict for scenescape/data/camera/{camera_id}.

    *scene_T_optical* is the optical-camera pose in shared scene coordinates
    (``T_scene_map @ T_map_optical``), matching GLB upload and the viewer grid.

    When *tracked_classes* is set, every class is included in ``objects`` even
    when the frame has no detections for that category (empty list).  The
    controller uses those empty arrays to advance track retirement / coasting.

    When *ttl_s* is set, the controller coasts missed detections for that duration
    instead of the default ``MAX_UNRELIABLE_TIME`` (~0.33 s).

    Optional *intrinsics* / *resolution* are ephemeral MQTT optics for unlocked
    cameras. Resolution alone does not change projection — send intrinsics when
    updating optics. Neither is written to Manager.
    """
    grouped: dict[str, list[dict]] = {}
    next_id = 1
    for det in detections:
        obj = {
            "id": next_id,
            "category": det.category,
            "confidence": round(float(det.confidence), 4),
            "bounding_box_px": {
                "x": round(float(det.x), 2),
                "y": round(float(det.y), 2),
                "width": round(float(det.width), 2),
                "height": round(float(det.height), 2),
            },
        }
        if det.distance is not None and det.distance > 0:
            obj["distance"] = round(float(det.distance), 3)
        grouped.setdefault(det.category, []).append(obj)
        next_id += 1

    if tracked_classes:
        for category in tracked_classes:
            grouped.setdefault(category, [])

    payload = {
        "id": camera_id,
        "timestamp": stamp_to_iso8601(stamp),
        "objects": grouped,
    }
    if ttl_s is not None and ttl_s > 0:
        payload["ttl_s"] = float(ttl_s)
    if scene_T_optical is not None:
        payload["extrinsics"] = matrix_to_extrinsics(scene_T_optical)
    optics = _mqtt_intrinsics(intrinsics)
    if optics is not None:
        payload["intrinsics"] = optics
    res = _mqtt_resolution(resolution, intrinsics)
    if res is not None:
        payload["resolution"] = res
    return payload


def _mqtt_intrinsics(intrinsics: dict | None) -> dict | None:
    if not isinstance(intrinsics, dict):
        return None
    try:
        return {
            "fx": float(intrinsics["fx"]),
            "fy": float(intrinsics["fy"]),
            "cx": float(intrinsics["cx"]),
            "cy": float(intrinsics["cy"]),
        }
    except (KeyError, TypeError, ValueError):
        return None


def _mqtt_resolution(
    resolution: dict | list | tuple | None,
    intrinsics: dict | None,
) -> list[int] | None:
    raw = resolution
    if raw is None and isinstance(intrinsics, dict):
        if intrinsics.get("width") is None or intrinsics.get("height") is None:
            return None
        raw = {"width": intrinsics["width"], "height": intrinsics["height"]}
    if raw is None:
        return None
    try:
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            width, height = raw
        elif isinstance(raw, dict):
            width, height = raw.get("width"), raw.get("height")
        else:
            return None
        width_i, height_i = int(width), int(height)
    except (TypeError, ValueError):
        return None
    if width_i <= 0 or height_i <= 0:
        return None
    return [width_i, height_i]
