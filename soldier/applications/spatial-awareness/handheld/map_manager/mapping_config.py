# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Mapping service URL and TLS settings for offline reconstruction."""

import json
import logging
import os

from handheld.map_manager.config import MAPPING_CONFIG

log = logging.getLogger(__name__)


def load_mapping_config() -> dict | None:
    """!Return mapping service config, or None if not configured.

    Reads ``~/.local/share/scenescape-handheld/mapping.json``.
    """
    cfg: dict = {}
    if os.path.isfile(MAPPING_CONFIG):
        try:
            with open(MAPPING_CONFIG, encoding="utf-8") as fh:
                cfg.update(json.load(fh))
        except Exception as exc:
            log.warning("mapping.json load failed: %s", exc)

    url = (cfg.get("url") or "").strip()
    if not url:
        return None
    return cfg


def upload_culling_options(cfg: dict | None) -> dict:
    """!Normalize optional upload-time keyframe culling settings.

    Defaults prefer a lighter upload set for more stable reconstruction.
    """
    cfg = cfg or {}
    max_frames = cfg.get("max_upload_frames")
    if max_frames is not None:
        max_frames = int(max_frames)
        if max_frames < 1:
            max_frames = None

    max_side = cfg.get("max_upload_side_px")
    if max_side is not None:
        max_side = int(max_side)
        if max_side < 1:
            max_side = None

    jpeg_q = cfg.get("jpeg_quality")
    if jpeg_q is not None:
        jpeg_q = int(jpeg_q)
        if jpeg_q < 1 or jpeg_q > 100:
            jpeg_q = None

    # Default stride 2 to reduce uploaded frames by ~50% unless explicitly
    # overridden in mapping.json.
    stride = int(cfg.get("upload_stride") or 2)
    if stride < 1:
        stride = 1

    return {
        "max_upload_frames": max_frames,
        "min_pose_translation_m": float(cfg.get("min_pose_translation_m") or 0.0),
        "min_pose_rotation_deg": float(cfg.get("min_pose_rotation_deg") or 0.0),
        "upload_stride": stride,
        "max_upload_side_px": max_side,
        "jpeg_quality": jpeg_q,
    }
