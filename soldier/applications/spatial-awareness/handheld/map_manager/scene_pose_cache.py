# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Persistent per-scene mesh-pose cache for the handheld viewer.

The scene mesh pose (translation/rotation/scale) rarely changes, but the viewer
needs it immediately at startup to place tracked overlays.  Caching the last
known good pose on disk makes it available synchronously — with no network call
on the UI thread — while a background refresh keeps it current.
"""

import json
import logging
import os
import tempfile
import threading

from handheld.map_manager.config import SCENE_POSE_CACHE

log = logging.getLogger(__name__)

_lock = threading.Lock()

DEFAULT_TRANSLATION = [0.0, 0.0, 0.0]
DEFAULT_ROTATION = [0.0, 0.0, 0.0]
DEFAULT_SCALE = [1.0, 1.0, 1.0]


def _read_all() -> dict:
    if not os.path.isfile(SCENE_POSE_CACHE):
        return {}
    try:
        with open(SCENE_POSE_CACHE, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        log.warning("scene pose cache read failed: %s", exc)
        return {}


def load_cached_pose(scene_uid: str) -> dict | None:
    """!Return cached {translation, rotation, scale} for *scene_uid*, or None."""
    uid = str(scene_uid or "").strip()
    if not uid:
        return None
    with _lock:
        entry = _read_all().get(uid)
    if not isinstance(entry, dict):
        return None
    return {
        "translation": entry.get("translation") or list(DEFAULT_TRANSLATION),
        "rotation": entry.get("rotation") or list(DEFAULT_ROTATION),
        "scale": entry.get("scale") or list(DEFAULT_SCALE),
    }


def store_cached_pose(scene_uid: str, translation, rotation, scale) -> None:
    """!Persist the mesh pose for *scene_uid*, writing atomically."""
    uid = str(scene_uid or "").strip()
    if not uid:
        return
    entry = {
        "translation": [float(translation[0]), float(translation[1]), float(translation[2])],
        "rotation": [float(rotation[0]), float(rotation[1]), float(rotation[2])],
        "scale": [float(scale[0]), float(scale[1]), float(scale[2])],
    }
    with _lock:
        data = _read_all()
        if data.get(uid) == entry:
            return
        data[uid] = entry
        try:
            os.makedirs(os.path.dirname(SCENE_POSE_CACHE), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(SCENE_POSE_CACHE), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.replace(tmp, SCENE_POSE_CACHE)
        except Exception as exc:
            log.warning("scene pose cache write failed: %s", exc)
