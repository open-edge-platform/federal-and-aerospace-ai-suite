# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Thread-safe cache of the latest detection results for UI overlay."""

from __future__ import annotations

import threading
import time
from typing import Any

_lock = threading.Lock()
_state: dict[str, Any] = {
    "enabled": False,
    "running": False,
    "model_ready": False,
    "error": None,
    "fps": 0.0,
    "wait_ms": 0.0,
    "infer_ms": 0.0,
    "publish_ms": 0.0,
    "image_width": 0,
    "image_height": 0,
    "detections": [],
    "updated_ms": 0,
}
_last_inference_mono: float | None = None
_fps_ema: float = 0.0


def _record_inference_fps() -> float:
    global _last_inference_mono, _fps_ema
    now = time.monotonic()
    if _last_inference_mono is not None:
        dt = now - _last_inference_mono
        if dt > 1e-6:
            instant = 1.0 / dt
            _fps_ema = instant if _fps_ema <= 0.0 else (0.85 * _fps_ema + 0.15 * instant)
    _last_inference_mono = now
    return _fps_ema


def update(
    *,
    enabled: bool,
    running: bool,
    model_ready: bool,
    error: str | None,
    image_width: int,
    image_height: int,
    detections: list[dict],
    record_fps: bool = False,
    wait_ms: float | None = None,
    infer_ms: float | None = None,
    publish_ms: float | None = None,
) -> None:
    with _lock:
        _state["enabled"] = enabled
        _state["running"] = running
        _state["model_ready"] = model_ready
        _state["error"] = error
        _state["image_width"] = int(image_width)
        _state["image_height"] = int(image_height)
        _state["detections"] = list(detections)
        _state["updated_ms"] = int(time.time() * 1000)
        if wait_ms is not None:
            _state["wait_ms"] = round(float(wait_ms), 1)
        if infer_ms is not None:
            _state["infer_ms"] = round(float(infer_ms), 1)
        if publish_ms is not None:
            _state["publish_ms"] = round(float(publish_ms), 1)
        if record_fps:
            _state["fps"] = round(_record_inference_fps(), 1)


def set_timing(
    *,
    wait_ms: float | None = None,
    infer_ms: float | None = None,
    publish_ms: float | None = None,
) -> None:
    with _lock:
        if wait_ms is not None:
            _state["wait_ms"] = round(float(wait_ms), 1)
        if infer_ms is not None:
            _state["infer_ms"] = round(float(infer_ms), 1)
        if publish_ms is not None:
            _state["publish_ms"] = round(float(publish_ms), 1)


def snapshot() -> dict:
    with _lock:
        return {
            "enabled": _state["enabled"],
            "running": _state["running"],
            "model_ready": _state["model_ready"],
            "error": _state["error"],
            "fps": _state["fps"],
            "wait_ms": _state["wait_ms"],
            "infer_ms": _state["infer_ms"],
            "publish_ms": _state["publish_ms"],
            "image_width": _state["image_width"],
            "image_height": _state["image_height"],
            "detections": list(_state["detections"]),
            "updated_ms": _state["updated_ms"],
        }


def set_enabled_flag(enabled: bool) -> None:
    global _last_inference_mono, _fps_ema
    with _lock:
        _state["enabled"] = enabled
        if not enabled:
            _state["detections"] = []
            _state["error"] = None
            _state["fps"] = 0.0
            _state["wait_ms"] = 0.0
            _state["infer_ms"] = 0.0
            _state["publish_ms"] = 0.0
            _last_inference_mono = None
            _fps_ema = 0.0
