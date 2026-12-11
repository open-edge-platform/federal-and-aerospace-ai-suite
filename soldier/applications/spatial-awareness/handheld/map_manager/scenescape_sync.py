# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Push handheld map + camera registration to the local Scenescape stack."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from urllib.parse import urlparse

from handheld.detection.config import DETECTION_CONFIG, load_detection_config
from handheld.map_manager import config
from handheld.map_manager.scenescape_config import build_scene_client, load_scenescape_config
from handheld.sensor_agent.scene_client import UnsupportedManagerAPI, format_upload_progress

log = logging.getLogger(__name__)

BUNDLE_UNSUPPORTED = "this manager does not keep mapping bundles"


def get_manager():
    """!Lazy MapManager accessor so recall tests can stub reload without importing ROS."""
    from handheld.map_manager.map_manager import get_manager as _get_manager

    return _get_manager()


def _byte_progress(label: str, ui_progress):
    """!Map (sent, total) upload ticks to overlay text; log at 25% steps."""
    last_bucket = -1

    def _cb(sent: int, total: int) -> None:
        nonlocal last_bucket
        msg = format_upload_progress(label, sent, total)
        total_n = max(int(total), 1)
        sent_n = min(max(int(sent), 0), total_n)
        bucket = ((100 * sent_n) // total_n) // 25
        if bucket != last_bucket:
            last_bucket = bucket
            log.info(msg)
        if ui_progress:
            ui_progress(msg)

    return _cb


def _intrinsics_dict() -> dict | None:
    from handheld.map_manager.map_manager import get_manager

    raw = get_manager().camera_intrinsics()
    if raw is not None:
        width, height, fx, fy, cx, cy = raw
        return {
            "width": int(width),
            "height": int(height),
            "fx": float(fx),
            "fy": float(fy),
            "cx": float(cx),
            "cy": float(cy),
        }

    meta_path = config.BASELINE_META
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as fh:
                meta = json.load(fh)
            intr = meta.get("intrinsics")
            if isinstance(intr, dict) and intr.get("fx"):
                return intr
        except Exception:
            pass

    try:
        from handheld.map_manager.session_recorder import latest_completed_session

        session_dir = latest_completed_session()
        if session_dir:
            manifest_path = os.path.join(session_dir, "manifest.json")
            if os.path.isfile(manifest_path):
                with open(manifest_path, encoding="utf-8") as fh:
                    manifest = json.load(fh)
                intr = manifest.get("intrinsics")
                if isinstance(intr, dict) and intr.get("fx"):
                    log.info(
                        "Using camera intrinsics from session %s", os.path.basename(session_dir)
                    )
                    return intr
    except Exception as exc:
        log.debug("Session intrinsics fallback skipped: %s", exc)

    return None


def relink_stale_scene_uid(client, settings: dict) -> str:
    """!Return a scene uid that exists on the manager, re-resolving by name if the stored one
    is gone.

    A scene card keeps the uid of the manager it was linked to; after a
    manager rebuild or a switch between managers the name usually still
    matches a scene while the uid does not. A single exact-name match is
    adopted and persisted so later opens skip this probe.
    """
    scene_uid = str(settings.get("scene_uid") or "").strip()
    try:
        client.get_scene(scene_uid)
        return scene_uid
    except Exception as exc:
        msg = str(exc).lower()
        if "404" not in msg and "not found" not in msg and "does not exist" not in msg:
            raise
    scene_name = str(settings.get("scene_name") or "").strip()
    if not scene_name:
        raise RuntimeError("Linked scene no longer exists on the manager — re-link the scene")
    hits = [
        s
        for s in client.list_scenes()
        if str(s.get("name") or "").strip().lower() == scene_name.lower()
        and str(s.get("uid") or "").strip()
    ]
    if len(hits) != 1:
        raise RuntimeError(
            f"Linked scene no longer exists on the manager and "
            f"{'no' if not hits else 'several'} scene{'s' if len(hits) > 1 else ''} "
            f"named '{scene_name}' "
            "— re-link the scene"
        )
    new_uid = str(hits[0]["uid"]).strip()
    log.warning("Scene '%s' uid %s is gone; relinking to %s", scene_name, scene_uid, new_uid)
    from handheld.app_settings import load_app_settings, save_app_settings
    from handheld.map_manager.scene_library import get_scene, upsert_scene

    app = load_app_settings()
    app["scene_uid"] = new_uid
    save_app_settings(app)
    card = get_scene(str(app.get("active_scene_id") or ""))
    if card is not None:
        card["scene_uid"] = new_uid
        upsert_scene(card)
    settings["scene_uid"] = new_uid
    return new_uid


def register_open_scene_camera(cfg: dict | None = None) -> str:
    """!Add this handheld to the open scene. Returns the camera sensor id."""
    settings = cfg if cfg is not None else (load_scenescape_config() or {})
    scene_uid = str(settings.get("scene_uid") or "").strip()
    if not scene_uid:
        raise RuntimeError("Scene is not linked to a manager")
    client = build_scene_client(settings)
    if client is None:
        raise RuntimeError("Could not sign in to Scenescape")
    scene_uid = relink_stale_scene_uid(client, settings)
    camera_id = str(settings.get("camera_id") or _camera_id()).strip() or "handheld-01"
    intrinsics = _intrinsics_dict() or {
        "fx": 600.0,
        "fy": 600.0,
        "cx": 320.0,
        "cy": 240.0,
        "width": 640,
        "height": 480,
    }
    client.get_or_create_camera(
        scene_uid=scene_uid,
        sensor_id=camera_id,
        name=camera_id,
        intrinsics=intrinsics,
        resolution={
            "width": int(intrinsics.get("width") or 640),
            "height": int(intrinsics.get("height") or 480),
        },
        only_missing=False,
    )
    log.info("Added camera '%s' to scene %s", camera_id, scene_uid)
    return camera_id


def remove_open_scene_camera(cfg: dict | None = None) -> None:
    """!Remove this handheld from the scene it just closed."""
    settings = cfg if cfg is not None else (load_scenescape_config() or {})
    scene_uid = str(settings.get("scene_uid") or "").strip()
    camera_id = str(settings.get("camera_id") or _camera_id()).strip() or "handheld-01"
    if not scene_uid:
        return
    client = build_scene_client(settings)
    if client is None:
        raise RuntimeError("Could not sign in to Scenescape")
    client.delete_camera(camera_id, timeout=5.0)
    log.info("Removed camera '%s' from scene %s", camera_id, scene_uid)


def _camera_id() -> str:
    if os.path.isfile(DETECTION_CONFIG):
        try:
            cfg = load_detection_config()
            camera_id = str(cfg.get("camera_id") or "").strip()
            if camera_id:
                return camera_id
        except Exception:
            pass
    return "handheld-01"


def _persist_scene_uid(cfg: dict, scene_uid: str) -> None:
    """!Persist the published scene link in App Settings."""
    from handheld.app_settings import load_app_settings, save_app_settings

    scene_name = str(cfg.get("scene_name") or "handheld-01")
    camera_id = str(cfg.get("camera_id") or _camera_id())
    settings = load_app_settings()
    settings.update({"scene_uid": scene_uid, "scene_name": scene_name, "camera_id": camera_id})
    save_app_settings(settings)


def _register_ip_cameras(client, scene_uid: str, ip_cameras: list[dict]) -> None:
    """!Register all fixed IP cameras listed in the config."""
    for cam in ip_cameras:
        sensor_id = cam.get("sensor_id")
        command = cam.get("command")
        if not sensor_id or not command:
            log.warning("ip_cameras entry missing 'sensor_id' or 'command', skipping: %s", cam)
            continue
        try:
            client.register_ip_camera(
                scene_uid=scene_uid,
                sensor_id=sensor_id,
                command=command,
                camerachain=str(cam.get("camerachain") or "retail"),
                modelconfig=str(cam.get("modelconfig") or "model_config.json"),
                name=cam.get("name"),
                only_missing=True,
            )
            log.info("Registered IP camera '%s'", sensor_id)
        except Exception as exc:
            log.error("Failed to register IP camera '%s': %s", sensor_id, exc)


def _load_cached_ip_poses() -> dict | None:
    """!Load cached IP camera poses from the latest session."""
    try:
        from handheld.map_manager.session_recorder import latest_completed_session

        session_dir = latest_completed_session()
        if not session_dir:
            return None
        cache_path = os.path.join(session_dir, "ip_camera_poses.json")
        if os.path.isfile(cache_path):
            with open(cache_path, encoding="utf-8") as fh:
                return json.load(fh)
    except Exception as exc:
        log.debug("Failed to load cached IP camera poses: %s", exc)
    return None


def _push_cached_ip_poses(client, scene_uid: str, cached_poses: dict) -> None:
    """!Push cached IP camera poses to Scenescape."""
    from handheld.detection.pose import POSE_LOCKED

    for sensor_id, pose_data in cached_poses.items():
        try:
            translation = pose_data.get("translation")
            rotation_euler_deg = pose_data.get("rotation_euler_deg")
            if translation and rotation_euler_deg:
                client.update_camera_pose(
                    scene_uid=scene_uid,
                    sensor_id=sensor_id,
                    translation=translation,
                    rotation_euler_deg=rotation_euler_deg,
                    pose_locked=POSE_LOCKED,
                )
                log.info(
                    "Pushed cached pose for IP camera %s: translation=%s rotation_euler_deg=%s",
                    sensor_id,
                    [round(v, 4) for v in translation],
                    [round(v, 2) for v in rotation_euler_deg],
                )
        except Exception as exc:
            log.warning("Failed to push cached pose for %s: %s", sensor_id, exc)


def _resolve_mqtt_broker_host(cfg: dict) -> str:
    mqtt_cfg = cfg.get("mqtt") or {}
    host = str(mqtt_cfg.get("broker_host") or "").strip()
    if host:
        return host
    url = str(cfg.get("url") or "").strip()
    if url:
        try:
            parsed = urlparse(url)
            if parsed.hostname:
                return parsed.hostname
        except Exception:
            pass
    return "localhost"


def sync_scene_to_scenescape(glb_path: str) -> tuple[str | None, str]:
    """!Create scene, upload *glb_path*, register handheld camera.

    @return (scene_uid, status_message)
    """
    cfg = load_scenescape_config()
    if not cfg:
        return None, "Scenescape not configured — open App Settings"

    client = build_scene_client(cfg)
    if not client:
        return None, "Scenescape credentials missing"

    intrinsics = _intrinsics_dict()
    if intrinsics is None:
        return None, ("Camera intrinsics not ready — start the RealSense stream before upload")

    scene_name = str(cfg.get("scene_name") or "handheld-01")
    camera_id = str(cfg.get("camera_id") or _camera_id())

    log.info(
        "Scenescape publish: scene=%s camera=%s glb=%s",
        scene_name,
        camera_id,
        glb_path,
    )

    try:
        scene_uid = client.bootstrap_handheld_scene(
            scene_name=scene_name,
            glb_path=glb_path,
            camera_id=camera_id,
            intrinsics=intrinsics,
        )
    except Exception as exc:
        log.error("Scenescape bootstrap failed: %s", exc)
        return None, f"Scenescape bootstrap failed: {exc}"

    # Register any fixed IP cameras listed in the config.
    ip_cameras = cfg.get("ip_cameras") or []
    if ip_cameras:
        _register_ip_cameras(client, scene_uid, ip_cameras)

    try:
        _persist_scene_uid(cfg, scene_uid)
    except Exception as exc:
        log.warning("Could not persist scene_uid: %s", exc)

    log.info("Scenescape upload OK (uid=%s)", scene_uid)
    bundle_ok, bundle_msg = push_mapping_bundle_to_scenescape(scene_uid, client, camera_id)
    extra = f", {bundle_msg}" if bundle_ok else f", mapping bundle not sent ({bundle_msg})"
    if not bundle_ok:
        log.warning("Mapping bundle not sent after GLB upload: %s", bundle_msg)
    return scene_uid, (
        f"uploaded to Scenescape ({scene_name}, camera={camera_id}, uid={scene_uid}{extra})"
    )


def publish_baseline_glb(glb_path: str | None = None) -> tuple[str | None, str]:
    """!Upload *glb_path* (default baseline.glb) and register the handheld camera."""
    path = glb_path or config.BASELINE_GLB
    if not os.path.isfile(path):
        return None, f"No GLB at {path}"
    return sync_scene_to_scenescape(path)


def push_to_linked_scene(
    glb_path: str | None = None,
    *,
    on_progress: callable | None = None,
    replace_map: bool = True,
) -> tuple[str | None, str, bool]:
    """!Push the current mesh + handheld camera to the already-linked scene.

    Does NOT run mapping, does NOT prompt for a scene — that is handled by
    Link to Scene. The scene_uid must already be persisted in App Settings.

    Steps:
      1. Load config; require scene_uid
      2. Validate linked scene exists
       2. Upload the saved device contribution, falling back to the baseline for
         older local maps (unless *replace_map* is False
         and a map already exists)
      3. Register handheld camera only if it is not already on the scene
      4. Do not register or alter other scene cameras

    @return (scene_uid, status_message, complete)
    """

    def _log(msg):
        log.info(msg)
        if on_progress:
            on_progress(msg)

    cfg = load_scenescape_config()
    if not cfg:
        return None, "Scenescape not configured — open App Settings", False

    scene_uid = (cfg.get("scene_uid") or "").strip()
    if not scene_uid:
        return None, "No scene linked — use Link to Scene first", False

    client = build_scene_client(cfg)
    if not client:
        return None, "Scenescape credentials missing", False

    marker_note = ""
    try:
        from handheld.map_manager.apriltag_scene_align import seed_pending_markers

        marker_note = seed_pending_markers(client, scene_uid)
        if marker_note:
            _log(marker_note)
    except Exception:
        log.exception("Deferred AprilTag marker seed failed")

    contributor = os.path.join(config.MAP_DIR, "contributor.glb")
    path = glb_path or (contributor if os.path.isfile(contributor) else config.BASELINE_GLB)
    if not os.path.isfile(path):
        return None, f"No GLB at {path} — run GenAI Scene first", False

    scene_name = str(cfg.get("scene_name") or "handheld-01")
    camera_id = str(cfg.get("camera_id") or _camera_id())

    try:
        # Validate linked scene exists; never create/relink here.
        try:
            scene = client.get_scene(scene_uid)
        except Exception as exc:
            return None, f"Linked scene not found: {exc}", False

        existing_map = bool(scene.get("map"))
        from handheld.app_settings import slam_backend

        # Step 1: Upload GLB to the linked scene (optional keep-existing).
        mesh_note = "mesh kept"
        if replace_map or not existing_map:
            _log(f"Uploading mesh to scene {scene_name} ({scene_uid})…")
            client.upload_map(
                scene_uid,
                path,
                scene_name=None,
                allow_recreate_on_500=False,
                on_progress=_byte_progress("Uploading mesh", on_progress),
                map_contributor=camera_id,
                source=slam_backend(),
            )
            _log("Mesh uploaded")
            mesh_note = "mesh uploaded"
        else:
            _log("Keeping existing scene map (bundle + camera only)")

        # Step 2: Register handheld camera only when it is not already on the scene.
        # Send Map after extending a linked map must not sit on "Registering
        # handheld" — the camera is already there from Link to Scene.
        intrinsics = _intrinsics_dict()
        if client.camera_on_scene(scene_uid, camera_id):
            _log(f"Handheld camera {camera_id} already registered")
        elif intrinsics is None:
            _log("Handheld intrinsics not available — skipping camera registration")
        else:
            _log(f"Registering handheld camera {camera_id}")
            try:
                client.get_or_create_camera(
                    scene_uid=scene_uid,
                    sensor_id=camera_id,
                    name=f"Handheld ({camera_id})",
                    intrinsics=intrinsics,
                    resolution={
                        "width": int(intrinsics["width"]),
                        "height": int(intrinsics["height"]),
                    },
                    only_missing=True,
                )
            except Exception as exc:
                log.warning("Handheld camera registration failed during publish: %s", exc)
                _log(f"Handheld camera registration skipped: {exc}")

        # Step 3: Leave non-handheld scene cameras untouched.

    except Exception as exc:
        log.exception("push_to_linked_scene failed")
        return None, f"Upload failed: {exc}", False

    parts = [scene_name, mesh_note]
    if marker_note:
        parts.append(marker_note)
    if intrinsics is not None:
        parts.append(f"camera={camera_id}")

    # Step 4: Also push the raw SLAM mapping bundle (rtabmap.db + baseline) so a
    # second handheld can resume/relocalize into this map, not just view the mesh.
    bundle_ok, bundle_msg = push_mapping_bundle_to_scenescape(
        scene_uid,
        client,
        camera_id,
        on_progress=on_progress,
    )
    if bundle_ok:
        parts.append(bundle_msg)
        return scene_uid, f"Uploaded to Scenescape ({', '.join(parts)})", True
    if bundle_msg == BUNDLE_UNSUPPORTED:
        # Older managers only take the mesh; everything they can hold is there.
        _log("Mapping bundle not sent: manager does not support it")
        return (
            scene_uid,
            (
                f"Uploaded to Scenescape ({', '.join(parts)}) — "
                "this manager does not keep mapping bundles"
            ),
            True,
        )

    _log(f"Mapping bundle not sent: {bundle_msg}")
    return (
        scene_uid,
        (f"Mesh handled for {scene_name}, but mapping bundle not sent: {bundle_msg}"),
        False,
    )


def _size_label(path: str) -> str:
    try:
        size_mb = os.path.getsize(path) / (1024 * 1024)
    except OSError:
        return ""
    if size_mb >= 10:
        return f" ({size_mb:.0f} MB)"
    if size_mb >= 0.1:
        return f" ({size_mb:.1f} MB)"
    return ""


def push_mapping_bundle_to_scenescape(
    scene_uid: str,
    client,
    camera_id: str,
    *,
    on_progress: callable | None = None,
) -> tuple[bool, str]:
    """!PUT the mapping-session zip written at Save time. Does not rebuild it."""
    from handheld.map_manager import mapping_bundle

    def _log(msg):
        log.info(msg)
        if on_progress:
            on_progress(msg)

    ok, dest_or_err = mapping_bundle.resolve_local_bundle(camera_id=camera_id)
    if not ok:
        return False, dest_or_err
    bundle_path = dest_or_err
    try:
        size_mb = os.path.getsize(bundle_path) / (1024 * 1024)
        log.info("PUT mapping bundle %.1f MB from %s", size_mb, bundle_path)
        _log(f"Uploading mapping bundle{_size_label(bundle_path)}…")
        from handheld.app_settings import slam_backend, tag_size_m
        from handheld.map_manager.tag_observations import get_tag_store

        client.upload_mapping_bundle(
            scene_uid,
            bundle_path,
            method=slam_backend(),
            contributor=camera_id,
            fiducials=get_tag_store().manifest_fiducials(tag_size_m()),
            on_progress=_byte_progress("Uploading mapping bundle", on_progress),
        )
        return True, "mapping bundle uploaded"
    except UnsupportedManagerAPI:
        log.warning("Mapping bundle not supported by this manager")
        return False, BUNDLE_UNSUPPORTED
    except Exception as exc:
        log.warning("Mapping bundle push failed: %s", exc)
        return False, str(exc)


def push_keyframes_to_scenescape(
    scene_uid: str,
    client,
    camera_id: str,
    *,
    on_progress: callable | None = None,
) -> tuple[bool, str]:
    """!PUT the latest completed keyframe session as a ``keyframes`` artifact.

    This is the RGB + pose + intrinsics dataset a world model (MapAnything, VGGT,
    …) reconstructs from. It never touches the scene's default map.
    """
    from handheld.app_settings import tag_size_m
    from handheld.map_manager import keyframes_bundle
    from handheld.map_manager.map_manager import get_manager
    from handheld.map_manager.session_recorder import latest_completed_session
    from handheld.map_manager.tag_observations import get_tag_store

    session_dir = latest_completed_session()
    if session_dir is None:
        return False, "No keyframe session captured yet — map first"
    T_scene_map = get_manager().map_frame_align_matrix()

    fd, bundle_path = tempfile.mkstemp(suffix=".zip", prefix="handheld_keyframes_")
    os.close(fd)
    try:
        if on_progress:
            on_progress("Packing keyframes…")
        manifest = keyframes_bundle.build_keyframes_bundle(
            session_dir,
            bundle_path,
            contributor=camera_id,
            fiducials=get_tag_store().manifest_fiducials(tag_size_m()),
            T_scene_map=T_scene_map,
        )
        n = manifest["stats"]["uploaded_frames"]
        if on_progress:
            on_progress(f"Uploading {n} keyframes{_size_label(bundle_path)}…")
        client.upload_mapping_bundle(
            scene_uid,
            bundle_path,
            method=keyframes_bundle.METHOD,
            contributor=camera_id,
            on_progress=_byte_progress("Uploading keyframes", on_progress),
        )
        return True, f"{n} keyframes uploaded"
    except Exception as exc:
        log.warning("Keyframes push failed: %s", exc)
        return False, str(exc)
    finally:
        try:
            os.remove(bundle_path)
        except OSError:
            pass


def pull_mapping_bundle_from_scenescape(scene_uid: str, client) -> tuple[bool, str]:
    """!Download and extract the scene's shared mapping bundle (SLAM DB + baseline).

    Overwrites the local rtabmap.db and baseline artifacts — callers must confirm
    it's safe to do so (e.g. SLAM is not actively running) before calling this.

    @return (ok, message)
    """
    from handheld.map_manager import mapping_bundle

    fd, bundle_path = tempfile.mkstemp(suffix=".zip", prefix="handheld_mapping_bundle_dl_")
    os.close(fd)
    try:
        from handheld.app_settings import slam_backend

        got = client.download_mapping_bundle(scene_uid, bundle_path, method=slam_backend())
        if not got:
            return False, "scene has no shared mapping bundle yet"
        valid, detail = mapping_bundle.validate_bundle(bundle_path)
        if not valid:
            return False, mapping_bundle.unusable_map_error(detail, shared=True)
        written = mapping_bundle.extract_bundle(bundle_path)
        if not written:
            return False, "downloaded bundle contained no recognized map files"
        config.ensure_map_dir()
        shutil.copy2(bundle_path, config.MAPPING_BUNDLE_ZIP)
        return True, f"mapping bundle cached locally ({len(written)} files)"
    except Exception as exc:
        log.warning("Mapping bundle pull failed: %s", exc)
        return False, str(exc)
    finally:
        try:
            os.remove(bundle_path)
        except OSError:
            pass


def pull_scene_map(*, on_progress: callable | None = None) -> tuple[bool, str]:
    """!Recall the linked scene's reusable mapping bundle, then the head scene GLB.

    Recall fails without touching local map files when the scene has no usable
    shared bundle. The mesh is downloaded only after that bundle is installed.

    @return (ok, status_message)
    """

    def _log(msg):
        log.info(msg)
        if on_progress:
            on_progress(msg)

    cfg = load_scenescape_config()
    if not cfg:
        return False, "Scenescape not configured — open App Settings"

    scene_uid = (cfg.get("scene_uid") or "").strip()
    if not scene_uid:
        return False, "No scene linked — use Link to Scene first"

    client = build_scene_client(cfg)
    if not client:
        return False, "Scenescape credentials missing"

    try:
        client.get_scene(scene_uid)
    except Exception as exc:
        return False, f"Linked scene not found: {exc}"

    parts = []

    _log("Downloading shared mapping bundle…")
    bundle_ok, bundle_msg = pull_mapping_bundle_from_scenescape(scene_uid, client)
    parts.append(bundle_msg if bundle_ok else f"mapping bundle not recalled ({bundle_msg})")

    # Do not swap in the scene GLB when the mapping bundle is missing, unusable,
    # or failed to download — that would desync the viewer mesh from rtabmap.db.
    if not bundle_ok:
        return False, f"Downloaded from Scenescape ({', '.join(parts)})"

    # The scene mesh is the head GLB, not a copy inside the mapping zip. It is
    # in scene coordinates; the viewer applies T_scene_map to the local baseline,
    # so store it as inv(T_scene_map) · mesh like install_scene_glb_locally does.
    _log("Downloading mesh…")
    fd, downloaded = tempfile.mkstemp(suffix=".glb", prefix="scene_map_recall_")
    os.close(fd)
    try:
        client.download_map(scene_uid, downloaded)
        from handheld.glb_export.coordinate_frames import scene_glb_into_map_frame

        mgr = get_manager()
        mgr.reload_baseline_from_disk()  # pick up map_frame_align from the bundle's meta
        scene_glb_into_map_frame(downloaded, config.BASELINE_GLB, mgr.scene_frame().T_scene_map())
        parts.insert(0, "mesh recalled")
    except Exception as exc:
        log.warning("Recall: mesh download failed: %s", exc)
        parts.insert(0, f"mesh not recalled ({exc})")
    finally:
        try:
            os.remove(downloaded)
        except OSError:
            pass

    try:
        get_manager().reload_baseline_from_disk()
    except Exception as exc:
        log.warning("Recall: baseline reload failed: %s", exc)

    return True, f"Downloaded from Scenescape ({', '.join(parts)})"


def install_scene_glb_locally(*, on_progress: callable | None = None) -> tuple[bool, str]:
    """!Download the shared scene GLB and store it in the local map frame.

    Local commits refresh ``contributor.glb`` for uploads. Older maps preserve
    their own ``baseline.glb`` there before the first download. The downloaded mesh is
    rewritten with
    ``inv(T_scene_map)`` (the AprilTag alignment) before it replaces the viewer
    baseline. The scene's shared GLB is not changed.
    """

    def _log(msg):
        log.info(msg)
        if on_progress:
            on_progress(msg)

    cfg = load_scenescape_config()
    if not cfg:
        return False, "Scenescape not configured — open App Settings"

    scene_uid = (cfg.get("scene_uid") or "").strip()
    if not scene_uid:
        return False, "No scene linked — use Link to Scene first"

    client = build_scene_client(cfg)
    if not client:
        return False, "Scenescape credentials missing"

    try:
        scene = client.get_scene(scene_uid)
    except Exception as exc:
        return False, f"Linked scene not found: {exc}"
    if not scene.get("map"):
        return False, "Scene has no shared mesh to download"

    # Same trust test as publishing: a map that is not registered to the
    # scene's AprilTags would place the downloaded mesh at an arbitrary offset.
    from handheld.map_manager.apriltag_align import glb_replace_allowed
    from handheld.map_manager.apriltag_scene_align import fetch_scene_markers
    from handheld.map_manager.map_manager import get_manager

    mgr = get_manager()
    try:
        markers = fetch_scene_markers(client, scene_uid)
    except Exception as exc:
        log.warning("Could not fetch scene markers for GLB download: %s", exc)
        markers = None
    meta = dict(getattr(getattr(mgr, "_store", None), "meta", None) or {})
    allowed, why = glb_replace_allowed(meta, markers)
    log.info("Scene GLB download alignment: %s — %s", "OK" if allowed else "BLOCK", why)
    if not allowed:
        if markers:
            return (
                False,
                "Scene has AprilTags this map is not aligned to — scan the tags and save "
                "before downloading the scene mesh",
            )
        return False, why

    config.ensure_map_dir()
    contributor = os.path.join(config.MAP_DIR, "contributor.glb")
    if os.path.isfile(config.BASELINE_GLB) and not os.path.isfile(contributor):
        shutil.copy2(config.BASELINE_GLB, contributor)
        _log("Kept this device's mesh as contributor.glb")

    fd, downloaded = tempfile.mkstemp(suffix=".glb", prefix="scene_map_")
    os.close(fd)
    try:
        _log("Downloading scene mesh…")
        client.download_map(scene_uid, downloaded)
        from handheld.glb_export.coordinate_frames import scene_glb_into_map_frame

        scene_glb_into_map_frame(downloaded, config.BASELINE_GLB, mgr.scene_frame().T_scene_map())
        mgr.reload_baseline_from_disk()
    except Exception as exc:
        log.exception("install_scene_glb_locally failed")
        return False, f"Could not install the scene mesh: {exc}"
    finally:
        try:
            os.remove(downloaded)
        except OSError:
            pass

    return True, f"Scene mesh installed locally ({why})"
