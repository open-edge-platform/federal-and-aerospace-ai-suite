# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Package a captured keyframe session as a ``keyframes`` mapping artifact.

The zip carries the standard artifact ``manifest.json`` plus ``frames/*.jpg``.
Poses and intrinsics go in ``cameras[]`` so the server can hand them to a world
model as priors without knowing anything about the handheld's session format.
"""

from __future__ import annotations

import json
import logging
import os
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from handheld.map_manager.mapping_client import cull_manifest_frames
from handheld.map_manager.mapping_config import load_mapping_config, upload_culling_options
from handheld.map_manager.mesh_align import matrix_to_extrinsics_quat
from handheld.map_manager.tf_utils import _quat_to_matrix

log = logging.getLogger(__name__)

METHOD = "keyframes"
# Mapping service hard limit per request; the server may cull further.
MAX_FRAMES = 50


def _default_culling(cfg: dict | None) -> dict:
    opts = upload_culling_options(cfg)
    # Coverage beats cadence for reconstruction: keep every frame the pose
    # thresholds admit, then cap at the service limit.
    opts["upload_stride"] = int((cfg or {}).get("upload_stride") or 1)
    max_frames = opts.get("max_upload_frames") or MAX_FRAMES
    opts["max_upload_frames"] = min(int(max_frames), MAX_FRAMES)
    if not (cfg or {}).get("min_pose_translation_m") and not (cfg or {}).get(
        "min_pose_rotation_deg"
    ):
        opts["min_pose_translation_m"] = 0.15
        opts["min_pose_rotation_deg"] = 10.0
    return opts


def _to_scene(scene_T_map: np.ndarray, translation, rotation_xyzw) -> tuple[list, list]:
    pose = np.eye(4, dtype=np.float64)
    pose[:3, :3] = _quat_to_matrix(*(float(v) for v in rotation_xyzw))
    pose[:3, 3] = np.asarray(translation, dtype=np.float64)
    pose = scene_T_map @ pose
    return [float(v) for v in pose[:3, 3]], list(matrix_to_extrinsics_quat(pose[:3, :3]))


def build_keyframes_bundle(
    session_dir: str | Path,
    out_path: str | Path,
    *,
    contributor: str = "",
    fiducials: list | None = None,
    cfg: dict | None = None,
    T_scene_map: np.ndarray | None = None,
) -> dict:
    """!Write ``out_path`` and return the manifest that went into it.

    Session poses are raw SLAM ``map``→optical. The server registers the
    reconstruction to these poses, so they must be in the scene frame:
    pass ``T_scene_map`` (floor-cal / alignment) and they are converted.
    """
    session_dir = Path(session_dir)
    with open(session_dir / "manifest.json", encoding="utf-8") as fh:
        session = json.load(fh)

    frame = session.get("frame", "map")
    scene_T_map = None
    if T_scene_map is not None and frame == "map":
        scene_T_map = np.asarray(T_scene_map, dtype=np.float64).reshape(4, 4)
        frame = "scene"

    cfg = cfg if cfg is not None else load_mapping_config()
    opts = _default_culling(cfg)
    frames = cull_manifest_frames(session, opts)
    if not frames:
        raise ValueError("Session has no keyframes to upload")

    intr = session.get("intrinsics") or {}
    cameras = []
    members: list[tuple[str, Path]] = []
    for entry in frames:
        rel = entry.get("file")
        src = session_dir / rel if rel else None
        if src is None or not src.is_file():
            continue
        loc = entry.get("camera_location") or {}
        translation, rotation = loc.get("translation"), loc.get("rotation")
        if scene_T_map is not None and translation is not None and rotation is not None:
            translation, rotation = _to_scene(scene_T_map, translation, rotation)
        cam_id = f"kf{int(entry.get('index', len(cameras))):06d}"
        cam = {
            "id": cam_id,
            "kind": "observed",
            "file": f"frames/{src.name}",
            "stamp": {"sec": entry.get("stamp_sec"), "nsec": entry.get("stamp_nsec")},
            "translation": translation,
            # Camera-to-world (world→optical), rotation as [x, y, z, w].
            "quaternion_xyzw": rotation,
        }
        if intr:
            cam["intrinsics"] = {
                k: intr.get(k) for k in ("width", "height", "fx", "fy", "cx", "cy")
            }
        cameras.append(cam)
        members.append((cam["file"], src))

    manifest = {
        "version": 1,
        "method": METHOD,
        "contributor": contributor or "",
        "created": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "source": {
            "device": "scenescape-handheld",
            "session_id": session.get("session_id"),
            "captured_at": session.get("created_at"),
            "finished_at": session.get("finished_at"),
        },
        "frame": frame,
        "fiducials": fiducials or [],
        "cameras": cameras,
        "stats": {
            "captured_frames": len(session.get("frames") or []),
            "uploaded_frames": len(cameras),
            "culling": opts,
        },
    }

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        for name, src in members:
            archive.write(src, name, compress_type=zipfile.ZIP_STORED)
    log.info(
        "Keyframes bundle %s: %d/%d frames, %.1f MB",
        out_path.name,
        len(cameras),
        manifest["stats"]["captured_frames"],
        os.path.getsize(out_path) / (1024 * 1024),
    )
    return manifest
