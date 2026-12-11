# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Multi-scene library for the Linux handheld (iOS SavedScene parity)."""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import uuid
from typing import Any

from handheld.app_settings import load_app_settings, save_app_settings
from handheld.map_manager import config

log = logging.getLogger(__name__)


def _empty_scene(scene_id: str | None = None) -> dict[str, Any]:
    return {
        "id": scene_id or str(uuid.uuid4()),
        "url": "",
        "username": "",
        "password": "",
        "skip_tls": True,
        "scene_name": "handheld-01",
        "scene_uid": "",
        "pairing_key": "",
        "camera_id": "handheld-01",
        "detection_prompt": "person, chair",
        "detection_enabled": False,
    }


def _legacy_map_has_data() -> bool:
    legacy = os.path.join(config.DATA_ROOT, "map")
    if not os.path.isdir(legacy):
        return False
    for name in (
        "baseline.glb",
        "mapping_bundle.zip",
        "baseline_points.bin",
        "baseline_meta.json",
    ):
        path = os.path.join(legacy, name)
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return True
    return False


class LibraryUnreadable(RuntimeError):
    """!scene_library.json exists but could not be parsed; writers must not clobber it."""


# One process-wide lock for every read-modify-write of the library so two
# threads (GUI slot, HTTP status thread, pairing) never interleave a save.
_lock = threading.RLock()


def _backup_path() -> str:
    return config.SCENE_LIBRARY_PATH + ".bak"


def _parse_library(path: str) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, list):
        return [s for s in data if isinstance(s, dict) and s.get("id")]
    if isinstance(data, dict) and isinstance(data.get("scenes"), list):
        return [s for s in data["scenes"] if isinstance(s, dict) and s.get("id")]
    raise ValueError("unexpected scene_library layout")


def _read_library(strict: bool) -> list[dict[str, Any]]:
    """!Parse the library; fall back to the last good backup if the main file is bad.

    With ``strict`` an unreadable library raises :class:`LibraryUnreadable`
    instead of returning [] so that callers about to write do not replace a
    user's scenes with a single new one.
    """
    path = config.SCENE_LIBRARY_PATH
    bak = _backup_path()
    if not os.path.isfile(path):
        if not os.path.isfile(bak):
            return []
        log.warning("scene_library.json missing; backup present")
    else:
        try:
            return _parse_library(path)
        except Exception as exc:
            log.warning("scene_library load failed: %s", exc)
    if os.path.isfile(bak):
        try:
            scenes = _parse_library(bak)
            log.warning("scene_library: restored %d scene(s) from backup", len(scenes))
            save_library(scenes, backup=False)
            return scenes
        except Exception as exc:
            log.warning("scene_library backup unreadable: %s", exc)
    if strict:
        raise LibraryUnreadable(config.SCENE_LIBRARY_PATH)
    return []


def load_library() -> list[dict[str, Any]]:
    """!Read scene_library.json. Never writes: migration is an explicit startup step."""
    with _lock:
        return _read_library(strict=False)


def save_library(scenes: list[dict[str, Any]], *, backup: bool = True) -> None:
    """!Atomically replace the library; keep the previous file as ``.bak``."""
    with _lock:
        os.makedirs(config.DATA_ROOT, exist_ok=True)
        path = config.SCENE_LIBRARY_PATH
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "scenes": scenes}, fh, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        if backup and os.path.isfile(path):
            try:
                shutil.copy2(path, _backup_path())
            except OSError as exc:
                log.warning("scene_library backup failed: %s", exc)
        os.replace(tmp, path)


def get_scene(scene_id: str) -> dict[str, Any] | None:
    sid = str(scene_id or "").strip()
    for scene in load_library():
        if scene.get("id") == sid:
            return dict(scene)
    return None


def upsert_scene(scene: dict[str, Any]) -> dict[str, Any]:
    entry = _empty_scene(scene.get("id"))
    entry.update({k: v for k, v in scene.items() if k in entry or k == "id"})
    if not entry.get("id"):
        entry["id"] = str(uuid.uuid4())
    with _lock:
        scenes = _read_library(strict=True)
        for i, existing in enumerate(scenes):
            if existing.get("id") == entry["id"]:
                scenes[i] = entry
                save_library(scenes)
                return entry
        scenes.append(entry)
        save_library(scenes)
    os.makedirs(config.scene_map_dir(entry["id"]), exist_ok=True)
    return entry


def delete_scene(scene_id: str) -> bool:
    sid = str(scene_id or "").strip()
    if not sid:
        return False
    with _lock:
        scenes = _read_library(strict=True)
        next_scenes = [s for s in scenes if s.get("id") != sid]
        if len(next_scenes) == len(scenes):
            return False
        save_library(next_scenes)
    map_dir = config.scene_map_dir(sid)
    if os.path.isdir(map_dir):
        shutil.rmtree(map_dir, ignore_errors=True)
    settings = load_app_settings()
    if settings.get("active_scene_id") == sid:
        settings["active_scene_id"] = next_scenes[0]["id"] if next_scenes else ""
        save_app_settings(settings)
    return True


def apply_scene_to_app_settings(scene: dict[str, Any]) -> dict:
    """!Copy scene connection fields into the active app_settings (compat).

    Camera ID stays device-global (gear / Device form) — not overwritten per scene.
    """
    settings = load_app_settings()
    settings["url"] = scene.get("url") or ""
    settings["username"] = scene.get("username") or ""
    settings["password"] = scene.get("password") or ""
    settings["skip_tls"] = bool(scene.get("skip_tls", True))
    settings["scene_uid"] = scene.get("scene_uid") or ""
    settings["scene_name"] = scene.get("scene_name") or "handheld-01"
    camera_id = str(settings.get("camera_id") or "handheld-01").strip() or "handheld-01"
    settings["camera_id"] = camera_id
    detection = dict(settings.get("detection") or {})
    detection["prompt"] = (
        scene.get("detection_prompt") or detection.get("prompt") or "person, chair"
    )
    detection["enabled"] = bool(scene.get("detection_enabled", detection.get("enabled", False)))
    detection["camera_id"] = camera_id
    settings["detection"] = detection
    settings["active_scene_id"] = scene.get("id") or ""
    save_app_settings(settings)
    return settings


def activate_scene(scene_id: str) -> dict[str, Any]:
    """!Switch map paths + app_settings to *scene_id*. Raises if missing."""
    scene = get_scene(scene_id)
    if scene is None:
        raise KeyError(f"unknown scene id: {scene_id}")
    config.set_active_scene(scene["id"])
    apply_scene_to_app_settings(scene)
    return scene


def migrate_legacy_if_needed() -> None:
    """!Promote global map/ + app_settings into the first library card once."""
    path = config.SCENE_LIBRARY_PATH
    if os.path.isfile(path):
        return
    if os.path.isfile(_backup_path()):
        # A missing library with a backup beside it is a loss, not a first run.
        _read_library(strict=False)
        if os.path.isfile(path):
            return
    log.warning("scene_library.json missing — creating it from app settings")
    settings = load_app_settings()
    scene = _empty_scene()
    scene["url"] = settings.get("url") or ""
    scene["username"] = settings.get("username") or ""
    scene["password"] = settings.get("password") or ""
    scene["skip_tls"] = bool(settings.get("skip_tls", True))
    scene["scene_uid"] = settings.get("scene_uid") or ""
    scene["scene_name"] = settings.get("scene_name") or "handheld-01"
    scene["camera_id"] = settings.get("camera_id") or "handheld-01"
    detection = settings.get("detection") or {}
    if isinstance(detection, dict):
        scene["detection_prompt"] = detection.get("prompt") or "person, chair"
        scene["detection_enabled"] = bool(detection.get("enabled", False))

    dest = config.scene_map_dir(scene["id"])
    os.makedirs(dest, exist_ok=True)
    legacy_map = os.path.join(config.DATA_ROOT, "map")
    if _legacy_map_has_data():
        for name in os.listdir(legacy_map):
            src = os.path.join(legacy_map, name)
            dst = os.path.join(dest, name)
            if os.path.isfile(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)
        legacy_db = os.path.join(config.DATA_ROOT, "rtabmap.db")
        dest_db = os.path.join(dest, "rtabmap.db")
        if os.path.isfile(legacy_db) and not os.path.exists(dest_db):
            shutil.copy2(legacy_db, dest_db)
        log.info("Migrated legacy map/ into maps/%s/", scene["id"])

    save_library([scene])
    settings["active_scene_id"] = scene["id"]
    save_app_settings(settings)
    config.set_active_scene(scene["id"])
    log.info("Created scene_library.json with scene %s (%s)", scene["id"], scene["scene_name"])


def ensure_active_scene() -> dict[str, Any] | None:
    """!Migrate if needed and bind config paths to the active library scene."""
    with _lock:
        migrate_legacy_if_needed()
    scenes = load_library()
    if not scenes:
        return None
    settings = load_app_settings()
    active = str(settings.get("active_scene_id") or "").strip()
    if not active or get_scene(active) is None:
        active = scenes[0]["id"]
        settings["active_scene_id"] = active
        save_app_settings(settings)
    return activate_scene(active)
