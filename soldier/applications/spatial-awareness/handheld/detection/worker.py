# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Background detection loop — grab frames when idle, publish to Scenescape."""

from __future__ import annotations

import logging
import threading
import time

from handheld.camera_presence import ready_to_publish_camera
from handheld.detection import overlay
from handheld.detection.config import (
    DETECTION_CONFIG,
    config_mtime,
    load_detection_config,
    resolve_mqtt_settings,
)
from handheld.detection.detector import DetectorConfig, OpenVocabularyDetector
from handheld.detection.payload import (
    Detection,
    build_clear_objects_payload,
    build_detector_payload,
    enrich_detections_with_depth,
    utc_now_stamp,
)
from handheld.detection.pose_hold import PoseHold
from handheld.detection.ros_sources import snapshot_color
from handheld.map_manager import ros_integration as map_ros
from handheld.map_manager.scenescape_config import load_scenescape_config
from handheld.sensor_agent.mqtt_agent import MqttAgent

log = logging.getLogger(__name__)

# Pose-only publishing (detection off) follows the SLAM pose rate (/odom at
# 30 Hz); MQTT is cheap and the 3D view interpolates nothing, so a slower
# cadence looks like stutter.
_POSE_ONLY_RATE_HZ = 30.0
_POSE_ONLY_MIN_INTERVAL_S = 1.0 / _POSE_ONLY_RATE_HZ
_POSE_ONLY_TICK_S = 0.01
# Track-clear burst on stop/unlocalize. The controller's tracker clock only
# advances on incoming frames, so once the last camera goes quiet nothing
# retires its tracks or refreshes the regulated topic: keep sending empty
# frames past non_measurement_time_static (1.6 s) + max_unreliable_time (1 s).
CLEAR_DURATION_S = 2.8
CLEAR_PULSE_INTERVAL_S = 0.1
CLEAR_PULSES = int(round(CLEAR_DURATION_S / CLEAR_PULSE_INTERVAL_S))


def _optional_float(value) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out > 0 else None


class DetectionWorker:
    """!Runs open-vocabulary detection on a low-priority background thread."""

    def __init__(self):
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._busy = threading.Event()
        self._cfg_mtime: float | None = None
        self._cfg: dict | None = None
        self._detector: OpenVocabularyDetector | None = None
        self._mqtt: MqttAgent | None = None
        self._pose_hold = PoseHold()
        self._mqtt_retry_at = 0.0
        self._last_pose_warn_at = 0.0
        self._last_publish_log_at = 0.0
        self._last_pose_push = 0.0
        self._last_pose_key: bytes | None = None
        self._mqtt_scene_uid: str | None = None
        # Scene/camera pair whose pose_locked we last confirmed as unlocked.
        # Manager upgrades backfill existing cameras as locked, which would
        # ignore MQTT extrinsics until repaired.
        self._pose_unlocked_key: tuple[str, str] | None = None
        self._pose_unlocked_retry_at = 0.0
        self._reload_event = threading.Event()
        self._last_color_stamp_ns = -1
        self._live_published = False
        self._clear_thread: threading.Thread | None = None
        self._wait_started: float | None = None
        self._last_timing_log_at = 0.0
        self._mqtt_pub_lock = threading.Lock()
        self._mqtt_pub_payload: dict | None = None
        self._mqtt_pub_event = threading.Event()
        self._mqtt_pub_thread: threading.Thread | None = None
        # Publish-pipeline counters for the 10 s timing line.
        self._pub_stats = {
            "queued": 0,
            "sent": 0,
            "gated": 0,
            "no_pose": 0,
            "last_sent": 0.0,
            "max_gap": 0.0,
            "gate_ms": 0.0,
            "pose_ms": 0.0,
        }
        self._pub_stats_lock = threading.Lock()

    @staticmethod
    def _stamp_to_ns(stamp) -> int:
        return int(stamp.sec) * 1_000_000_000 + int(stamp.nanosec)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            daemon=True,
            name="detection-worker",
        )
        self._thread.start()
        self._ensure_mqtt_publisher()
        log.info("Detection worker started")

    def stop(self) -> None:
        self.publish_empty_objects("detection worker stopping")
        self._stop.set()
        self._mqtt_pub_event.set()
        self._mqtt_scene_uid = None
        self._pose_unlocked_key = None
        self._pose_unlocked_retry_at = 0.0
        self._last_pose_push = 0.0
        pub = self._mqtt_pub_thread
        if pub is not None and pub.is_alive() and threading.current_thread() is not pub:
            pub.join(timeout=1.0)
        self._mqtt_pub_thread = None
        self._disconnect_mqtt()

    def notify_config_changed(self) -> None:
        self._reload_event.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                delay = self._tick()
            except Exception:
                log.exception("Detection worker tick failed")
                delay = 0.1
            time.sleep(delay)

    def _publish_overlay(
        self,
        *,
        enabled: bool,
        running: bool,
        model_ready: bool,
        error: str | None,
        bgr,
        detections: list[Detection],
        record_fps: bool = False,
        wait_ms: float | None = None,
        infer_ms: float | None = None,
        publish_ms: float | None = None,
    ) -> None:
        h = int(bgr.shape[0]) if bgr is not None else 0
        w = int(bgr.shape[1]) if bgr is not None else 0
        overlay.update(
            enabled=enabled,
            running=running,
            model_ready=model_ready,
            error=error,
            image_width=w,
            image_height=h,
            detections=[
                {
                    "category": d.category,
                    "confidence": round(float(d.confidence), 3),
                    "x": round(float(d.x), 1),
                    "y": round(float(d.y), 1),
                    "width": round(float(d.width), 1),
                    "height": round(float(d.height), 1),
                    "distance": None if d.distance is None else round(float(d.distance), 2),
                }
                for d in detections
            ],
            record_fps=record_fps,
            wait_ms=wait_ms,
            infer_ms=infer_ms,
            publish_ms=publish_ms,
        )

    def _tick(self) -> float:
        if self._reload_event.is_set():
            self._cfg_mtime = None
            self._reload_event.clear()

        self._reload_config_if_changed()
        cfg = self._cfg or load_detection_config()
        enabled = bool(cfg.get("enabled"))
        from handheld.detection.ros_sources import set_active as set_color_active

        set_color_active(enabled)

        if not enabled:
            overlay.set_enabled_flag(False)
            self._last_color_stamp_ns = -1
            # Mapping and localization still move the camera in Scenescape. Detection
            # is optional; the pose message carries an empty objects map.
            if self._slam_running():
                self._publish_pose_only(cfg)
                self._log_timing(0.0, 0.0, 0.0, 0)
                return _POSE_ONLY_TICK_S
            self.publish_empty_objects("detections disabled")
            self._disconnect_mqtt()
            return 0.5

        overlay.set_enabled_flag(True)

        if not self._ensure_detector(cfg):
            self._publish_overlay(
                enabled=True,
                running=False,
                model_ready=False,
                error="Detection model not loaded (install ultralytics + openvino)",
                bgr=None,
                detections=[],
            )
            if self._slam_running():
                self._publish_pose_only(cfg)
            return 5.0

        if self._busy.is_set():
            return 0.01

        bgr, color_stamp = snapshot_color(min_stamp_ns=self._last_color_stamp_ns)
        if bgr is None or color_stamp is None:
            # No newer colour frame yet — keep the last overlay (boxes + FPS) visible
            # instead of clearing it, so a slow / low-FPS colour stream doesn't make
            # the detections flash on and off between frames.
            if self._wait_started is None:
                self._wait_started = time.monotonic()
            return 0.01
        wait_ms = 0.0
        if self._wait_started is not None:
            wait_ms = (time.monotonic() - self._wait_started) * 1000.0
            self._wait_started = None
        self._last_color_stamp_ns = self._stamp_to_ns(color_stamp)

        depth_m, depth_stamp = map_ros.snapshot_depth()
        stamp = color_stamp
        if depth_stamp is not None:
            c_sec = color_stamp.sec + color_stamp.nanosec * 1e-9
            d_sec = depth_stamp.sec + depth_stamp.nanosec * 1e-9
            if abs(c_sec - d_sec) > 0.15:
                log.debug("detection: colour/depth stamp skew %.0f ms", abs(c_sec - d_sec) * 1000)

        self._busy.set()
        try:
            infer_t0 = time.monotonic()
            detections = self._detector.detect(bgr)
            if depth_m is not None:
                detections = enrich_detections_with_depth(
                    detections,
                    depth_m,
                    ranging=cfg.get("ranging"),
                )
            infer_ms = (time.monotonic() - infer_t0) * 1000.0
            self._publish_overlay(
                enabled=True,
                running=True,
                model_ready=True,
                error=None,
                bgr=bgr,
                detections=detections,
                record_fps=True,
                wait_ms=wait_ms,
                infer_ms=infer_ms,
            )

            publish_t0 = time.monotonic()
            if cfg.get("publish_mqtt", True):
                # Publish every processed frame while localized — empty per-class objects
                # arrays included — so analytics gets per-frame quaternion extrinsics
                # (live pose) and can retire tracks.  _publish_scenescape gates on
                # proper localization.
                self._publish_scenescape(cfg, stamp, detections)
            publish_ms = (time.monotonic() - publish_t0) * 1000.0
            overlay.set_timing(publish_ms=publish_ms)
            self._log_timing(wait_ms, infer_ms, publish_ms, len(detections))
            log.debug("Detection: %d object(s)", len(detections))
        finally:
            self._busy.clear()

        return 0.0

    def _log_timing(
        self,
        wait_ms: float,
        infer_ms: float,
        publish_ms: float,
        n_obj: int,
    ) -> None:
        now = time.monotonic()
        if now - self._last_timing_log_at < 10.0:
            return
        self._last_timing_log_at = now
        fps = overlay.snapshot().get("fps") or 0.0
        with self._pub_stats_lock:
            s = dict(self._pub_stats)
            for k in ("queued", "sent", "gated", "no_pose", "max_gap", "gate_ms", "pose_ms"):
                self._pub_stats[k] = 0 if k not in ("max_gap", "gate_ms", "pose_ms") else 0.0
        log.info(
            "Detection cycle %.1f fps (wait=%.0fms infer=%.0fms publish=%.0fms, %d object(s)) "
            "mqtt: queued=%d sent=%d gated=%d no_pose=%d max_gap=%.0fms "
            "gate_max=%.0fms pose_max=%.0fms",
            float(fps),
            wait_ms,
            infer_ms,
            publish_ms,
            n_obj,
            s["queued"],
            s["sent"],
            s["gated"],
            s["no_pose"],
            s["max_gap"] * 1000,
            s["gate_ms"],
            s["pose_ms"],
        )

    def _publish_scenescape(
        self,
        cfg: dict,
        stamp,
        detections: list[Detection],
    ) -> None:
        """!Publish a detector frame while SLAM is running, or once tracking is locked.

        Mapping publishes the live odom pose before the first loop closure. An idle
        session still waits for a confirmed localization so a stale pose is not sent.
        """
        t0 = time.monotonic()
        ready = self._scene_ready_to_publish()
        self._note_pub("gate_ms", (time.monotonic() - t0) * 1000)
        if not ready:
            self._note_pub("gated")
            now = time.monotonic()
            if now - self._last_pose_warn_at >= 10.0:
                self._last_pose_warn_at = now
                log.info(
                    "Detection: not localized to scene — withholding publish until SLAM relocalizes"
                )
            self.publish_empty_objects("localization inactive")
            return

        t0 = time.monotonic()
        scene_T_optical = map_ros.snapshot_scene_T_optical(stamp)
        self._note_pub("pose_ms", (time.monotonic() - t0) * 1000)
        if scene_T_optical is None:
            self._note_pub("no_pose")
            return

        if not self._ensure_mqtt(cfg):
            now = time.monotonic()
            if now - self._last_pose_warn_at >= 10.0:
                self._last_pose_warn_at = now
                log.warning("Detection: MQTT broker unavailable — overlay only")
            return

        optics = self._live_optics()
        payload = build_detector_payload(
            camera_id=self._camera_id(cfg),
            stamp=stamp,
            detections=detections,
            scene_T_optical=scene_T_optical,
            tracked_classes=list(cfg.get("classes") or []),
            ttl_s=_optional_float(cfg.get("ttl_s")),
            intrinsics=optics,
        )
        detector_fps = overlay.snapshot().get("fps")
        if isinstance(detector_fps, (int, float)) and detector_fps > 0:
            payload["rate"] = float(detector_fps)
        # Never block inference on TLS/MQTT — a remote broker write was ~500 ms
        # per frame and dropped detection to ~2 fps while localized.
        self._queue_camera_payload(payload)
        self._live_published = True

        now = time.monotonic()
        if now - self._last_publish_log_at >= 10.0:
            self._last_publish_log_at = now
            n_obj = sum(len(v) for v in payload.get("objects", {}).values())
            n_cat = len(payload.get("objects") or {})
            log.info(
                "Detection MQTT → scenescape/data/camera/%s "
                "(%d object(s) in %d class(es), localized)",
                payload["id"],
                n_obj,
                n_cat,
            )

    def publish_empty_objects(self, reason: str) -> None:
        """!Pulse detector frames with no objects until Scenescape retires this camera's tracks.

        Runs on its own thread so scene close does not stall; the thread keeps the
        MQTT client alive until the last pulse and stops early if live detections
        resume.
        """
        if not self._live_published:
            return
        cfg = self._cfg or load_detection_config()
        if not cfg.get("publish_mqtt", True):
            self._live_published = False
            return
        if not self._ensure_mqtt(cfg):
            log.warning("Detection: cannot publish empty objects (%s) — MQTT unavailable", reason)
            return
        pose = None
        try:
            pose = map_ros.snapshot_scene_T_optical(None)
        except Exception:
            pose = None
        self._live_published = False
        client = self._mqtt
        camera_id = self._camera_id(cfg)

        def _burst():
            sent = 0
            try:
                for i in range(CLEAR_PULSES):
                    if self._live_published:
                        break
                    client.publish_camera(
                        build_clear_objects_payload(camera_id=camera_id, scene_T_optical=pose),
                        qos=1,
                    )
                    sent += 1
                    if i + 1 < CLEAR_PULSES:
                        time.sleep(CLEAR_PULSE_INTERVAL_S)
                log.info("Detection MQTT empty objects ×%d → expire tracks (%s)", sent, reason)
            except Exception as exc:
                log.warning("Detection: empty-objects publish failed (%s): %s", reason, exc)
            finally:
                if self._mqtt is not client:
                    # The worker let go of this client while we were still using it.
                    try:
                        client.disconnect()
                    except Exception:
                        pass

        self._clear_thread = threading.Thread(
            target=_burst, daemon=True, name="detection-track-clear"
        )
        self._clear_thread.start()

    def _disconnect_mqtt(self) -> None:
        self._mqtt_scene_uid = None
        self._pose_unlocked_key = None
        self._pose_unlocked_retry_at = 0.0
        client = self._mqtt
        self._mqtt = None
        if client is None:
            return
        clear = getattr(self, "_clear_thread", None)
        if clear is not None and clear.is_alive():
            return  # the clear burst disconnects it after its last pulse
        try:
            client.disconnect()
        except Exception:
            pass

    def _ensure_mqtt_publisher(self) -> None:
        t = self._mqtt_pub_thread
        if t is not None and t.is_alive():
            return
        self._mqtt_pub_thread = threading.Thread(
            target=self._mqtt_publisher_loop,
            daemon=True,
            name="detection-mqtt",
        )
        self._mqtt_pub_thread.start()

    def _note_pub(self, key: str, value: float | None = None) -> None:
        with self._pub_stats_lock:
            if value is None:
                self._pub_stats[key] += 1
            else:
                self._pub_stats[key] = max(self._pub_stats[key], value)

    def _queue_camera_payload(self, payload: dict) -> None:
        """!Keep only the latest detector frame so a slow broker cannot stall inference."""
        self._ensure_mqtt_publisher()
        self._note_pub("queued")
        with self._mqtt_pub_lock:
            self._mqtt_pub_payload = payload
        self._mqtt_pub_event.set()

    def _mqtt_publisher_loop(self) -> None:
        while not self._stop.is_set():
            self._mqtt_pub_event.wait(timeout=0.2)
            self._mqtt_pub_event.clear()
            with self._mqtt_pub_lock:
                payload = self._mqtt_pub_payload
                self._mqtt_pub_payload = None
            if payload is None:
                continue
            mqtt = self._mqtt
            if mqtt is None:
                continue
            try:
                mqtt.publish_camera(payload)
                now = time.monotonic()
                with self._pub_stats_lock:
                    if self._pub_stats["last_sent"]:
                        self._pub_stats["max_gap"] = max(
                            self._pub_stats["max_gap"], now - self._pub_stats["last_sent"]
                        )
                    self._pub_stats["last_sent"] = now
                    self._pub_stats["sent"] += 1
            except Exception:
                log.warning("Detection: MQTT camera publish failed", exc_info=True)

    @staticmethod
    def _camera_id(cfg: dict) -> str:
        from handheld.app_settings import load_app_settings

        settings_id = str(load_app_settings().get("camera_id") or "").strip()
        cfg_id = str((cfg or {}).get("camera_id") or "").strip()
        return settings_id or cfg_id or "handheld-01"

    def _slam_running(self) -> bool:
        try:
            from handheld.map_manager.map_manager import get_manager

            return bool(get_manager().slam_running)
        except Exception:
            return False

    def _publish_pose_only(self, cfg: dict) -> None:
        """!Publish the scene pose with empty per-class object arrays while SLAM runs.

        With ``pose_locked=false``, Analytics applies MQTT ``extrinsics`` as the
        camera's live pose and republishes it on the regulated scene topic as a
        quaternion. Empty per-class ``objects`` keep track retirement moving;
        omitting ``objects`` entirely would skip the observation path that updates
        live pose.
        """
        now = time.monotonic()
        if now - self._last_pose_push < _POSE_ONLY_MIN_INTERVAL_S:
            return
        if not self._scene_ready_to_publish():
            return
        if not self._ensure_mqtt(cfg):
            return
        try:
            pose = map_ros.snapshot_scene_T_optical(None)
        except Exception:
            pose = None
        if pose is None:
            return
        # Same pose as last time means no new SLAM frame yet; don't fake a rate.
        key = pose.tobytes()
        if key == self._last_pose_key:
            return
        self._last_pose_key = key
        self._last_pose_push = now
        payload = build_detector_payload(
            camera_id=self._camera_id(cfg),
            stamp=utc_now_stamp(),
            detections=[],
            scene_T_optical=pose,
            tracked_classes=list(cfg.get("classes") or []) or ["person"],
            intrinsics=self._live_optics(),
        )
        payload["rate"] = _POSE_ONLY_RATE_HZ
        self._queue_camera_payload(payload)
        self._live_published = True

    @staticmethod
    def _live_optics() -> dict | None:
        """!RealSense intrinsics + frame size for ephemeral MQTT optics."""
        try:
            from handheld.map_manager.map_manager import get_manager

            raw = get_manager().camera_intrinsics()
        except Exception:
            return None
        if raw is None:
            return None
        width, height, fx, fy, cx, cy = raw
        return {
            "width": int(width),
            "height": int(height),
            "fx": float(fx),
            "fy": float(fy),
            "cx": float(cx),
            "cy": float(cy),
        }

    @staticmethod
    def _scene_ready_to_publish() -> bool:
        try:
            from handheld.map_manager.map_manager import get_manager

            mgr = get_manager()
            slam_running = bool(mgr.slam_running)
            loc_state = mgr.loc_state
        except Exception:
            slam_running = False
            loc_state = "idle"
        try:
            map_ready = bool(map_ros.map_localization_ready())
        except Exception:
            map_ready = False
        return ready_to_publish_camera(slam_running, loc_state, map_ready)

    def _reload_config_if_changed(self) -> None:
        mtime = config_mtime()
        if mtime is None:
            self._cfg = load_detection_config()
            self._cfg_mtime = None
            return
        if self._cfg_mtime is not None and mtime == self._cfg_mtime:
            return

        self._cfg = load_detection_config()
        self._cfg_mtime = mtime
        new_classes = list(self._cfg.get("classes") or [])
        if self._detector is not None and list(self._detector.classes) != new_classes:
            log.info("Detection classes changed — reloading model")
            self._detector = None
        if not self._cfg.get("enabled"):
            self._detector = None
            self._pose_hold.reset()
            self._last_pose_push = 0.0
        log.info(
            "Detection config loaded (enabled=%s, classes=%d)",
            bool(self._cfg.get("enabled")),
            len(self._cfg.get("classes") or []),
        )

    def _ensure_detector(self, cfg: dict) -> bool:
        if self._detector is not None:
            return True
        try:
            self._detector = OpenVocabularyDetector(
                DetectorConfig(
                    model=str(cfg.get("model") or "yolov8s-worldv2.pt"),
                    model_path=cfg.get("model_path"),
                    device=str(cfg.get("device") or "GPU"),
                    confidence=float(cfg.get("confidence") or 0.25),
                    imgsz=int(cfg.get("imgsz") or 640),
                    classes=list(cfg.get("classes") or []),
                )
            )
            return True
        except Exception as exc:
            log.warning("Detection model unavailable: %s", exc)
            self._detector = None
            return False

    def _ensure_camera_unlocked(self, cfg: dict, scene_uid: str) -> None:
        """!Make sure this handheld camera accepts MQTT live extrinsics.

        Scenescape's pose_locked migration backfills existing cameras as locked.
        Without a repair, regulated pose stays frozen at the stored calibration
        even though we keep publishing ``extrinsics``.

        Failures use the same style of cooldown as MQTT connect retries so a
        down manager cannot turn every detection publish into a REST storm.
        """
        camera_id = self._camera_id(cfg)
        key = (scene_uid, camera_id)
        if self._pose_unlocked_key == key:
            return
        now = time.monotonic()
        if now < self._pose_unlocked_retry_at:
            return
        try:
            from handheld.detection.pose import POSE_UNLOCKED
            from handheld.map_manager.scenescape_config import build_scene_client

            ss_cfg = load_scenescape_config() or {}
            client = build_scene_client(ss_cfg)
            if client is None:
                self._pose_unlocked_retry_at = now + 5.0
                return
            client.ensure_camera_pose_locked(
                scene_uid=scene_uid,
                sensor_id=camera_id,
                pose_locked=POSE_UNLOCKED,
            )
            self._pose_unlocked_key = key
            self._pose_unlocked_retry_at = 0.0
        except Exception as exc:
            self._pose_unlocked_retry_at = now + 5.0
            log.warning(
                "Detection: could not set pose_locked=false for %s: %s",
                camera_id,
                exc,
            )

    def _ensure_mqtt(self, cfg: dict) -> bool:
        # Require a linked scene before opening any broker connection.
        ss_cfg = load_scenescape_config()
        scene_uid = (ss_cfg.get("scene_uid") or "").strip() if ss_cfg else ""
        if not scene_uid:
            if self._mqtt is not None:
                try:
                    self._mqtt.disconnect()
                except Exception:
                    pass
                self._mqtt = None
                self._mqtt_scene_uid = None
                self._pose_unlocked_key = None
                self._pose_unlocked_retry_at = 0.0
            return False

        if self._mqtt is not None:
            if self._mqtt.connected or self._mqtt.wait_connected(0.05):
                if scene_uid != self._mqtt_scene_uid:
                    self._mqtt.bind_scene(scene_uid)
                    self._mqtt_scene_uid = scene_uid
                    self._pose_unlocked_key = None
                    self._pose_unlocked_retry_at = 0.0
                self._ensure_camera_unlocked(cfg, scene_uid)
                return True
            try:
                self._mqtt.disconnect()
            except Exception:
                pass
            self._mqtt = None
            self._pose_unlocked_key = None
            self._pose_unlocked_retry_at = 0.0

        now = time.monotonic()
        if now < self._mqtt_retry_at:
            return False

        host, port, ca_cert = resolve_mqtt_settings(cfg)
        if not host:
            return False

        try:
            from handheld.detection.config import resolve_mqtt_options

            agent = MqttAgent(host, port, ca_cert=ca_cert, **resolve_mqtt_options(cfg))
            agent.connect()
            agent.bind_scene(scene_uid)
            self._mqtt_scene_uid = scene_uid
            self._mqtt = agent
            self._ensure_camera_unlocked(cfg, scene_uid)
            return True
        except Exception as exc:
            self._mqtt_retry_at = now + 5.0
            log.warning("Detection MQTT connect failed: %s", exc)
            self._mqtt = None
            return False


_worker: DetectionWorker | None = None


def notify_config_changed() -> None:
    if _worker is not None:
        _worker.notify_config_changed()


def notify_objects_cleared(reason: str = "cleared") -> None:
    """!Expire Scenescape tracks if this process recently published detections."""
    if _worker is not None:
        _worker.publish_empty_objects(reason)


def start_worker() -> DetectionWorker:
    """!Start the process-wide detection worker."""
    global _worker
    if _worker is None:
        _worker = DetectionWorker()
    _worker.start()
    return _worker


def stop_worker() -> None:
    global _worker
    if _worker is not None:
        _worker.stop()
        _worker = None


def start(node) -> None:
    """!Attach ROS colour subscription and start the background worker."""
    cfg = load_detection_config()
    from handheld.detection.ros_sources import set_active as set_color_active
    from handheld.detection.ros_sources import start as start_color

    start_color(node, str(cfg.get("color_topic") or "/camera/camera/color/image_raw"))
    set_color_active(bool(cfg.get("enabled")))
    overlay.set_enabled_flag(bool(cfg.get("enabled")))
    start_worker()
    log.info(
        "Detection ready — toggle in UI or set enabled in %s",
        DETECTION_CONFIG,
    )
