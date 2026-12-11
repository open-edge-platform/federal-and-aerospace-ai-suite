# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Unified app settings store for the handheld client."""

import json
import logging
import os
import shutil
import threading

DATA_ROOT = os.path.expanduser("~/.local/share/scenescape-handheld")
APP_SETTINGS_PATH = os.path.join(DATA_ROOT, "app_settings.json")

DEFAULT_APP_SETTINGS = {
    "url": "",
    "username": "",
    "password": "",
    "skip_tls": True,
    "scene_uid": "",
    "scene_name": "handheld-01",
    "camera_id": "handheld-01",
    "rosbridge_port": 9090,
    # Pose backend.
    "slam_backend": "rtabmap",
    # Depth beyond this is dropped before it reaches SLAM or the cloud.
    # D455 noise grows with z²; 3 m keeps it near the 2 cm voxel budget.
    "max_depth_m": 3.0,
    # Scene +Z from the tapped floor plane (True) or from IMU gravity with the
    # floor snapped to level when within floor_snap_deg (False, terrain sites).
    "assume_level_floor": True,
    "floor_snap_deg": 2.0,
    # Outer edge of the black AprilTag square, meters. Device-local; a linked
    # scene's apriltag_size does not replace this.
    "apriltag_size_m": 0.162,
    "ip_cameras": [],
    "detection": {
        "enabled": False,
        "camera_id": "handheld-01",
        "confidence": 0.25,
        "prompt": "person, chair",
    },
}

_REMOVED_KEYS = {"mapping_url", "publish_camera_pose_hz", "max_fps"}


def _sanitize_cfg(cfg: dict) -> dict:
    if not isinstance(cfg, dict):
        return {}
    clean = dict(cfg)
    for key in _REMOVED_KEYS:
        clean.pop(key, None)
    detection = clean.get("detection")
    if isinstance(detection, dict):
        clean["detection"] = {k: v for k, v in detection.items() if k not in _REMOVED_KEYS}
    return clean


def _load_json(path: str) -> dict:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        # Fall back to the last good copy rather than silently returning defaults,
        # which a later save would persist (dropping URL, credentials, scene).
        bak = path + ".bak"
        if os.path.isfile(bak):
            try:
                with open(bak, encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    logging.getLogger(__name__).warning(
                        "%s unreadable (%s); using backup", path, exc
                    )
                    return data
            except Exception:
                pass
        logging.getLogger(__name__).warning("%s unreadable (%s); using defaults", path, exc)
        return {}


SLAM_BACKENDS = ("rtabmap",)


def slam_backend(cfg: dict | None = None) -> str:
    """!Return the configured device SLAM backend."""
    data = cfg if cfg is not None else load_app_settings()
    name = str(data.get("slam_backend") or "rtabmap").strip().lower()
    if name not in SLAM_BACKENDS:
        raise ValueError(f"Unsupported SLAM backend: {name}")
    return name


MAX_DEPTH_MIN_M = 0.5
MAX_DEPTH_MAX_M = 10.0
DEFAULT_MAX_DEPTH_M = DEFAULT_APP_SETTINGS["max_depth_m"]


def max_depth_m(cfg: dict | None = None) -> float:
    """!Depth cutoff in meters, clamped to the sensor's useful range."""
    data = cfg if cfg is not None else load_app_settings()
    try:
        value = float(data.get("max_depth_m", DEFAULT_MAX_DEPTH_M))
    except (TypeError, ValueError):
        return DEFAULT_MAX_DEPTH_M
    if value != value or value <= 0:
        return DEFAULT_MAX_DEPTH_M
    return min(MAX_DEPTH_MAX_M, max(MAX_DEPTH_MIN_M, value))


def tag_size_m(cfg: dict | None = None) -> float:
    """!Black-square edge length in meters. Non-positive values fall back to 0.162."""
    data = cfg if cfg is not None else load_app_settings()
    try:
        size = float(data.get("apriltag_size_m", 0.162))
    except (TypeError, ValueError):
        return 0.162
    if size <= 0:
        return 0.162
    return size


FLOOR_SNAP_MIN_DEG = 0.0
FLOOR_SNAP_MAX_DEG = 10.0
DEFAULT_FLOOR_SNAP_DEG = DEFAULT_APP_SETTINGS["floor_snap_deg"]


def assume_level_floor(cfg: dict | None = None) -> bool:
    """!True when scene +Z follows the floor plane. ``SCENESCAPE_ASSUME_LEVEL_FLOOR`` overrides."""
    raw = os.environ.get("SCENESCAPE_ASSUME_LEVEL_FLOOR", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    data = cfg if cfg is not None else load_app_settings()
    value = data.get("assume_level_floor", True)
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off")
    return bool(value)


def floor_snap_deg(cfg: dict | None = None) -> float:
    """!Floor-vs-gravity angle treated as level. ``SCENESCAPE_FLOOR_SNAP_DEG`` overrides."""
    raw = os.environ.get("SCENESCAPE_FLOOR_SNAP_DEG", "").strip()
    data = cfg if cfg is not None else load_app_settings()
    try:
        value = float(raw) if raw else float(data.get("floor_snap_deg", DEFAULT_FLOOR_SNAP_DEG))
    except (TypeError, ValueError):
        return DEFAULT_FLOOR_SNAP_DEG
    if value != value:
        return DEFAULT_FLOOR_SNAP_DEG
    return min(FLOOR_SNAP_MAX_DEG, max(FLOOR_SNAP_MIN_DEG, value))


def load_app_settings() -> dict:
    """!Return the unified settings dict with defaults applied."""
    cfg = dict(DEFAULT_APP_SETTINGS)
    if os.path.isfile(APP_SETTINGS_PATH):
        user_cfg = _sanitize_cfg(_load_json(APP_SETTINGS_PATH))
        if user_cfg:
            cfg.update(user_cfg)
            if isinstance(user_cfg.get("detection"), dict):
                cfg["detection"] = {**DEFAULT_APP_SETTINGS["detection"], **user_cfg["detection"]}
    return _sanitize_cfg(cfg)


def save_app_settings(cfg: dict) -> None:
    """!Persist the single app settings file to disk (atomic, with .bak)."""
    os.makedirs(os.path.dirname(APP_SETTINGS_PATH), exist_ok=True)
    clean_cfg = _sanitize_cfg(cfg or {})
    merged = dict(DEFAULT_APP_SETTINGS)
    if clean_cfg:
        merged.update(clean_cfg)
    if isinstance(clean_cfg.get("detection"), dict):
        merged["detection"] = {**DEFAULT_APP_SETTINGS["detection"], **clean_cfg["detection"]}
    tmp = f"{APP_SETTINGS_PATH}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(_sanitize_cfg(merged), fh, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    if os.path.isfile(APP_SETTINGS_PATH):
        try:
            shutil.copy2(APP_SETTINGS_PATH, APP_SETTINGS_PATH + ".bak")
        except OSError:
            pass
    os.replace(tmp, APP_SETTINGS_PATH)
