# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""!
@file glb_export.py
@brief Exports the RTAB-Map point cloud to a GLB file that passes Scenescape validation.

GLB writing uses trimesh — the same library used by Scenescape's own
scene_common/mesh_util.py — so the output passes Scenescape's Open3D-based
validator (requires non-empty meshes with a non-None shader).
"""

from __future__ import annotations

import logging

import numpy as np
import open3d as o3d
import trimesh

log = logging.getLogger(__name__)

_FLOOR_NORMAL_Z_MIN = 0.7
_FLOOR_BAND_M = 0.15


def _has_varied_colors(colors: np.ndarray | None) -> bool:
    if colors is None or len(colors) == 0:
        return False
    arr = np.asarray(colors)
    if arr.ndim != 2 or arr.shape[1] < 3:
        return False
    return bool((np.ptp(arr[:, :3], axis=0) > 0).any())


def _flip_triangle_winding(mesh: o3d.geometry.TriangleMesh) -> None:
    triangles = np.asarray(mesh.triangles)
    if len(triangles) == 0:
        return
    mesh.triangles = o3d.utility.Vector3iVector(triangles[:, [0, 2, 1]])


def _preferred_up_unit(preferred_up: np.ndarray | None) -> np.ndarray | None:
    if preferred_up is None:
        return None
    up = np.asarray(preferred_up, dtype=np.float64).reshape(3)
    n = float(np.linalg.norm(up))
    if n < 1e-9:
        return None
    return up / n


def _repair_export_winding_with_up(
    mesh: o3d.geometry.TriangleMesh,
    preferred_up: np.ndarray | None,
) -> o3d.geometry.TriangleMesh:
    """!Repair winding using a preferred map-frame up vector when available."""
    if mesh is None or not mesh.has_triangles():
        return mesh

    try:
        mesh.orient_triangles()
    except Exception as exc:
        log.debug("mesh triangle orientation skipped: %s", exc)

    mesh.compute_triangle_normals()
    vertices = np.asarray(mesh.vertices)
    triangles = np.asarray(mesh.triangles)
    if len(vertices) == 0 or len(triangles) == 0:
        mesh.compute_vertex_normals()
        return mesh

    up = _preferred_up_unit(preferred_up)
    triangle_normals = np.asarray(mesh.triangle_normals)
    triangle_centers = vertices[triangles].mean(axis=1)
    if up is None:
        z_min = float(triangle_centers[:, 2].min())
        floor_band = (triangle_centers[:, 2] <= z_min + _FLOOR_BAND_M) & (
            np.abs(triangle_normals[:, 2]) >= _FLOOR_NORMAL_Z_MIN
        )
        band_sign = triangle_normals[:, 2]
    else:
        height = triangle_centers @ up
        normal_dot_up = triangle_normals @ up
        h_min = float(height.min())
        floor_band = (height <= h_min + _FLOOR_BAND_M) & (
            np.abs(normal_dot_up) >= _FLOOR_NORMAL_Z_MIN
        )
        band_sign = normal_dot_up
    if floor_band.any():
        down_frac = float((band_sign[floor_band] < 0).mean())
        if down_frac > 0.75:
            _flip_triangle_winding(mesh)
            mesh.compute_triangle_normals()

    mesh.compute_vertex_normals()
    return mesh


def cloud_to_glb(
    pcd: o3d.geometry.PointCloud,
    path: str,
    voxel_size: float = 0.05,
    *,
    poisson_depth: int = 8,
    density_trim_quantile: float = 0.02,
    sor_neighbors: int = 20,
    sor_std_ratio: float = 2.0,
    normal_radius: float = 0.1,
    normal_max_nn: int = 30,
    preferred_up: np.ndarray | None = None,
    max_vertex_distance: float | None = None,
    height_margin: float = 0.12,
    color_pcd: o3d.geometry.PointCloud | None = None,
    hole_fill_radius: float = 0.25,
) -> bool:
    """!Convert an Open3D PointCloud to a GLB via Poisson reconstruction + trimesh.

    Uses the same pipeline as Scenescape's extractMeshFromPointCloud so the
    output passes Scenescape's GLB validator.

    @param pcd         Source point cloud (with optional colours).
    @param path        Destination .glb file path.
    @param voxel_size  Voxel downsampling size in metres (0 = no downsampling).
    @return            True on success.
    """
    if not pcd.has_points():
        log.warning("cloud_to_glb: empty point cloud")
        return False

    work = o3d.geometry.PointCloud(pcd)
    if voxel_size > 0:
        work = work.voxel_down_sample(voxel_size)

    work, _ = work.remove_statistical_outlier(
        nb_neighbors=max(1, int(sor_neighbors)),
        std_ratio=float(sor_std_ratio),
    )
    work.estimate_normals(
        search_param=o3d.geometry.KDTreeSearchParamHybrid(
            radius=float(normal_radius),
            max_nn=max(8, int(normal_max_nn)),
        )
    )
    # k=10 leaves large floors inconsistent; Poisson then omits whole patches.
    work.orient_normals_consistent_tangent_plane(30)
    # Indoor scans: point normals toward the occupied volume so floor (+up) and
    # ceiling (−up) agree with walls instead of cancelling at the ground plane.
    centroid = np.asarray(work.points).mean(axis=0)
    work.orient_normals_towards_camera_location(centroid)

    mesh, densities = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(
        work,
        depth=max(6, int(poisson_depth)),
        linear_fit=True,
    )
    densities = np.asarray(densities)
    # Trim the lowest-density Poisson vertices (the extrapolated hull).
    q = min(0.2, max(0.0, float(density_trim_quantile)))
    keep = densities > np.quantile(densities, q)
    mesh = mesh.select_by_index(np.where(keep)[0])
    # Shared manifold cleanup + Taubin smoothing.
    # Imported lazily to avoid a glb_export <-> map_manager import cycle.
    from handheld.map_manager.mesh_util import (
        clean_and_smooth_mesh,
        crop_mesh_to_points,
        fill_mesh_holes,
    )

    mesh = clean_and_smooth_mesh(mesh)
    crop_dist = (
        float(max_vertex_distance)
        if max_vertex_distance is not None
        else max(0.12, 4.0 * float(voxel_size or 0.01))
    )
    # Crop to the original mapped cloud, not the SOR-thinned working copy —
    # statistical outlier removal preferentially thins sparse floor returns.
    crop_pts = np.asarray(pcd.points)
    mesh = crop_mesh_to_points(
        mesh,
        crop_pts,
        max_vertex_distance=crop_dist,
        preferred_up=preferred_up,
        height_margin=float(height_margin),
    )
    if not mesh.has_triangles():
        log.warning("cloud_to_glb: mesh empty after cropping to mapped points")
        return False
    mesh = fill_mesh_holes(mesh, hole_radius=float(hole_fill_radius))
    # Distance crop would delete the new fill vertices (they sit in empty space).
    # Re-apply only the height cap so a fill cannot balloon above mapped points.
    mesh = crop_mesh_to_points(
        mesh,
        crop_pts,
        max_vertex_distance=0.0,
        preferred_up=preferred_up,
        height_margin=float(height_margin),
    )
    if not mesh.has_triangles():
        log.warning("cloud_to_glb: mesh empty after hole fill")
        return False
    mesh = _repair_export_winding_with_up(mesh, preferred_up)

    paint = None
    if color_pcd is not None and color_pcd.has_points() and color_pcd.has_colors():
        paint = color_pcd
    elif work.has_colors():
        paint = work
    if paint is not None:
        pcd_tree = o3d.geometry.KDTreeFlann(paint)
        pcd_colors = np.asarray(paint.colors)
        mesh.vertex_colors = o3d.utility.Vector3dVector(
            [pcd_colors[pcd_tree.search_knn_vector_3d(v, 1)[1][0]] for v in mesh.vertices]
        )
        vertex_colors = (np.asarray(mesh.vertex_colors) * 255).astype(np.uint8)
        if not _has_varied_colors(vertex_colors):
            log.warning(
                "cloud_to_glb: source cloud colors are uniform; exported mesh will appear "
                "untextured"
            )
            vertex_colors = None
    else:
        vertex_colors = None

    vertex_normals = np.asarray(mesh.vertex_normals)

    tri = trimesh.Trimesh(
        vertices=np.asarray(mesh.vertices),
        faces=np.asarray(mesh.triangles),
        vertex_normals=vertex_normals,
        vertex_colors=vertex_colors,
        process=False,
    )
    tri.metadata["name"] = "mesh_0"
    tri.export(path)
    log.info("GLB written: %s  (%d triangles)", path, len(tri.faces))
    return True
