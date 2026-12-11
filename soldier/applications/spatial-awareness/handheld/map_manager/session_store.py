# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Persist working map state across app sessions."""

import json
import logging
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from handheld.map_manager import config
from handheld.map_manager.points_codec import load_points_bin, save_points_bin

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger(__name__)


def _session_map() -> str:
    return os.path.join(config.MAP_DIR, "session_map.bin")


def _session_meta() -> str:
    return os.path.join(config.MAP_DIR, "session_meta.json")


def has_session() -> bool:
    path = _session_map()
    return os.path.isfile(path) and os.path.getsize(path) >= 12


def load_session() -> tuple["np.ndarray", dict]:
    import numpy as np

    pts = load_points_bin(_session_map())
    meta = {"version": 0, "saved_at": None, "point_count": 0}
    meta_path = _session_meta()
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as fh:
                meta = json.load(fh)
        except Exception as exc:
            log.warning("session_meta load failed: %s", exc)
    return np.asarray(pts, dtype=np.float32), meta


def save_session(points_map_frame: "np.ndarray") -> dict:
    """!Write the current map point cloud to disk."""
    import numpy as np

    config.ensure_map_dir()
    pts = np.asarray(points_map_frame, dtype=np.float32)
    map_path = _session_map()
    meta_path = _session_meta()
    save_points_bin(map_path, pts)

    prev = 0
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as fh:
                prev = int(json.load(fh).get("version", 0))
        except Exception:
            pass

    meta = {
        "version": prev + 1,
        "saved_at": datetime.now(UTC).isoformat(),
        "point_count": int(len(pts)),
    }
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    log.info("Session map saved v%d (%d points)", meta["version"], len(pts))
    return meta


def clear_session() -> None:
    for path in (_session_map(), _session_meta()):
        try:
            os.remove(path)
        except OSError:
            pass
