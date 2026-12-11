# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Reusable Open3D triangle-mesh post-processing.

Lifted from Scenescape's ``scene_common/mesh_util.py`` (the cleanup + Taubin
sharpening block inside ``extractMeshFromPointCloud``) and factored into a
standalone helper so Poisson export and other mesh writers share one
implementation.  Intended to be contributed back to Scenescape as a shared
``cleanAndSmoothMesh`` helper — it depends only on numpy/open3d/logging and
takes/returns a legacy ``o3d.geometry.TriangleMesh``, so the only change needed
upstream is the function name and swapping ``logging`` for ``scene_common.log``.
"""

import logging

import numpy as np
import open3d as o3d

log = logging.getLogger(__name__)

# Taubin defaults match Scenescape's extractMeshFromPointCloud so the two
# pipelines produce visually consistent surfaces.
TAUBIN_LAMBDA = 0.5
TAUBIN_MU = -0.53


def clean_and_smooth_mesh(
    mesh: o3d.geometry.TriangleMesh,
    smooth_iterations: int = 5,
    taubin_lambda: float = TAUBIN_LAMBDA,
    taubin_mu: float = TAUBIN_MU,
    min_cluster_frac: float = 0.0,
    min_cluster_triangles: int = 0,
) -> o3d.geometry.TriangleMesh:
    """!Clean manifold artifacts and Taubin-smooth a triangle mesh.

    @param mesh                   Legacy Open3D TriangleMesh (modified/returned).
    @param smooth_iterations      Taubin smoothing passes (0 disables smoothing).
    @param taubin_lambda          Taubin shrink factor.
    @param taubin_mu              Taubin inflate factor (negative; counters shrink).
    @param min_cluster_frac       Drop connected components smaller than this
                                  fraction of total triangles (0 disables).
    @param min_cluster_triangles  Absolute floor for the cluster-size threshold.
    @return                       The cleaned, smoothed mesh with vertex normals.

    Taubin smoothing is used instead of plain Laplacian because the alternating
    lambda/mu passes remove high-frequency sensor noise without the volume
    shrinkage Laplacian causes.
    """
    if mesh is None or not mesh.has_triangles():
        return mesh

    mesh.remove_degenerate_triangles()
    mesh.remove_duplicated_triangles()
    mesh.remove_duplicated_vertices()
    mesh.remove_non_manifold_edges()

    # Drop small disconnected speckle clusters (flying-pixel / outlier artifacts).
    if min_cluster_frac > 0.0 or min_cluster_triangles > 0:
        try:
            labels, counts, _ = mesh.cluster_connected_triangles()
            labels = np.asarray(labels)
            counts = np.asarray(counts)
            if len(counts):
                threshold = max(min_cluster_triangles, int(min_cluster_frac * counts.sum()))
                keep = counts >= max(1, threshold)
                drop = np.where(~keep[labels])[0]
                if len(drop):
                    mesh.remove_triangles_by_index(drop.tolist())
                    mesh.remove_unreferenced_vertices()
        except Exception as exc:
            log.debug("mesh cluster cleanup skipped: %s", exc)

    if smooth_iterations and smooth_iterations > 0:
        mesh = mesh.filter_smooth_taubin(
            number_of_iterations=int(smooth_iterations),
            lambda_filter=taubin_lambda,
            mu=taubin_mu,
            filter_scope=o3d.geometry.FilterScope.All,
        )

    mesh.compute_vertex_normals()
    return mesh


def _unit(vec: np.ndarray | None) -> np.ndarray | None:
    if vec is None:
        return None
    arr = np.asarray(vec, dtype=np.float64).reshape(3)
    n = float(np.linalg.norm(arr))
    if n < 1e-9:
        return None
    return arr / n


def _below_local_ceiling(
    verts: np.ndarray,
    pts: np.ndarray,
    up: np.ndarray,
    *,
    margin: float,
    cell: float,
    height_quantile: float = 0.995,
) -> np.ndarray:
    """!True where a vertex is not above nearby mapped points along *up*."""
    a = np.array([1.0, 0.0, 0.0]) if abs(float(up[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
    t1 = np.cross(up, a)
    n1 = float(np.linalg.norm(t1))
    if n1 < 1e-9:
        return np.ones(len(verts), dtype=bool)
    t1 = t1 / n1
    t2 = np.cross(up, t1)
    basis = np.stack([t1, t2], axis=1)
    uv_p = pts @ basis
    h_p = pts @ up
    origin = uv_p.min(axis=0)
    ij = np.floor((uv_p - origin) / cell).astype(np.int32)
    ceiling: dict[tuple[int, int], float] = {}
    for (i, j), h in zip(ij, h_p):
        key = (int(i), int(j))
        prev = ceiling.get(key)
        if prev is None or h > prev:
            ceiling[key] = float(h)
    dilated = dict(ceiling)
    for (i, j), h in ceiling.items():
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                key = (i + di, j + dj)
                if h > dilated.get(key, -1e9):
                    dilated[key] = h
    global_cap = float(np.quantile(h_p, height_quantile)) + float(margin)
    uv_v = verts @ basis
    h_v = verts @ up
    ij_v = np.floor((uv_v - origin) / cell).astype(np.int32)
    keep = np.ones(len(verts), dtype=bool)
    for k, (i, j) in enumerate(ij_v):
        local = dilated.get((int(i), int(j)))
        if local is None:
            # Sparse floor / gaps: do not drop just because this cell has no points.
            # Euclidean distance crop is what removes true empty-space ballooning.
            continue
        keep[k] = float(h_v[k]) <= min(local + float(margin), global_cap) + 1e-6
    return keep


def crop_mesh_to_points(
    mesh: o3d.geometry.TriangleMesh,
    points: np.ndarray,
    *,
    max_vertex_distance: float = 0.30,
    preferred_up: np.ndarray | None = None,
    height_margin: float = 0.12,
    ceiling_cell: float = 0.12,
) -> o3d.geometry.TriangleMesh:
    """!Drop mesh vertices that balloon past the observed point cloud.

    Poisson fits a closed implicit surface that continues into empty space,
    especially above a scan with little ceiling coverage.  Vertices farther
    than *max_vertex_distance* from any mapped point, or above the local
    mapped-point ceiling along *preferred_up*, are removed.
    """
    if mesh is None or not mesh.has_triangles():
        return mesh
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] == 0 or pts.shape[1] < 3:
        return mesh
    verts = np.asarray(mesh.vertices)
    if len(verts) == 0:
        return mesh

    keep = np.ones(len(verts), dtype=bool)
    dist_lim = float(max_vertex_distance)
    n_dist = 0
    if dist_lim > 0.0:
        mesh_pcd = o3d.geometry.PointCloud()
        mesh_pcd.points = o3d.utility.Vector3dVector(verts[:, :3])
        cloud = o3d.geometry.PointCloud()
        cloud.points = o3d.utility.Vector3dVector(pts[:, :3])
        dists = np.asarray(mesh_pcd.compute_point_cloud_distance(cloud))
        dist_keep = dists <= dist_lim
        n_dist = int(np.count_nonzero(~dist_keep))
        keep &= dist_keep

    up = _unit(preferred_up)
    if up is None:
        up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    height_keep = _below_local_ceiling(
        verts[:, :3],
        pts[:, :3],
        up,
        margin=float(height_margin),
        cell=max(0.05, float(ceiling_cell)),
    )
    n_height = int(np.count_nonzero(keep & ~height_keep))
    keep &= height_keep

    if not np.any(keep):
        log.warning("crop_mesh_to_points: all vertices outside cloud bounds")
        return mesh
    dropped = int(np.count_nonzero(~keep))
    if dropped == 0:
        return mesh
    mesh = mesh.select_by_index(np.where(keep)[0])
    mesh.remove_unreferenced_vertices()
    mesh.remove_degenerate_triangles()
    mesh.compute_vertex_normals()
    log.info(
        "crop_mesh_to_points: dropped %d vertices (distance=%d height=%d)",
        dropped,
        n_dist,
        n_height,
    )
    return mesh


def fill_mesh_holes(
    mesh: o3d.geometry.TriangleMesh,
    hole_radius: float = 2.0,
) -> o3d.geometry.TriangleMesh:
    """!Triangulate holes whose radius is at most *hole_radius* metres.

    Open3D's ``fill_holes`` treats *hole_radius* as the maximum hole radius
    (so 0.25 m fills openings smaller than about 50 cm across).
    """
    if mesh is None or not mesh.has_triangles() or hole_radius <= 0.0:
        return mesh
    before = len(mesh.triangles)
    try:
        tmesh = o3d.t.geometry.TriangleMesh.from_legacy(mesh)
        filled = tmesh.fill_holes(float(hole_radius))
        out = filled.to_legacy()
    except Exception as exc:
        log.debug("fill_mesh_holes skipped: %s", exc)
        return mesh
    if not out.has_triangles():
        return mesh
    added = len(out.triangles) - before
    if added > 0:
        log.info("fill_mesh_holes: added %d triangles (radius=%.2fm)", added, hole_radius)
        out.remove_degenerate_triangles()
        out.remove_duplicated_triangles()
        out.remove_unreferenced_vertices()
        out.compute_vertex_normals()
        return out
    return mesh
