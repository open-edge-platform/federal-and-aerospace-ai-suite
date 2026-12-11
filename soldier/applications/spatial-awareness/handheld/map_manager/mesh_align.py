# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Align MapAnything GLB meshes from model frame into the SLAM map frame."""

from __future__ import annotations

import logging
import math
from typing import Any

import numpy as np
import trimesh

log = logging.getLogger(__name__)

_RIGID_SCALE_EPS = 0.05


def _quat_to_matrix(quat: np.ndarray) -> np.ndarray:
    """!Rotation matrix from quaternion [x, y, z, w]."""
    x, y, z, w = quat.astype(np.float64)
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ],
        dtype=np.float64,
    )


def location_to_matrix(loc: dict) -> np.ndarray:
    """!Build a 4×4 pose matrix from a Scenescape camera_location dict.

    Inverse of ``matrix_to_extrinsics`` / ``Transform._poseToPoseMat``.
    """
    t = np.asarray(loc["translation"], dtype=np.float64).reshape(3)
    q = np.asarray(loc["rotation"], dtype=np.float64).reshape(4)
    scale = np.asarray(loc.get("scale", [1.0, 1.0, 1.0]), dtype=np.float64).reshape(3)
    rmat = _quat_to_matrix(q)
    pose = np.eye(4, dtype=np.float64)
    pose[:3, :3] = rmat
    pose[:3, 3] = t
    diag_scale = np.diag(np.hstack([scale, [1.0]]))
    return pose @ diag_scale


def rotation_angle_deg(rot: np.ndarray) -> float:
    """!Axis-angle magnitude (degrees) of a 3×3 rotation matrix."""
    cos = (float(np.trace(rot)) - 1.0) * 0.5
    cos = max(-1.0, min(1.0, cos))
    return math.degrees(math.acos(cos))


def _matrix_to_quaternion(rot: np.ndarray) -> np.ndarray:
    """!Return quaternion [x, y, z, w] from a 3×3 rotation matrix."""
    x, y, z, w = matrix_to_extrinsics_quat(rot)
    return np.array([x, y, z, w], dtype=np.float64)


def matrix_to_extrinsics_quat(rot: np.ndarray) -> tuple[float, float, float, float]:
    """!Shared quaternion extraction (matches ``handheld.detection.pose``)."""
    m = rot.astype(np.float64)
    trace = float(m[0, 0] + m[1, 1] + m[2, 2])
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (m[2, 1] - m[1, 2]) / s
        y = (m[0, 2] - m[2, 0]) / s
        z = (m[1, 0] - m[0, 1]) / s
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        w = (m[2, 1] - m[1, 2]) / s
        x = 0.25 * s
        y = (m[0, 1] + m[1, 0]) / s
        z = (m[0, 2] + m[2, 0]) / s
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        w = (m[0, 2] - m[2, 0]) / s
        x = (m[0, 1] + m[1, 0]) / s
        y = 0.25 * s
        z = (m[1, 2] + m[2, 1]) / s
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        w = (m[1, 0] - m[0, 1]) / s
        x = (m[0, 2] + m[2, 0]) / s
        y = (m[1, 2] + m[2, 1]) / s
        z = 0.25 * s
    return float(x), float(y), float(z), float(w)


def _project_to_rotation(mat: np.ndarray) -> np.ndarray:
    """!Nearest proper rotation matrix (SO(3)) via SVD."""
    u, _, vt = np.linalg.svd(mat.astype(np.float64))
    rot = u @ vt
    if np.linalg.det(rot) < 0:
        u[:, -1] *= -1.0
        rot = u @ vt
    return rot


def _average_rotation(rels: list[np.ndarray]) -> np.ndarray:
    """!Average rotation from per-frame map←model estimates."""
    quats = np.stack([_matrix_to_quaternion(_project_to_rotation(r[:3, :3])) for r in rels])
    ref = quats[0]
    for i in range(1, len(quats)):
        if float(np.dot(quats[i], ref)) < 0.0:
            quats[i] *= -1.0
    q_mean = quats.mean(axis=0)
    norm = float(np.linalg.norm(q_mean))
    if norm < 1e-12:
        return np.eye(3, dtype=np.float64)
    q_mean /= norm
    return _quat_to_matrix(q_mean)


def _estimate_uniform_scale(
    src: np.ndarray,
    dst: np.ndarray,
    rot: np.ndarray,
) -> float:
    """!Least-squares uniform scale after rotation is fixed."""
    mu_src = src.mean(axis=0)
    mu_dst = dst.mean(axis=0)
    src_c = src - mu_src
    dst_c = dst - mu_dst
    src_r = (rot @ src_c.T).T
    denom = float(np.sum(src_r * src_r))
    if denom < 1e-12:
        return 1.0
    return float(np.sum(src_r * dst_c) / denom)


def _euler_xyz_deg(rot: np.ndarray) -> tuple[float, float, float]:
    """!Intrinsic XYZ euler angles in degrees (roll, pitch, yaw)."""
    sy = math.sqrt(float(rot[0, 0] * rot[0, 0] + rot[1, 0] * rot[1, 0]))
    if sy > 1e-6:
        roll = math.atan2(float(rot[2, 1]), float(rot[2, 2]))
        pitch = math.atan2(float(-rot[2, 0]), sy)
        yaw = math.atan2(float(rot[1, 0]), float(rot[0, 0]))
    else:
        roll = math.atan2(float(-rot[1, 2]), float(rot[1, 1]))
        pitch = math.atan2(float(-rot[2, 0]), sy)
        yaw = 0.0
    return (
        math.degrees(roll),
        math.degrees(pitch),
        math.degrees(yaw),
    )


def pose_matrix_to_euler_translation(
    mat: np.ndarray,
) -> tuple[list[float], list[float]]:
    """!Convert a 4×4 pose matrix to (translation_xyz, euler_xyz_deg)."""
    translation = [float(mat[0, 3]), float(mat[1, 3]), float(mat[2, 3])]
    scale = float(np.cbrt(abs(np.linalg.det(mat[:3, :3]))))
    rot = mat[:3, :3] / scale if scale > 1e-9 else mat[:3, :3]
    roll, pitch, yaw = _euler_xyz_deg(rot)
    return translation, [roll, pitch, yaw]


def estimate_map_T_model(
    slam_poses: list[np.ndarray],
    model_poses: list[np.ndarray],
) -> np.ndarray:
    """!Estimate map←model transform from paired camera-to-world poses.

    Rotation is averaged from per-frame ``slam @ inv(model)`` (uses full
    orientation, not just camera centers).  Uniform scale is fit with that
    rotation fixed; translation closes the centroid gap.
    """
    if len(slam_poses) != len(model_poses):
        raise ValueError(
            f"Pose count mismatch: {len(slam_poses)} SLAM vs {len(model_poses)} model",
        )
    if len(slam_poses) < 2:
        raise ValueError("Need at least 2 pose pairs for alignment")

    rels = [slam @ np.linalg.inv(model) for slam, model in zip(slam_poses, model_poses)]
    rot = _average_rotation(rels)

    src = np.stack([p[:3, 3] for p in model_poses], axis=0)
    dst = np.stack([p[:3, 3] for p in slam_poses], axis=0)
    scale = _estimate_uniform_scale(src, dst, rot)
    if abs(scale - 1.0) <= _RIGID_SCALE_EPS:
        scale = 1.0

    trans = dst.mean(axis=0) - scale * rot @ src.mean(axis=0)

    map_T_model = np.eye(4, dtype=np.float64)
    map_T_model[:3, :3] = scale * rot
    map_T_model[:3, 3] = trans
    return map_T_model


def alignment_summary(map_T_model: np.ndarray) -> dict[str, float]:
    """!Return scale, rotation angle, and euler angles for logging."""
    rot_scaled = map_T_model[:3, :3]
    svals = np.linalg.svd(rot_scaled, compute_uv=False)
    scale = float(np.mean(svals)) if len(svals) else 1.0
    rot_unit = rot_scaled / scale if scale > 1e-9 else rot_scaled
    roll, pitch, yaw = _euler_xyz_deg(rot_unit)
    return {
        "scale": scale,
        "rotation_deg": rotation_angle_deg(rot_unit),
        "roll_deg": roll,
        "pitch_deg": pitch,
        "yaw_deg": yaw,
    }


def model_pose_from_service(entry: dict[str, Any]) -> np.ndarray:
    """!Build a 4×4 pose from a mapping-service camera_poses entry."""
    return location_to_matrix(
        {
            "translation": entry["translation"],
            "rotation": entry["rotation"],
            "scale": [1.0, 1.0, 1.0],
        }
    )


def transform_glb(glb_path_in: str, glb_path_out: str, map_T_model: np.ndarray) -> None:
    """!Apply *map_T_model* to every geometry in a GLB and write *glb_path_out*."""
    loaded = trimesh.load(glb_path_in, force="scene")
    if isinstance(loaded, trimesh.Trimesh):
        scene = trimesh.Scene([loaded])
    else:
        scene = loaded
    scene.apply_transform(map_T_model.astype(np.float64))
    scene.export(glb_path_out)
