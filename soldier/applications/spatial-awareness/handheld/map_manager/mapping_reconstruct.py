# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Upload a captured session to the mapping service and install the GLB."""

from __future__ import annotations

import base64
import json
import logging
import os
import tempfile
from pathlib import Path

import numpy as np

from handheld.map_manager.mapping_client import MappingClient, cull_manifest_frames
from handheld.map_manager.mapping_config import load_mapping_config, upload_culling_options
from handheld.map_manager.mesh_align import (
    alignment_summary,
    estimate_map_T_model,
    location_to_matrix,
    model_pose_from_service,
    pose_matrix_to_euler_translation,
    transform_glb,
)
from handheld.map_manager.session_recorder import latest_completed_session
from handheld.tls_util import ca_cert_path, skip_tls_verify

log = logging.getLogger(__name__)


def _build_client(cfg: dict) -> MappingClient:
    if skip_tls_verify(cfg):
        ca: str | bool = False
    else:
        ca = ca_cert_path(cfg) or True
    timeout = float(cfg.get("timeout_s") or cfg.get("timeout") or 900)
    return MappingClient(cfg["url"], ca_cert=ca, timeout_s=timeout)


def reconstruct_latest_session_with_snapshots(
    map_manager,
    *,
    external_snapshots: dict[str, str] | None = None,
    progress_callback=None,
) -> tuple[bool, str]:
    """!Upload the newest keyframe session, optionally including fixed-camera snapshots."""
    session_dir = latest_completed_session()
    if session_dir is None:
        return False, "No captured session — scan with SLAM running first"

    cfg = load_mapping_config()
    if cfg is None:
        return False, (
            'Mapping service not configured — add mapping.json with {"url": "https://host:8444/v1"}'
        )

    client = _build_client(cfg)
    try:
        client.health()
    except Exception as exc:
        return False, f"Mapping service unreachable: {exc}"

    try:
        if external_snapshots:
            payload = {
                camera_id: {"image_b64": image_b64}
                for camera_id, image_b64 in external_snapshots.items()
            }
            result = client.reconstruct_with_external_cameras(
                Path(session_dir), payload, progress_callback=progress_callback
            )
        else:
            result = client.reconstruct_session(
                Path(session_dir), progress_callback=progress_callback
            )
    except Exception as exc:
        log.exception("Reconstruction failed")
        return False, str(exc)

    glb_b64 = result.get("glb_data")
    if not glb_b64:
        return False, "Mapping service returned no GLB data"

    fd, glb_path = tempfile.mkstemp(suffix=".glb", prefix="handheld_recon_")
    os.close(fd)
    fd_aligned, glb_aligned = tempfile.mkstemp(suffix=".glb", prefix="handheld_recon_aligned_")
    os.close(fd_aligned)
    install_path = glb_path
    try:
        with open(glb_path, "wb") as fh:
            fh.write(base64.b64decode(glb_b64))

        install_path = _maybe_align_reconstructed_glb(
            glb_path,
            glb_aligned,
            session_dir,
            result,
            cfg,
        )

        ok, msg = map_manager.install_reconstructed_glb(
            install_path,
            session_id=session_dir.name,
        )

        # Report how many handheld image/pose pairs were used after culling/striding.
        culled_frames = result.get("_culled_frames")
        if not culled_frames:
            try:
                manifest_path = Path(session_dir) / "manifest.json"
                with open(manifest_path, encoding="utf-8") as fh:
                    manifest = json.load(fh)
                culled_frames = cull_manifest_frames(manifest, upload_culling_options(cfg))
            except Exception:
                culled_frames = []
        pair_count = min(len(culled_frames), len(result.get("camera_poses") or []))

        model = result.get("model", "unknown")
        elapsed = result.get("processing_time")
        extra = f" ({model}"
        if elapsed is not None:
            extra += f", {elapsed:.1f}s"
        if external_snapshots:
            extra += f", {len(external_snapshots)} scene cameras"
        if pair_count > 0:
            extra += f", {pair_count} image/pose pairs"
        extra += ")"
        return ok, msg + extra
    finally:
        for path in (glb_path, glb_aligned):
            try:
                os.remove(path)
            except OSError:
                pass


def _log_alignment_diagnostics(slam_poses, model_poses, model_entries) -> None:
    """!Emit detailed pose diagnostics to verify MapAnything pose convention.

    Analyzes whether MapAnything camera_poses are camera→world or world→camera,
    and whether the axis convention matches the SLAM optical frame.  The key
    signal is comparing the frame 0→1 displacement direction in both frames:
    if they are inconsistent, there is a convention/direction mismatch and the
    averaging-based rotation estimate in estimate_map_T_model is invalid.
    """
    count = min(len(slam_poses), len(model_poses))
    if count < 2:
        log.info("Alignment diag: <2 pose pairs (%d) — cannot analyze", count)
        return

    def _fmt(vec) -> list:
        return [round(float(v), 4) for v in vec]

    # Frame 0 and 1 absolute positions
    s0 = slam_poses[0][:3, 3]
    s1 = slam_poses[1][:3, 3]
    m0 = model_poses[0][:3, 3]
    m1 = model_poses[1][:3, 3]

    log.info("=== ALIGNMENT DIAGNOSTICS (%d pose pairs) ===", count)
    log.info("SLAM  frame0 pos=%s frame1 pos=%s", _fmt(s0), _fmt(s1))
    log.info("MODEL frame0 pos=%s frame1 pos=%s", _fmt(m0), _fmt(m1))

    # Raw model entry (as returned by MapAnything) for reference
    if model_entries:
        e0 = model_entries[0]
        log.info(
            "MODEL raw entry0: translation=%s rotation=%s",
            e0.get("translation"),
            e0.get("rotation"),
        )

    # Frame 0→1 displacement vectors (direction + magnitude)
    s_disp = s1 - s0
    m_disp = m1 - m0
    s_norm = float(np.linalg.norm(s_disp))
    m_norm = float(np.linalg.norm(m_disp))
    log.info(
        "0→1 displacement: SLAM=%s |%.4f| MODEL=%s |%.4f|",
        _fmt(s_disp),
        s_norm,
        _fmt(m_disp),
        m_norm,
    )
    if s_norm > 1e-6 and m_norm > 1e-6:
        scale_ratio = s_norm / m_norm
        cos_angle = float(np.dot(s_disp, m_disp) / (s_norm * m_norm))
        cos_angle = max(-1.0, min(1.0, cos_angle))
        log.info(
            "0→1 scale ratio (SLAM/MODEL)=%.4f, direction cos=%.4f (1=aligned, -1=opposite)",
            scale_ratio,
            cos_angle,
        )

    # Per-frame relative rotation slam @ inv(model) — should be approximately
    # constant across frames if model and SLAM poses differ by a single rigid
    # frame transform.
    rel_angles = []
    for i in range(count):
        rel = slam_poses[i] @ np.linalg.inv(model_poses[i])
        r = rel[:3, :3]
        cos = (float(np.trace(r)) - 1.0) * 0.5
        cos = max(-1.0, min(1.0, cos))
        rel_angles.append(float(np.degrees(np.arccos(cos))))
    sample = [round(a, 1) for a in rel_angles[: min(8, len(rel_angles))]]
    rel_range = max(rel_angles) - min(rel_angles)
    log.info("Per-frame rel-rotation angle(°) sample: %s", sample)
    if rel_range <= 5.0:
        log.info(
            "Rel-rotation angle spread: min=%.1f° max=%.1f° range=%.1f° "
            "(good: near-rigid frame offset)",
            min(rel_angles),
            max(rel_angles),
            rel_range,
        )
    else:
        log.info(
            "Rel-rotation angle spread: min=%.1f° max=%.1f° range=%.1f° "
            "(high: possible convention mix or poor pose consistency)",
            min(rel_angles),
            max(rel_angles),
            rel_range,
        )

    def _fit_similarity_residual(
        src_pts: np.ndarray, dst_pts: np.ndarray
    ) -> tuple[float, float, float]:
        """Return (scale, mean_err_m, max_err_m) for best-fit similarity src→dst."""
        src_mu = src_pts.mean(axis=0)
        dst_mu = dst_pts.mean(axis=0)
        src_c = src_pts - src_mu
        dst_c = dst_pts - dst_mu
        h = src_c.T @ dst_c
        u, svals, vt = np.linalg.svd(h)
        rot = vt.T @ u.T
        if np.linalg.det(rot) < 0.0:
            vt[-1, :] *= -1.0
            rot = vt.T @ u.T
        denom = float(np.sum(src_c * src_c))
        scale = float(np.sum(svals) / denom) if denom > 1e-12 else 1.0
        trans = dst_mu - scale * (rot @ src_mu)
        pred = (scale * (rot @ src_pts.T)).T + trans
        errs = np.linalg.norm(pred - dst_pts, axis=1)
        return scale, float(np.mean(errs)), float(np.max(errs))

    slam_centers = np.stack([p[:3, 3] for p in slam_poses[:count]], axis=0)
    model_centers = np.stack([p[:3, 3] for p in model_poses[:count]], axis=0)
    d_scale, d_mean_err, d_max_err = _fit_similarity_residual(model_centers, slam_centers)
    log.info(
        "Direct model→SLAM similarity fit: scale=%.4f mean_err=%.4fm max_err=%.4fm",
        d_scale,
        d_mean_err,
        d_max_err,
    )

    # Also test the INVERTED hypothesis: if MapAnything poses are world→camera,
    # the camera→world would be inv(model).  Check if that makes rel constant.
    inv_rel_angles = []
    model_inv_centers = []
    for i in range(count):
        m_inv = np.linalg.inv(model_poses[i])  # treat model as world→cam ⇒ cam→world
        model_inv_centers.append(m_inv[:3, 3])
        rel = slam_poses[i] @ np.linalg.inv(m_inv)
        r = rel[:3, :3]
        cos = (float(np.trace(r)) - 1.0) * 0.5
        cos = max(-1.0, min(1.0, cos))
        inv_rel_angles.append(float(np.degrees(np.arccos(cos))))
    inv_range = max(inv_rel_angles) - min(inv_rel_angles)
    i_scale, i_mean_err, i_max_err = _fit_similarity_residual(
        np.stack(model_inv_centers, axis=0),
        slam_centers,
    )
    log.info(
        "Inverted model hypothesis: rel-rotation range=%.1f°; similarity fit "
        "scale=%.4f mean_err=%.4fm max_err=%.4fm",
        inv_range,
        i_scale,
        i_mean_err,
        i_max_err,
    )
    if d_mean_err <= i_mean_err:
        log.info("Pose convention check: direct model camera_poses is more consistent with SLAM")
    else:
        log.info("Pose convention check: inverted model camera_poses is more consistent with SLAM")
    log.info("=== END ALIGNMENT DIAGNOSTICS ===")


def _maybe_align_reconstructed_glb(
    glb_path: str,
    glb_aligned: str,
    session_dir: Path,
    result: dict,
    cfg: dict,
) -> str:
    """!Register model-frame GLB to SLAM map frame when pose pairs are available."""
    camera_poses = result.get("camera_poses")
    if not camera_poses:
        log.warning(
            "Mapping result has no camera_poses — installing unaligned GLB "
            "(mesh may appear tilted vs RTAB-Map cloud)",
        )
        return glb_path

    manifest_path = session_dir / "manifest.json"
    try:
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
    except Exception as exc:
        log.warning("Failed to load session manifest for alignment: %s", exc)
        return glb_path

    culled_frames = result.get("_culled_frames")
    if not culled_frames:
        culled_frames = cull_manifest_frames(manifest, upload_culling_options(cfg))

    if len(culled_frames) < 2 or len(camera_poses) < 2:
        log.warning(
            "Insufficient pose pairs for mesh alignment (%d SLAM, %d model) — "
            "installing unaligned GLB",
            len(culled_frames),
            len(camera_poses),
        )
        return glb_path

    n = min(len(culled_frames), len(camera_poses))
    if n != len(culled_frames) or n != len(camera_poses):
        log.warning(
            "Pose count mismatch after upload cull (%d SLAM vs %d model) — using first %d pairs",
            len(culled_frames),
            len(camera_poses),
            n,
        )
        uploaded_camera_ids = result.get("_uploaded_camera_ids") or []
        ext_camera_ids = result.get("_external_camera_ids") or []
        log.info(
            "Uploaded: %d handheld + %d external = %d total images; %d camera_ids in upload data",
            len(culled_frames),
            len(ext_camera_ids),
            len(uploaded_camera_ids),
            len([cid for cid in uploaded_camera_ids if uploaded_camera_ids.count(cid) == 1]),
        )
        log.info(
            "Received: %d camera_poses from MapAnything",
            len(camera_poses),
        )
        # Log details about what we're pairing
        if culled_frames:
            cf0 = culled_frames[0].get("camera_location") or {}
            log.debug(
                "culled_frames[0].camera_location: t=%s q=%s",
                cf0.get("translation"),
                cf0.get("rotation"),
            )
        if camera_poses:
            cp0 = camera_poses[0]
            log.debug("camera_poses[0]: t=%s q=%s", cp0.get("translation"), cp0.get("rotation"))

    try:
        slam_poses = [
            location_to_matrix(entry.get("camera_location") or {}) for entry in culled_frames[:n]
        ]
        model_poses = [model_pose_from_service(entry) for entry in camera_poses[:n]]

        _log_alignment_diagnostics(slam_poses, model_poses, camera_poses[:n])

        map_T_model = estimate_map_T_model(slam_poses, model_poses)
        summary = alignment_summary(map_T_model)
        log.info(
            "Mesh alignment: scale=%.4f rot=%.1f° roll=%.1f° pitch=%.1f° yaw=%.1f° (%d pairs)",
            summary["scale"],
            summary["rotation_deg"],
            summary["roll_deg"],
            summary["pitch_deg"],
            summary["yaw_deg"],
            n,
        )
        transform_glb(glb_path, glb_aligned, map_T_model)

        # Cache IP camera poses (computed by MapAnything) for Publish to push later.
        # Do NOT push to Scenescape here — let Publish do it after pushing the mesh.
        ext_ids = result.get("_external_camera_ids") or []
        ext_poses_model = camera_poses[len(culled_frames) :]
        cached_ip_poses = {}
        for i, ext_id in enumerate(ext_ids):
            if i >= len(ext_poses_model):
                log.warning("No model pose for external camera %s (index %d)", ext_id, i)
                continue
            ip_pose_model = model_pose_from_service(ext_poses_model[i])
            # Apply the computed alignment transform to get IP camera pose in SLAM frame
            ip_pose_slam = map_T_model @ ip_pose_model
            translation, rotation = pose_matrix_to_euler_translation(ip_pose_slam)
            log.info(
                "IP camera %s pose (SLAM frame): translation=%s rotation_euler_deg=%s",
                ext_id,
                [round(v, 4) for v in translation],
                [round(v, 2) for v in rotation],
            )
            cached_ip_poses[ext_id] = {
                "translation": translation,
                "rotation_euler_deg": rotation,
            }

        _cache_ip_camera_poses(session_dir, cached_ip_poses)
        return glb_aligned
    except Exception as exc:
        log.warning("Mesh alignment failed — installing unaligned GLB: %s", exc)
        return glb_path


def _cache_ip_camera_poses(session_dir: Path, ip_poses: dict) -> None:
    """!Cache computed IP camera poses as JSON for Publish to push later."""
    if not ip_poses:
        return
    cache_path = session_dir / "ip_camera_poses.json"
    try:
        with open(cache_path, "w", encoding="utf-8") as fh:
            json.dump(ip_poses, fh, indent=2)
        log.info("Cached %d IP camera poses to %s", len(ip_poses), cache_path)
    except Exception as exc:
        log.warning("Failed to cache IP camera poses: %s", exc)


def _push_ip_camera_pose(sensor_id: str, translation: list, rotation_euler_deg: list) -> None:
    """!Update the IP camera pose in Scenescape if a scene is linked."""
    try:
        from handheld.map_manager.scenescape_config import (
            build_scene_client,
            load_scenescape_config,
        )

        cfg = load_scenescape_config()
        if not cfg:
            return
        scene_uid = (cfg.get("scene_uid") or "").strip()
        if not scene_uid:
            return
        client = build_scene_client(cfg)
        if client is None:
            return
        from handheld.detection.pose import POSE_LOCKED

        client.update_camera_pose(
            scene_uid=scene_uid,
            sensor_id=sensor_id,
            translation=translation,
            rotation_euler_deg=rotation_euler_deg,
            pose_locked=POSE_LOCKED,
        )
        log.info("Pushed computed pose for IP camera %s to scene %s", sensor_id, scene_uid)
    except Exception as exc:
        log.warning("Failed to push IP camera pose for %s: %s", sensor_id, exc)


def capture_status() -> dict:
    """!Summary for the viewer — latest session keyframe count."""
    session_dir = latest_completed_session()
    if session_dir is None:
        return {"has_session": False, "frame_count": 0, "session_id": None}
    import json

    manifest_path = session_dir / "manifest.json"
    try:
        with open(manifest_path, encoding="utf-8") as fh:
            data = json.load(fh)
        frames = data.get("frames") or []
        return {
            "has_session": len(frames) > 0,
            "frame_count": len(frames),
            "session_id": data.get("session_id", session_dir.name),
        }
    except Exception:
        return {"has_session": False, "frame_count": 0, "session_id": None}
