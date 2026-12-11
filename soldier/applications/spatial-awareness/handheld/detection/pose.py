# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Convert SLAM poses to Scenescape extrinsics dicts.

Scenescape keeps two rotation conventions on purpose:

* **Live / MQTT / regulated** — ``rotation`` is always a normalized quaternion
  ``[x, y, z, w]``. Handheld MQTT ``extrinsics`` and analytics regulated
  ``cameras[]`` use this form; the manager 3D viewer applies it via quaternion.
* **Configured / REST camera record** — manager ``POST /api/v1/camera/...``
  still stores intrinsic XYZ Euler degrees with ``transform_type: "euler"``.

Camera pose authority is selected with ``pose_locked`` on the REST camera
record:

* ``False`` / unlocked (default for new cameras) — MQTT ``extrinsics`` (and
  unlocked optics) drive the runtime pose; durable calibration only
  initializes it.
* ``True`` / locked — only stored calibration controls the runtime pose;
  observation extrinsics and optics are ignored.

Helpers in this module produce the live (quaternion) form from a pose matrix
and convert that form to Euler when writing durable calibration.
"""

import math

import numpy as np

# Match Scenescape Cam.pose_locked. Keep local names so handheld does not
# import scenescape packages at runtime.
POSE_UNLOCKED = False
POSE_LOCKED = True


def matrix_to_quaternion(rot: np.ndarray) -> list[float]:
    """!Return quaternion [x, y, z, w] from a 3×3 rotation matrix."""
    m = rot.astype(np.float64)
    trace = float(m[0, 0] + m[1, 1] + m[2, 2])
    if trace > 0.0:
        s = np.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (m[2, 1] - m[1, 2]) / s
        y = (m[0, 2] - m[2, 0]) / s
        z = (m[1, 0] - m[0, 1]) / s
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = np.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        w = (m[2, 1] - m[1, 2]) / s
        x = 0.25 * s
        y = (m[0, 1] + m[1, 0]) / s
        z = (m[0, 2] + m[2, 0]) / s
    elif m[1, 1] > m[2, 2]:
        s = np.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        w = (m[0, 2] - m[2, 0]) / s
        x = (m[0, 1] + m[1, 0]) / s
        y = 0.25 * s
        z = (m[1, 2] + m[2, 1]) / s
    else:
        s = np.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        w = (m[1, 0] - m[0, 1]) / s
        x = (m[0, 2] + m[2, 0]) / s
        y = (m[1, 2] + m[2, 1]) / s
        z = 0.25 * s
    return [float(x), float(y), float(z), float(w)]


def matrix_to_extrinsics(scene_T_optical: np.ndarray) -> dict:
    """!Build live-camera extrinsics (quaternion rotation) for MQTT / analytics.

    Scenescape detector ``camera_extrinsics`` is rigid translation + rotation
    only (``additionalProperties: false``); do not emit ``scale``.
    """
    t = scene_T_optical[:3, 3]
    quat = matrix_to_quaternion(scene_T_optical[:3, :3])
    return {
        "translation": [float(t[0]), float(t[1]), float(t[2])],
        "rotation": quat,
    }


def _quat_to_euler_xyz_deg(quat: list[float] | np.ndarray) -> list[float]:
    """!Intrinsic Tait–Bryan angles (degrees) from quaternion [x, y, z, w]."""
    x, y, z, w = [float(v) for v in quat]
    sinr_cosp = 2.0 * (w * x + y * z)
    cosr_cosp = 1.0 - 2.0 * (x * x + y * y)
    roll = math.atan2(sinr_cosp, cosr_cosp)

    sinp = 2.0 * (w * y - z * x)
    if abs(sinp) >= 1.0:
        pitch = math.copysign(math.pi / 2.0, sinp)
    else:
        pitch = math.asin(sinp)

    siny_cosp = 2.0 * (w * z + x * y)
    cosy_cosp = 1.0 - 2.0 * (y * y + z * z)
    yaw = math.atan2(siny_cosp, cosy_cosp)

    return [
        math.degrees(roll),
        math.degrees(pitch),
        math.degrees(yaw),
    ]


def normalize_quaternion_xyzw(rotation) -> list[float]:
    """!Return a unit quaternion ``[x, y, z, w]`` or raise ``ValueError``."""
    if not isinstance(rotation, (list, tuple)) or len(rotation) != 4:
        raise ValueError("rotation must be quaternion [x,y,z,w]")
    vals = [float(v) for v in rotation]
    if any(not math.isfinite(v) for v in vals):
        raise ValueError("rotation quaternion must contain finite numbers")
    norm = math.sqrt(sum(v * v for v in vals))
    if not math.isfinite(norm) or norm == 0.0:
        raise ValueError("rotation quaternion must have finite nonzero norm")
    return [v / norm for v in vals]


def rotation_to_euler_xyz_deg(rotation) -> list[float]:
    """!Convert a live quaternion or configured Euler triple to Euler XYZ degrees.

    Accepts the same dual input contract analytics uses: length-4 quaternion or
    length-3 intrinsic XYZ degrees. Always returns Euler for REST camera writes.
    """
    if isinstance(rotation, (list, tuple)) and len(rotation) == 3:
        vals = [float(v) for v in rotation]
        if any(not math.isfinite(v) for v in vals):
            raise ValueError("rotation euler must contain finite numbers")
        return vals
    return _quat_to_euler_xyz_deg(normalize_quaternion_xyzw(rotation))


def extrinsics_to_euler_translation(extrinsics: dict) -> tuple[list[float], list[float]]:
    """!Manager REST camera pose fields from a live MQTT extrinsics dict.

    Live ``extrinsics.rotation`` is quaternion; the returned rotation is Euler
    XYZ degrees for ``transform_type: "euler"`` camera records.
    """
    rot = extrinsics.get("rotation")
    if not rot:
        raise ValueError("extrinsics.rotation must be quaternion [x,y,z,w]")
    trans = extrinsics.get("translation") or [0.0, 0.0, 0.0]
    return [float(v) for v in trans], rotation_to_euler_xyz_deg(rot)


def service_pose_to_rest_fields(pose: dict) -> tuple[list[float], list[float]]:
    """!MapAnything / MQTT-style pose dict → REST translation + Euler degrees.

    ``pose["rotation"]`` may be quaternion ``[x,y,z,w]`` (mapping service) or
    already Euler degrees. Never pass a quaternion into ``rotation_euler_deg``.
    """
    translation = pose.get("translation") or [0.0, 0.0, 0.0]
    if len(translation) != 3:
        raise ValueError("pose.translation must have length 3")
    return [float(v) for v in translation], rotation_to_euler_xyz_deg(pose.get("rotation"))
