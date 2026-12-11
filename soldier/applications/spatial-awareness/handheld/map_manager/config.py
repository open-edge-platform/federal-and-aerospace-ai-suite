# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Paths and defaults for the handheld map manager.

Map paths are mutable: call ``set_active_scene(scene_id)`` so per-scene
directories under ``maps/<id>/`` replace the legacy single ``map/`` root.
"""

import json
import os

DATA_ROOT = os.path.expanduser("~/.local/share/scenescape-handheld")
MAPS_ROOT = os.path.join(DATA_ROOT, "maps")
# Active map directory — updated by set_active_scene().
MAP_DIR = os.path.join(DATA_ROOT, "map")
# Keyframe sessions belong to a scene: clearing one scene's map must not
# discard another scene's build input.
SESSIONS_DIR = os.path.join(MAP_DIR, "sessions")

BASELINE_POINTS = os.path.join(MAP_DIR, "baseline_points.bin")
BASELINE_COLORS = os.path.join(MAP_DIR, "baseline_colors.bin")
BASELINE_META = os.path.join(MAP_DIR, "baseline_meta.json")
BASELINE_GLB = os.path.join(MAP_DIR, "baseline.glb")
RTABMAP_DB = os.path.join(DATA_ROOT, "rtabmap.db")
MAPPING_BUNDLE_ZIP = os.path.join(MAP_DIR, "mapping_bundle.zip")
MAP_COLORS = os.path.join(MAP_DIR, "map_colors.json")
MAPPING_CONFIG = os.path.join(DATA_ROOT, "mapping.json")
SCENE_POSE_CACHE = os.path.join(DATA_ROOT, "scene_pose_cache.json")
SCENE_LIBRARY_PATH = os.path.join(DATA_ROOT, "scene_library.json")

_ACTIVE_SCENE_ID = None


def _refresh_map_paths() -> None:
    """!Rebind map-relative path globals from the current MAP_DIR."""
    global BASELINE_POINTS, BASELINE_COLORS, BASELINE_META, BASELINE_GLB
    global MAPPING_BUNDLE_ZIP, MAP_COLORS, SESSIONS_DIR
    BASELINE_POINTS = os.path.join(MAP_DIR, "baseline_points.bin")
    BASELINE_COLORS = os.path.join(MAP_DIR, "baseline_colors.bin")
    BASELINE_META = os.path.join(MAP_DIR, "baseline_meta.json")
    BASELINE_GLB = os.path.join(MAP_DIR, "baseline.glb")
    MAPPING_BUNDLE_ZIP = os.path.join(MAP_DIR, "mapping_bundle.zip")
    MAP_COLORS = os.path.join(MAP_DIR, "map_colors.json")
    SESSIONS_DIR = os.path.join(MAP_DIR, "sessions")


def active_scene_id():
    return _ACTIVE_SCENE_ID


def scene_map_dir(scene_id: str) -> str:
    return os.path.join(MAPS_ROOT, str(scene_id))


def set_active_scene(scene_id) -> str:
    """!Point MAP_DIR / RTABMAP_DB at ``maps/<scene_id>/`` (or clear to legacy).

    Returns the active map directory path. Callers that read ``config.MAP_DIR``
    (module attribute) see updates; ``from config import MAP_DIR`` bindings do not.
    """
    global MAP_DIR, RTABMAP_DB, _ACTIVE_SCENE_ID
    sid = str(scene_id or "").strip()
    if not sid:
        _ACTIVE_SCENE_ID = None
        MAP_DIR = os.path.join(DATA_ROOT, "map")
        RTABMAP_DB = os.path.join(DATA_ROOT, "rtabmap.db")
    else:
        _ACTIVE_SCENE_ID = sid
        MAP_DIR = scene_map_dir(sid)
        RTABMAP_DB = os.path.join(MAP_DIR, "rtabmap.db")
    _refresh_map_paths()
    ensure_map_dir()
    return MAP_DIR


DEFAULT_COLORS = {
    "baseline": "#4488ff",
    "point_size": 0.008,
    "opacity": 0.7,
}

DEPTH_MIN_M = 0.3
# D455 depth noise ∝ z²: at 3 m noise is ~20–30 mm, right at the 2 cm error
# budget.  Beyond 3 m the sensor routinely produces ghost halos.  Cutting the
# pipeline hard eliminates far-field noise at the source; any close-range
# flying pixels that slip through are caught by FLYING_MAX_DELTA_M below.
# User-configurable (Device settings → Max depth).  slam_process exports the
# same value to the SLAM launch file so Kp/MaxDepth and cloud_max_depth agree.
# Always read as ``config.DEPTH_MAX_M``.
DEPTH_MAX_M = 3.0


def set_max_depth(value_m: float) -> float:
    """!Apply the user's depth cutoff to every module that reads ``config.DEPTH_MAX_M``."""
    global DEPTH_MAX_M
    from handheld.app_settings import max_depth_m

    DEPTH_MAX_M = max_depth_m({"max_depth_m": value_m})
    return DEPTH_MAX_M


try:
    from handheld.app_settings import max_depth_m as _max_depth_m

    DEPTH_MAX_M = _max_depth_m()
except Exception:
    pass
# Reject pixels that deviate from their 3×3 neighbourhood median by more than
# this distance.  4 cm is aggressive enough to catch flying pixels at depth
# discontinuities while preserving legitimate closely-spaced surfaces (a real
# surface-to-surface step < 4 cm at handheld distances is extremely rare indoors).
FLYING_MAX_DELTA_M = 0.04
MIN_INLIERS = 50  # must match Vis/MinInliers in slam.launch.py

# Live cloud_map — voxel downsampled for viewer preview / save gather
PREVIEW_VOXEL = 0.025
PREVIEW_MAX_POINTS = 200_000

# Verbose loop-closure diagnostics: log the full retrieval/verification state on
# EVERY keyframe (BoW score, top hypothesis, visual matches/inliers, rejection
# reason, proximity detections).  Useful for gathering a clean loop-walk trace to
# see exactly where relocalization is failing.  Left False for normal operation;
# with it off we still log accepted loop closures, empty-WM warnings, and any
# keyframe that had a real (rejected) hypothesis.
LOOP_DIAG_VERBOSE = False

EXTRACT_VOXEL = 0.01
MAX_EXTRACT_POINTS = 500_000

# Baseline GLB export fidelity (Poisson-from-cloud path).
# Keep handheld and Scenescape identical by generating one higher-fidelity
# baseline mesh on handheld, then uploading that same GLB.
EXPORT_POISSON_DEPTH = 10
EXPORT_DENSITY_TRIM_QUANTILE = 0.003
# Distance/height crop must be loose enough that a slightly wavy Poisson floor
# is not shredded; ballooning above empty space is still metres, not centimetres.
EXPORT_MESH_MAX_VERTEX_DISTANCE = 0.30
EXPORT_MESH_HEIGHT_MARGIN = 0.12
# Open3D fill_holes uses max hole *radius*. 0.25 m ≈ holes smaller than 50 cm across.
EXPORT_HOLE_FILL_RADIUS_M = 0.25
EXPORT_SOR_NEIGHBORS = 24
EXPORT_SOR_STD_RATIO = 2.5
EXPORT_NORMAL_RADIUS = 0.08
EXPORT_NORMAL_MAX_NN = 48

# Level map to z-up floor plane when saving baseline (Scenescape parity).
ALIGN_FLOOR_ON_SAVE = True
# Prefer IMU gravity over OBB floor guessing when enough samples were collected.
ALIGN_GRAVITY_FROM_IMU = True
IMU_TOPIC = "/camera/camera/imu"
IMU_GRAVITY_MIN_SAMPLES = 30
IMU_GRAVITY_EMA_SAMPLES = 160  # ~8 s at the 20 Hz kept-sample rate
IMU_GRAVITY_MAG_TOL = 1.5  # reject when | |a| - 9.81 | exceeds this (m/s²)
IMU_MAX_ANGULAR_RAD_S = 0.5  # reject samples during fast rotation

# Pre-mapping floor calibration (AR-style — point at floor before mapping).
FLOOR_CAL_MIN_POINTS = 800
FLOOR_CAL_MAX_DEPTH_M = 3.5
FLOOR_CAL_RANSAC_ITERS = 120
FLOOR_CAL_PLANE_THRESH_M = 0.025
FLOOR_CAL_MIN_INLIERS = 200
FLOOR_CAL_MIN_INLIER_RATIO = 0.55
FLOOR_CAL_MIN_CONFIDENCE = 0.62
FLOOR_CAL_MIN_FRAMES = 8
FLOOR_CAL_BUFFER_FRAMES = 12
FLOOR_CAL_NORMAL_SPREAD_DEG = 8.0
FLOOR_CAL_GRAVITY_MAX_DEG = 18.0
FLOOR_CAL_MIN_DOWN_DOT = 0.35  # camera forward · gravity (negative = looking down)

# Matches slam.launch.py Odom/ResetCountdown. 45 frames (~1.5 s) rides through
# brief blur without opening a new map session. Floor calibration watches a
# low-feature floor for longer, so it temporarily raises the countdown, then
# restores this value once the floor locks and SLAM is still running.
ODOM_RESET_COUNTDOWN = 45
FLOOR_CAL_ODOM_RESET_COUNTDOWN = 240

# Scene-frame level (floor_level.py). Read live from App Settings / env via
# handheld.app_settings.assume_level_floor() and floor_snap_deg().

# SLAM ``/cloud_map`` + ``rtabmap.db`` are the geometric source of truth.
RTAB_MAP_AUTHORITY = True
RTAB_MIN_GATHER_POINTS = 500  # min pts before save accepts RTAB gather
# After loop closure RTAB-Map often republishes only the local neighborhood
# (~few thousand pts) while the assembled session cloud is rebuilt.  A drop
# below this fraction of the kept session cloud is treated as that collapse.
CLOUD_COLLAPSE_KEEP_RATIO = 0.4


def is_transient_cloud_collapse(new_count: int, kept_count: int) -> bool:
    """!True when a new /cloud_map looks like a loop-closure local rebuild."""
    if kept_count < RTAB_MIN_GATHER_POINTS:
        return False
    return int(new_count) < int(kept_count * CLOUD_COLLAPSE_KEEP_RATIO)


# TF frame names to try for depth-aligned optical frame (RealSense namespace)
OPTICAL_FRAMES = (
    "camera/camera_color_optical_frame",
    "camera/camera/camera_color_optical_frame",
    "camera_color_optical_frame",
)


def ensure_map_dir() -> None:
    os.makedirs(MAP_DIR, exist_ok=True)


def ensure_sessions_dir() -> None:
    os.makedirs(SESSIONS_DIR, exist_ok=True)


def load_colors() -> dict:
    ensure_map_dir()
    if not os.path.isfile(MAP_COLORS):
        save_colors(DEFAULT_COLORS)
        return dict(DEFAULT_COLORS)
    try:
        with open(MAP_COLORS, encoding="utf-8") as fh:
            data = json.load(fh)
        out = dict(DEFAULT_COLORS)
        out.update(data)
        return out
    except Exception:
        return dict(DEFAULT_COLORS)


def save_colors(colors: dict) -> None:
    ensure_map_dir()
    with open(MAP_COLORS, "w", encoding="utf-8") as fh:
        json.dump(colors, fh, indent=2)
