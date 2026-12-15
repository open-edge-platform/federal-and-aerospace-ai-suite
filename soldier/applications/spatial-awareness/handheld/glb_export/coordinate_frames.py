# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""!Coordinate-frame helpers for map GLB export and Scenescape upload.

Handheld SLAM meshes are authored in REP-103 map frame (z-up).  Floor
alignment (OBB floor detection, same idea as Scenescape ``alignMeshToXYPlane``)
runs at **save** time so ``baseline.glb``, the local viewer, SLAM ingest, and
Scenescape upload share one leveled frame.

Scenescape's final scene frame is **z-up** (floor on XY).  Meshes from the
mapping ``generateMesh`` flow are stored z-up with ``rotation_x = 0``.  Direct
GLB uploads default to ``autoAlignSceneMap()`` (+90° X, assuming y-up glTF).
Handheld uploads z-up ``baseline.glb`` as-is, then sets ``mesh_rotation`` to
zero so the manager does not apply the y-up → z-up swap twice.
"""

from __future__ import annotations

import logging
import os
import shutil

import numpy as np

log = logging.getLogger(__name__)


def _trimesh():
    """!Lazy-import trimesh so pure math helpers load without the mesh stack."""
    import trimesh

    return trimesh


def transform_points(pts: np.ndarray, mat: np.ndarray) -> np.ndarray:
    """!Apply 4×4 *mat* to N×3 row-major points."""
    if len(pts) == 0:
        return pts
    rot = mat[:3, :3]
    trans = mat[:3, 3]
    return (pts @ rot.T) + trans


def transform_pose(pose: np.ndarray, mat: np.ndarray) -> np.ndarray:
    """!Left-multiply a 4×4 pose by *mat*."""
    return mat @ pose


def _load_trimesh_scene(glb_path: str):
    tm = _trimesh()
    loaded = tm.load(glb_path, force="scene")
    if isinstance(loaded, tm.Trimesh):
        return tm.Scene([loaded])
    return loaded


def _largest_bottom_face_normal(mesh) -> np.ndarray:
    """!OBB face normal for the largest floor-ish face (Scenescape mapping parity)."""
    to_origin, extents = _trimesh().bounds.oriented_bounds(mesh)
    from_origin = np.linalg.inv(to_origin)
    rot = from_origin[:3, :3]
    center = from_origin[:3, 3]

    face_areas = [
        extents[1] * extents[2],
        extents[0] * extents[2],
        extents[0] * extents[1],
    ]

    faces: list[dict] = []
    for axis_idx in range(3):
        normal = rot[:, axis_idx]
        for direction in (-1, 1):
            face_center = center + direction * (extents[axis_idx] / 2.0) * normal
            faces.append(
                {
                    "normal": normal * direction,
                    "area": face_areas[axis_idx],
                    "z_position": face_center[2],
                }
            )

    faces.sort(key=lambda f: (-f["area"], f["z_position"]))
    normal = np.asarray(faces[0]["normal"], dtype=np.float64)
    normal /= np.linalg.norm(normal)
    if normal[2] < 0.0:
        normal = -normal
    return normal


def rotation_align_normal_to_z(normal: np.ndarray) -> np.ndarray:
    """!3×3 rotation mapping *normal* to +Z."""
    z_axis = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    n = normal / np.linalg.norm(normal)
    axis = np.cross(n, z_axis)
    axis_norm = float(np.linalg.norm(axis))
    if axis_norm > 1e-6:
        axis /= axis_norm
        angle = float(np.arccos(np.clip(float(np.dot(n, z_axis)), -1.0, 1.0)))
        k = np.array(
            [
                [0.0, -axis[2], axis[1]],
                [axis[2], 0.0, -axis[0]],
                [-axis[1], axis[0], 0.0],
            ],
            dtype=np.float64,
        )
        return np.eye(3, dtype=np.float64) + np.sin(angle) * k + (1.0 - np.cos(angle)) * (k @ k)
    if n[2] > 0.0:
        return np.eye(3, dtype=np.float64)
    return np.diag([1.0, 1.0, -1.0]).astype(np.float64)


def align_matrix_from_up_normal(up_normal: np.ndarray, *, source: str = "floor") -> np.ndarray:
    """!4×4 rotation that maps *up_normal* onto map +Z."""
    normal = np.asarray(up_normal, dtype=np.float64).reshape(3)
    n = float(np.linalg.norm(normal))
    if n < 1e-9:
        return np.eye(4, dtype=np.float64)
    normal /= n
    if normal[2] < 0.0:
        normal = -normal
    rot = rotation_align_normal_to_z(normal)
    mat = np.eye(4, dtype=np.float64)
    mat[:3, :3] = rot
    log.info(
        "%s align: normal=(%.3f, %.3f, %.3f)",
        source,
        normal[0],
        normal[1],
        normal[2],
    )
    return mat


def floor_align_matrix(mesh) -> np.ndarray:
    """!4×4 rotation that levels the mesh dominant floor face onto the map XY plane."""
    return align_matrix_from_up_normal(_largest_bottom_face_normal(mesh), source="OBB floor")


def floor_align_step_for_glb(glb_path: str) -> np.ndarray:
    """!Return floor-align 4×4 for *glb_path* without modifying the file."""
    scene = _load_trimesh_scene(glb_path)
    merged = scene.dump(concatenate=True)
    if not isinstance(merged, _trimesh().Trimesh) or merged.vertices.shape[0] < 3:
        return np.eye(4, dtype=np.float64)
    return floor_align_matrix(merged)


def floor_align_step_for_up_normal(up_normal: np.ndarray) -> np.ndarray:
    """!Return gravity/OBB up-vector align 4×4 without modifying geometry."""
    return align_matrix_from_up_normal(up_normal, source="IMU gravity")


def map_from_scene_matrix(T_scene_map: np.ndarray | None) -> np.ndarray:
    """!Inverse of ``T_scene_map``: scene-frame points back into the local map frame."""
    mat = np.asarray(
        np.eye(4) if T_scene_map is None else T_scene_map,
        dtype=np.float64,
    ).reshape(4, 4)
    if np.allclose(mat, np.eye(4), atol=1e-9):
        return np.eye(4, dtype=np.float64)
    return np.linalg.inv(mat)


def scene_glb_into_map_frame(
    glb_path_in: str,
    glb_path_out: str,
    T_scene_map: np.ndarray | None = None,
) -> None:
    """!Rewrite a scene-frame GLB into this device's map frame.

    The viewer applies ``T_scene_map`` to local geometry. A downloaded scene mesh
    is already in that frame, so it is stored as ``inv(T_scene_map)`` and lines
    up with the local map when the viewer transform is applied again.
    """
    mat = map_from_scene_matrix(T_scene_map)
    if np.allclose(mat, np.eye(4), atol=1e-9):
        if os.path.abspath(glb_path_in) != os.path.abspath(glb_path_out):
            shutil.copy2(glb_path_in, glb_path_out)
        return
    from handheld.map_manager.mesh_align import transform_glb

    transform_glb(glb_path_in, glb_path_out, mat)


def stage_glb_for_scenescape_upload(
    glb_path_in: str,
    glb_path_out: str,
    map_frame_align: np.ndarray | None = None,
) -> None:
    """!Write display-frame GLB for REST upload (applies *map_frame_align* when set)."""
    mat = np.asarray(
        map_frame_align if map_frame_align is not None else np.eye(4), dtype=np.float64
    )
    if np.allclose(mat, np.eye(4), atol=1e-9):
        shutil.copy2(glb_path_in, glb_path_out)
        return
    from handheld.map_manager.mesh_align import transform_glb

    transform_glb(glb_path_in, glb_path_out, mat.reshape(4, 4))


def z_up_scene_placement(glb_path: str) -> dict[str, list[float]]:
    """!Manager scene metadata for z-up GLB (parity with generateMesh / rotation_x=0).

    ``autoAlignSceneMap()`` sets ``rotation_x=90`` assuming a y-up upload.  Handheld
    meshes are already z-up and in world coordinates, so both rotation and
    translation are identity — no centering offset is applied.
    """
    return {
        "mesh_rotation": [0.0, 0.0, 0.0],
        "mesh_translation": [0.0, 0.0, 0.0],
        "mesh_scale": [1.0, 1.0, 1.0],
    }
