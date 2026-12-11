# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!REST client for the Scenescape mapping service (/v1/reconstruction)."""

from __future__ import annotations

import base64
import io
import json
import logging
import math
import mimetypes
import os
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
import urllib3

from handheld.map_manager.mapping_config import load_mapping_config, upload_culling_options

log = logging.getLogger(__name__)


def _translation_from_location(loc: dict) -> tuple[float, float, float] | None:
    t = loc.get("translation")
    if not isinstance(t, (list, tuple)) or len(t) != 3:
        return None
    try:
        return float(t[0]), float(t[1]), float(t[2])
    except (TypeError, ValueError):
        return None


def _rotation_from_location(loc: dict) -> tuple[float, float, float, float] | None:
    r = loc.get("rotation")
    if not isinstance(r, (list, tuple)) or len(r) != 4:
        return None
    try:
        return float(r[0]), float(r[1]), float(r[2]), float(r[3])
    except (TypeError, ValueError):
        return None


def _quat_angle_deg(
    q1: tuple[float, float, float, float], q2: tuple[float, float, float, float]
) -> float:
    dot = abs(q1[0] * q2[0] + q1[1] * q2[1] + q1[2] * q2[2] + q1[3] * q2[3])
    dot = min(1.0, dot)
    return math.degrees(2.0 * math.acos(dot))


def _pose_motion_exceeds(
    last_loc: dict,
    cur_loc: dict,
    *,
    min_trans_m: float,
    min_rot_deg: float,
) -> bool:
    if min_trans_m <= 0.0 and min_rot_deg <= 0.0:
        return True

    trans_ok = min_trans_m <= 0.0
    if not trans_ok:
        last_t = _translation_from_location(last_loc)
        cur_t = _translation_from_location(cur_loc)
        if last_t is None or cur_t is None:
            trans_ok = True
        else:
            dx = cur_t[0] - last_t[0]
            dy = cur_t[1] - last_t[1]
            dz = cur_t[2] - last_t[2]
            trans_ok = math.sqrt(dx * dx + dy * dy + dz * dz) >= min_trans_m

    rot_ok = min_rot_deg <= 0.0
    if not rot_ok:
        last_q = _rotation_from_location(last_loc)
        cur_q = _rotation_from_location(cur_loc)
        if last_q is None or cur_q is None:
            rot_ok = True
        else:
            rot_ok = _quat_angle_deg(last_q, cur_q) >= min_rot_deg

    return trans_ok or rot_ok


def _spatial_cull_frames(
    frames: list[dict],
    *,
    min_trans_m: float,
    min_rot_deg: float,
) -> list[dict]:
    if len(frames) <= 1 or (min_trans_m <= 0.0 and min_rot_deg <= 0.0):
        return frames

    kept = [frames[0]]
    last_loc = frames[0].get("camera_location") or {}
    for entry in frames[1:]:
        loc = entry.get("camera_location") or {}
        if _pose_motion_exceeds(last_loc, loc, min_trans_m=min_trans_m, min_rot_deg=min_rot_deg):
            kept.append(entry)
            last_loc = loc
    return kept


def _apply_upload_stride(frames: list[dict], stride: int) -> list[dict]:
    if stride <= 1 or len(frames) <= 1:
        return frames
    strided = [frames[i] for i in range(0, len(frames), stride)]
    if strided[-1] is not frames[-1]:
        strided.append(frames[-1])
    return strided


def _uniform_subsample_frames(frames: list[dict], max_n: int) -> list[dict]:
    if max_n is None or len(frames) <= max_n:
        return frames
    if max_n <= 1:
        return [frames[0]]
    if max_n == 2:
        return [frames[0], frames[-1]]

    indices = [round(i * (len(frames) - 1) / (max_n - 1)) for i in range(max_n)]
    seen: set[int] = set()
    kept: list[dict] = []
    for idx in indices:
        if idx in seen:
            continue
        seen.add(idx)
        kept.append(frames[idx])
    return kept


def _cull_upload_frames(frames: list[dict], opts: dict) -> list[dict]:
    culled = _spatial_cull_frames(
        frames,
        min_trans_m=opts["min_pose_translation_m"],
        min_rot_deg=opts["min_pose_rotation_deg"],
    )
    culled = _apply_upload_stride(culled, opts["upload_stride"])
    culled = _uniform_subsample_frames(culled, opts["max_upload_frames"])
    return culled


def cull_manifest_frames(manifest: dict, upload_options: dict) -> list[dict]:
    """!Return manifest frame entries after the same culling applied on upload."""
    frames = manifest.get("frames") or []
    return _cull_upload_frames(frames, upload_options)


def _open_upload_image(
    img_path: Path,
    *,
    max_side_px: int | None,
    jpeg_quality: int | None,
) -> tuple[Any, bool]:
    """!Return (file-like, needs_close). Uses cv2 when resize/re-encode is requested."""
    if max_side_px is None and jpeg_quality is None:
        fh = open(img_path, "rb")
        return fh, True

    try:
        import cv2
    except ImportError:
        log.warning("opencv unavailable — skipping upload resize/re-encode for %s", img_path.name)
        fh = open(img_path, "rb")
        return fh, True

    img = cv2.imread(str(img_path))
    if img is None:
        raise FileNotFoundError(f"Missing or unreadable keyframe image: {img_path}")

    if max_side_px is not None:
        h, w = img.shape[:2]
        side = max(h, w)
        if side > max_side_px:
            scale = max_side_px / side
            new_w = max(1, int(round(w * scale)))
            new_h = max(1, int(round(h * scale)))
            img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)

    quality = int(jpeg_quality) if jpeg_quality is not None else 92
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError(f"Failed to re-encode keyframe image: {img_path}")

    return io.BytesIO(buf.tobytes()), True


class MappingClient:
    """!Upload keyframe images and poll for MapAnything reconstruction."""

    def __init__(
        self,
        base_url: str,
        ca_cert: str | bool = True,
        timeout_s: float = 900.0,
    ):
        self._base = base_url.rstrip("/")
        if not self._base.endswith("/v1"):
            self._base = f"{self._base}/v1"
        self._timeout = timeout_s
        self._session = requests.Session()

        if ca_cert is False:
            self._session.verify = False
            self._verify = False
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            log.debug("Mapping client: TLS verify disabled")
        elif isinstance(ca_cert, str):
            path = os.path.expanduser(ca_cert)
            if os.path.isfile(path):
                self._session.verify = path
                self._verify = path
            else:
                log.warning("Mapping CA cert not found (%s) — TLS verify disabled", path)
                self._session.verify = False
                self._verify = False
                urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        else:
            self._session.verify = ca_cert
            self._verify = ca_cert

    def health(self) -> dict:
        resp = self._session.get(
            urljoin(self._base + "/", "health"),
            timeout=30,
            verify=self._verify,
        )
        resp.raise_for_status()
        return resp.json()

    def reconstruct_session(
        self,
        session_dir: Path,
        *,
        output_format: str = "glb",
        mesh_type: str = "mesh",
        poll_s: float = 2.0,
        upload_options: dict | None = None,
        progress_callback=None,
    ) -> dict[str, Any]:
        """!Upload keyframes from *session_dir* and wait for the GLB result."""
        manifest_path = session_dir / "manifest.json"
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
        frames = manifest.get("frames") or []
        if len(frames) < 2:
            raise ValueError(f"Session needs at least 2 keyframes (has {len(frames)})")

        if upload_options is None:
            upload_options = upload_culling_options(load_mapping_config())

        original_count = len(frames)
        frames = _cull_upload_frames(frames, upload_options)
        if len(frames) < 2:
            raise ValueError(
                f"Upload culling left fewer than 2 keyframes ({len(frames)} from {original_count})",
            )
        if len(frames) != original_count:
            log.info(
                "Mapping upload cull: %d → %d keyframes (spatial=%.2fm/%.1f°, stride=%d, max=%s)",
                original_count,
                len(frames),
                upload_options["min_pose_translation_m"],
                upload_options["min_pose_rotation_deg"],
                upload_options["upload_stride"],
                upload_options["max_upload_frames"],
            )

        camera_id = manifest.get("camera_id", "handheld-01")
        data = {
            "output_format": output_format,
            "mesh_type": mesh_type,
        }
        files = []
        handles = []
        max_side_px = upload_options.get("max_upload_side_px")
        jpeg_quality = upload_options.get("jpeg_quality")
        try:
            # Track which camera_id each image corresponds to
            uploaded_camera_ids = []
            for entry in frames:
                rel = entry.get("file")
                if not rel:
                    continue
                img_path = session_dir / rel
                if not img_path.is_file():
                    raise FileNotFoundError(f"Missing keyframe image: {img_path}")
                mime, _ = mimetypes.guess_type(str(img_path))
                fh, _ = _open_upload_image(
                    img_path,
                    max_side_px=max_side_px,
                    jpeg_quality=jpeg_quality,
                )
                handles.append(fh)
                upload_name = img_path.name
                if max_side_px is not None or jpeg_quality is not None:
                    upload_name = f"{img_path.stem}.jpg"
                    mime = "image/jpeg"
                files.append(("images", (upload_name, fh, mime or "image/jpeg")))
                data.setdefault("camera_ids", [])
                data.setdefault("camera_locations", [])
                data["camera_ids"].append(camera_id)
                uploaded_camera_ids.append(camera_id)
                loc = entry.get("camera_location") or {}
                data["camera_locations"].append(json.dumps(loc))

            url = urljoin(self._base + "/", "reconstruction")
            log.info(
                "Mapping service: uploading %d keyframes from %s → %s",
                len(files),
                session_dir.name,
                url,
            )
            resp = self._session.post(
                url,
                data=data,
                files=files,
                timeout=self._timeout,
                verify=self._verify,
            )
            resp.raise_for_status()
            started = resp.json()
            if not started.get("success", True):
                raise RuntimeError(started.get("error", "Reconstruction rejected"))

            if started.get("glb_data"):
                started["_culled_frames"] = frames
                started["_uploaded_camera_ids"] = uploaded_camera_ids
                return started

            request_id = started.get("request_id")
            if not request_id:
                raise RuntimeError(f"Unexpected mapping response: {started}")

            result = self._wait_for_result(
                request_id, poll_s=poll_s, progress_callback=progress_callback
            )
            result["_culled_frames"] = frames
            result["_uploaded_camera_ids"] = uploaded_camera_ids
            return result
        finally:
            for fh in handles:
                try:
                    fh.close()
                except Exception:
                    pass

    def reconstruct_with_external_cameras(
        self,
        session_dir: Path,
        external_cameras: dict[str, dict],
        *,
        output_format: str = "glb",
        mesh_type: str = "mesh",
        poll_s: float = 2.0,
        upload_options: dict | None = None,
        progress_callback=None,
    ) -> dict[str, Any]:
        """!Upload handheld keyframes + external camera snapshots for auto-calibration.

        @param session_dir         Path to handheld SLAM session (with keyframes + manifest).
        @param external_cameras    Dict mapping camera_id → {"image_b64": "...", ...}.
                                   Images are base64-encoded JPEGs from IP cameras.
                                   MapAnything will solve for pose + intrinsics.
        @param output_format       GLB format (default "glb").
        @param mesh_type           Mesh type (default "mesh").
        @param poll_s              Poll interval in seconds.
        @param upload_options      Upload culling options.
        @return                    Result dict with camera_poses, intrinsics, glb_data, etc.
        """
        manifest_path = session_dir / "manifest.json"
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
        frames = manifest.get("frames") or []
        if len(frames) < 2:
            raise ValueError(f"Session needs at least 2 keyframes (has {len(frames)})")

        if upload_options is None:
            upload_options = upload_culling_options(load_mapping_config())

        original_count = len(frames)
        frames = _cull_upload_frames(frames, upload_options)
        if len(frames) < 2:
            raise ValueError(
                f"Upload culling left fewer than 2 keyframes ({len(frames)} from {original_count})",
            )

        camera_id = manifest.get("camera_id", "handheld-01")
        data = {
            "output_format": output_format,
            "mesh_type": mesh_type,
        }
        files = []
        handles = []
        temp_files = []  # Track temp files for cleanup
        max_side_px = upload_options.get("max_upload_side_px")
        jpeg_quality = upload_options.get("jpeg_quality")
        try:
            # Track which camera_id each image corresponds to (for pose alignment)
            uploaded_camera_ids = []

            # Upload handheld keyframes (with pose/intrinsics)
            for entry in frames:
                rel = entry.get("file")
                if not rel:
                    continue
                img_path = session_dir / rel
                if not img_path.is_file():
                    raise FileNotFoundError(f"Missing keyframe image: {img_path}")
                mime, _ = mimetypes.guess_type(str(img_path))
                fh, _ = _open_upload_image(
                    img_path,
                    max_side_px=max_side_px,
                    jpeg_quality=jpeg_quality,
                )
                handles.append(fh)
                upload_name = img_path.name
                if max_side_px is not None or jpeg_quality is not None:
                    upload_name = f"{img_path.stem}.jpg"
                    mime = "image/jpeg"
                files.append(("images", (upload_name, fh, mime or "image/jpeg")))
                data.setdefault("camera_ids", [])
                data.setdefault("camera_locations", [])
                data["camera_ids"].append(camera_id)
                uploaded_camera_ids.append(camera_id)
                loc = entry.get("camera_location") or {}
                data["camera_locations"].append(json.dumps(loc))

            # Upload external camera snapshots (NO pose/intrinsics - MapAnything solves)
            for ext_camera_id, ext_data in (external_cameras or {}).items():
                image_b64 = ext_data.get("image_b64", "")
                if not image_b64:
                    log.warning("External camera %s has no image_b64", ext_camera_id)
                    continue

                try:
                    # Decode base64 and write to a temporary file for upload
                    image_bytes = base64.b64decode(image_b64)
                    fd, temp_path = tempfile.mkstemp(suffix=".jpg", prefix="ext_cam_")
                    os.close(fd)
                    with open(temp_path, "wb") as fh_temp:
                        fh_temp.write(image_bytes)
                    temp_files.append(temp_path)

                    # Open for multipart upload
                    fh = open(temp_path, "rb")
                    handles.append(fh)
                    files.append(("images", (f"{ext_camera_id}_calibration.jpg", fh, "image/jpeg")))
                    data.setdefault("camera_ids", [])
                    data.setdefault("camera_locations", [])
                    data["camera_ids"].append(ext_camera_id)
                    uploaded_camera_ids.append(ext_camera_id)
                    # Empty camera location - MapAnything will solve for it
                    data["camera_locations"].append(json.dumps({}))
                    log.info("Added external camera %s to reconstruction upload", ext_camera_id)
                except Exception as exc:
                    log.warning("Failed to process external camera %s: %s", ext_camera_id, exc)

            url = urljoin(self._base + "/", "reconstruction")
            log.info(
                "Mapping service: uploading %d handheld frames + %d external cameras → %s",
                len(frames),
                len(external_cameras or {}),
                url,
            )
            resp = self._session.post(
                url,
                data=data,
                files=files,
                timeout=self._timeout,
                verify=self._verify,
            )
            resp.raise_for_status()
            started = resp.json()
            if not started.get("success", True):
                raise RuntimeError(started.get("error", "Reconstruction rejected"))

            if started.get("glb_data"):
                started["_culled_frames"] = frames
                started["_uploaded_camera_ids"] = uploaded_camera_ids
                return started

            request_id = started.get("request_id")
            if not request_id:
                raise RuntimeError(f"Unexpected mapping response: {started}")

            result = self._wait_for_result(
                request_id, poll_s=poll_s, progress_callback=progress_callback
            )
            result["_culled_frames"] = frames
            result["_uploaded_camera_ids"] = uploaded_camera_ids
            result["_external_camera_ids"] = [ext_id for ext_id in (external_cameras or {}).keys()]
            return result
        finally:
            for fh in handles:
                try:
                    fh.close()
                except Exception:
                    pass
            # Clean up temp files
            for filename in temp_files:
                try:
                    os.remove(filename)
                except Exception as exc:
                    log.debug("Failed to clean up temp file %s: %s", filename, exc)

    def _wait_for_result(
        self, request_id: str, *, poll_s: float, progress_callback=None
    ) -> dict[str, Any]:
        deadline = time.time() + self._timeout
        status_url = urljoin(self._base + "/", f"reconstruction/status/{request_id}")
        last_log = 0.0
        last_state: str | None = None
        start_time = time.time()
        while time.time() < deadline:
            resp = self._session.get(
                status_url,
                timeout=60,
                verify=self._verify,
            )
            if resp.status_code == 404:
                detail = ""
                try:
                    payload = resp.json()
                    detail = str(payload.get("error") or "")
                except Exception:
                    detail = ""
                raise RuntimeError(
                    "Mapping service lost reconstruction status for request "
                    f"{request_id} (404 at {status_url}; {detail or 'unknown request_id'}). "
                    "This usually means the mapping service restarted while the job was running. "
                    "Check the mapping container logs and retry the reconstruction."
                )
            resp.raise_for_status()
            status = resp.json()
            state = status.get("state")
            now = time.time()
            elapsed = now - start_time
            if state != last_state or now - last_log >= 10.0:
                message = status.get("message") or status.get("error") or ""
                log.info(
                    "Mapping reconstruction poll: state=%s message=%r elapsed=%.0fs request_id=%s",
                    state,
                    message,
                    elapsed,
                    request_id,
                )
                last_log = now
                last_state = state
                if progress_callback:
                    if state == "processing" and message:
                        progress_callback(f"Processing: {message} ({int(elapsed)}s elapsed)")
                    elif state == "processing":
                        progress_callback(f"Processing reconstruction… ({int(elapsed)}s)")
            if state == "complete":
                result = status.get("result") or {}
                if not result.get("success", True):
                    raise RuntimeError(result.get("error", "Reconstruction failed"))
                return result
            if state == "failed":
                raise RuntimeError(status.get("error") or "Reconstruction failed")
            time.sleep(poll_s)
        raise TimeoutError(
            f"Timed out waiting for reconstruction (request_id={request_id})",
        )
