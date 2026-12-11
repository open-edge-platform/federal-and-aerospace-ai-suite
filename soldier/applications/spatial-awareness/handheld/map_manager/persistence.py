# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Map persistence status for the viewer."""

import json
import os

from handheld.map_manager import config
from handheld.map_manager.baseline_store import BaselineStore
from handheld.map_manager.scene_frame import sync_scene_frame_meta
from handheld.map_manager.scenescape_config import load_scenescape_config
from handheld.map_manager.session_store import has_session, load_session


def live_baseline_presence(has_flag: bool, meta: dict | None, point_count: int) -> dict:
    """!Saved-map presence for the viewer. Empty geometry is not a saved map."""
    n = int(point_count)
    has = bool(has_flag and n > 0)
    return {
        "has_baseline": has,
        "baseline": dict(meta or {}),
        "baseline_points": n if has else 0,
    }


def get_status() -> dict:
    """!Return JSON-serializable persistence summary."""
    session_meta = {"version": 0, "saved_at": None, "point_count": 0}
    if has_session():
        _, session_meta = load_session()

    presence = live_baseline_presence(False, {"version": 0}, 0)
    try:
        from handheld.map_manager.map_manager import get_manager

        presence = get_manager().map_presence()
    except Exception:
        store = BaselineStore()
        presence = live_baseline_presence(
            store.has_baseline,
            store.meta,
            len(store.baseline_points),
        )

    baseline_meta = sync_scene_frame_meta(dict(presence.get("baseline") or {}))
    scenescape_cfg = load_scenescape_config() or {}
    linked_scene_uid = str(scenescape_cfg.get("scene_uid") or "").strip()
    linked_scene_name = str(scenescape_cfg.get("scene_name") or "").strip()
    scenescape_url = str(scenescape_cfg.get("url") or "").strip()
    # Scene archive, not the legacy global file. A leftover database at
    # ~/.local/share/scenescape-handheld/rtabmap.db must not look like this
    # scene already has a map.
    rtabmap_db = config.RTABMAP_DB
    db_bytes = os.path.getsize(rtabmap_db) if os.path.isfile(rtabmap_db) else 0
    glb_bytes = os.path.getsize(config.BASELINE_GLB) if os.path.isfile(config.BASELINE_GLB) else 0
    # Match slam_process thresholds.
    _RTABMAP_MIN_DB = 512 * 1024
    _RTABMAP_PRESENT_BYTES = 64 * 1024
    has_db = db_bytes >= _RTABMAP_PRESENT_BYTES
    usable_db = db_bytes >= _RTABMAP_MIN_DB

    floor_cal: dict = {}
    try:
        from handheld.map_manager.map_manager import get_manager

        floor_cal = get_manager().floor_cal_status()
    except Exception:
        floor_cal = {"state": "idle", "required": False, "confirmed": False}

    # Get LC/BA event counters for UI LEDs
    events = {}
    try:
        from handheld.map_manager import ros_integration

        events = ros_integration.get_event_counters()
    except Exception:
        events = {
            "loop_closure_count": 0,
            "bundle_adjustment_count": 0,
            "working_memory_empty": 0,
        }

    return {
        "has_session": has_session(),
        "session": session_meta,
        "has_baseline": bool(presence.get("has_baseline")),
        "baseline": baseline_meta,
        "baseline_points": int(presence.get("baseline_points") or 0),
        "has_baseline_glb": glb_bytes > 0,
        "baseline_glb_bytes": glb_bytes,
        "rtabmap_db_bytes": db_bytes,
        "has_rtabmap_db": has_db,
        "has_usable_rtabmap_db": usable_db,
        "map_dir": config.MAP_DIR,
        "active_scene_title": _active_scene_title(),
        "scenescape": {
            "configured": bool(scenescape_cfg),
            "url": scenescape_url,
            "linked_scene_uid": linked_scene_uid,
            "linked_scene_name": linked_scene_name,
        },
        "floor_cal": floor_cal,
        "events": events,
        **_capture_fields(),
    }


def _active_scene_title() -> str:
    """!Gallery card title for the active scene; set even without a manager link."""
    try:
        from handheld.app_settings import load_app_settings
        from handheld.map_manager.scene_library import get_scene

        scene = get_scene(str(load_app_settings().get("active_scene_id") or ""))
        return str((scene or {}).get("scene_name") or "").strip()
    except Exception:
        return ""


def _capture_fields() -> dict:
    try:
        from handheld.map_manager.mapping_reconstruct import capture_status

        cap = capture_status()
        return {
            "capture": cap,
            "capture_frame_count": cap.get("frame_count", 0),
            "capture_session_id": cap.get("session_id"),
        }
    except Exception:
        return {"capture": {"has_session": False, "frame_count": 0}, "capture_frame_count": 0}


def status_json() -> bytes:
    return json.dumps(get_status()).encode()
