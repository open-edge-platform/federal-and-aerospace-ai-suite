# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!ROS subscriptions — session keyframes, RTAB cloud preview, floor cal, AprilTag."""

import logging
import threading
import time

import numpy as np

from handheld.map_manager import config
from handheld.map_manager.cloud_points import pointcloud2_to_map_xyz_rgb
from handheld.map_manager.map_manager import get_manager
from handheld.map_manager.tf_utils import lookup_map_T_optical
from handheld.ros.msg_data import as_numpy_uint8
from handheld.ui.notify import user_notice

log = logging.getLogger(__name__)

_map_T_odom = np.eye(4, dtype=np.float64)
_odom_T_cam = np.eye(4, dtype=np.float64)
_odom_at = 0.0
_ODOM_MAX_AGE_S = 1.0
_have_map_T_odom = False
_intrinsic_set = False
_inliers = 0
_odom_lost = True
_last_ref_id = -1
_latest_depth_m: np.ndarray | None = None
_latest_depth_stamp = None
_latest_depth_at = 0.0
_DEPTH_MAX_AGE_S = 1.5
_tf_ok_count = 0
_tf_fail_count = 0
_loop_closure_count = 0  # incremented when LC is accepted (for UI LED)
_bundle_adjustment_count = 0  # incremented when BA runs (for UI LED)
_working_memory_empty = False  # last keyframe reported wm_state length 0
_stats_keys_dumped = False
_lock = threading.Lock()
_tf_buffer = None
_ros_node = None

_LINK_T_OPTICAL = np.array(
    [
        [0, 0, 1, 0],
        [-1, 0, 0, 0],
        [0, -1, 0, 0],
        [0, 0, 0, 1],
    ],
    dtype=np.float64,
)


def _fmt(v) -> str:
    """!Compact formatter for optional RTAB-Map stat floats ('—' when absent)."""
    if v is None:
        return "—"
    return f"{v:.3g}" if isinstance(v, float) else str(v)


def _quat_to_matrix(x: float, y: float, z: float, w: float) -> np.ndarray:
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return np.array(
        [
            [1 - 2 * (yy + zz), 2 * (xy - wz), 2 * (xz + wy)],
            [2 * (xy + wz), 1 - 2 * (xx + zz), 2 * (yz - wx)],
            [2 * (xz - wy), 2 * (yz + wx), 1 - 2 * (xx + yy)],
        ],
        dtype=np.float64,
    )


def _pose_to_matrix(pos, quat) -> np.ndarray:
    m = np.eye(4, dtype=np.float64)
    m[:3, :3] = _quat_to_matrix(quat[0], quat[1], quat[2], quat[3])
    m[:3, 3] = [pos[0], pos[1], pos[2]]
    return m


def _compose(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return a @ b


def _quality_ok() -> bool:
    with _lock:
        return (not _odom_lost) and _inliers >= config.MIN_INLIERS


def _fallback_map_T_optical() -> np.ndarray | None:
    with _lock:
        if not _have_map_T_odom:
            return None
        return _compose(_compose(_map_T_odom, _odom_T_cam), _LINK_T_OPTICAL)


def _resolve_map_T_optical(tf_buffer, stamp, node) -> np.ndarray | None:
    global _tf_ok_count, _tf_fail_count
    pose = lookup_map_T_optical(tf_buffer, stamp, node)
    if pose is not None:
        _tf_ok_count += 1
        return pose
    _tf_fail_count += 1
    # Only log if failures persist beyond session startup; single initial failure is expected.
    if _tf_fail_count > 1 and _tf_fail_count % 50 == 0:
        log.warning(
            "map_manager: TF map→optical lookup failed (%d×) — using odom fallback",
            _tf_fail_count,
        )
    return _fallback_map_T_optical()


def intrinsics_ready() -> bool:
    """!True once camera_info has been received."""
    with _lock:
        return _intrinsic_set


def localization_ready() -> bool:
    """!True when visual odometry reports enough inliers and is not lost."""
    return _quality_ok()


def map_localization_ready() -> bool:
    """!True when RTAB-Map has localized to the saved baseline map.

    Indicates a successful loop closure and map→odom transform availability.
    This is a stricter gate than visual odometry tracking: proves we're aligned
    with the saved map frame, not just tracking locally."""
    with _lock:
        return _have_map_T_odom and not _odom_lost


def get_event_counters() -> dict[str, int]:
    """!Return UI event counters for loop closures, bundle adjustments, and WM."""
    with _lock:
        return {
            "loop_closure_count": _loop_closure_count,
            "bundle_adjustment_count": _bundle_adjustment_count,
            "working_memory_empty": int(_working_memory_empty),
        }


def snapshot_depth():
    """!Return (depth_m, stamp) copies of the latest aligned depth frame.

    A frame older than ``_DEPTH_MAX_AGE_S`` is treated as missing. The depth
    topic can stay advertised after the RealSense depth module stops, and
    floor calibration would otherwise keep scoring that stale image.
    """
    with _lock:
        if _latest_depth_m is None or _latest_depth_stamp is None:
            return None, None
        if time.monotonic() - _latest_depth_at > _DEPTH_MAX_AGE_S:
            return None, None
        return _latest_depth_m.copy(), _latest_depth_stamp


def snapshot_map_T_optical_slam(stamp):
    """!Return raw SLAM map→optical 4×4 (no baseline alignment applied).

    ``stamp is None`` still queries the TF buffer for the latest sample (timeout 0)
    before the odom-chain fallback.  Skipping TF here made floor calibration lock
    a plane in the odom frame, which is wrong once map→odom exists.
    """
    if _tf_buffer is None or _ros_node is None:
        return _fallback_map_T_optical()
    if stamp is None:
        from types import SimpleNamespace

        stamp = SimpleNamespace(sec=0, nanosec=0)
    return _resolve_map_T_optical(_tf_buffer, stamp, _ros_node)


def _odom_T_optical_direct() -> np.ndarray:
    """!Return odom→optical using latest /odom pose — works before map→odom exists.

    At scan start odom≡map so this is a valid reference-frame proxy for floor cal.
    Falls back to the fixed optical-frame identity when no /odom message has arrived yet."""
    with _lock:
        return _compose(_odom_T_cam, _LINK_T_OPTICAL)


def odom_fresh() -> bool:
    """!True when the SLAM backend published /odom within the last second.

    Without this, floor calibration can finish on the identity fallback before
    SLAM has defined the map frame."""
    with _lock:
        return _odom_at > 0.0 and time.monotonic() - _odom_at <= _ODOM_MAX_AGE_S


def snapshot_scene_T_optical(stamp):
    """!Return scene→optical 4×4 (``T_scene_map @ T_map_optical``), or None."""
    pose = snapshot_map_T_optical_slam(stamp)
    if pose is None:
        return None
    return get_manager().map_to_scene_pose(pose)


def snapshot_map_T_optical(stamp):
    """!Deprecated name — prefer :func:`snapshot_scene_T_optical`."""
    return snapshot_scene_T_optical(stamp)


_APRILTAG_LIVE_HZ = 5.0
_apriltag_tick_state = {"last_mono": 0.0, "cleared_idle": False}


def _observe_apriltags(bgr, map_T_optical) -> None:
    """!Detect AprilTags and accumulate map-frame centers for scene alignment."""
    try:
        from handheld.map_manager.apriltag_detector import detect_tags_bgr
        from handheld.map_manager.tag_observations import get_tag_store
    except Exception as exc:
        log.debug("AprilTag observe import failed: %s", exc)
        return
    mgr = get_manager()
    intr = mgr.camera_intrinsics()
    if intr is None:
        return
    _w, _h, fx, fy, cx, cy = intr
    tag_size = float(getattr(mgr, "apriltag_size_m", None) or 0.162)
    try:
        dets = detect_tags_bgr(
            bgr,
            map_T_optical=map_T_optical,
            fx=fx,
            fy=fy,
            cx=cx,
            cy=cy,
            tag_size_m=tag_size,
        )
    except Exception as exc:
        log.debug("AprilTag detect failed: %s", exc)
        return
    h, w = int(bgr.shape[0]), int(bgr.shape[1])
    get_tag_store().ingest(
        dets,
        image_width=w,
        image_height=h,
        map_T_optical=map_T_optical,
    )
    if dets:
        now = time.monotonic()
        last = float(getattr(_observe_apriltags, "_last_log", 0.0))
        if now - last >= 1.0:
            _observe_apriltags._last_log = now
            log.info(
                "AprilTag HUD: %s",
                ", ".join(f"{d.tag_id}{'+' if d.localized else '?'}" for d in dets),
            )


def start(node, pose_node=None) -> None:
    """!Attach map-manager ROS subscriptions to an existing rclpy node.

    @param pose_node  Optional node spun by its own executor for the latency-
                      critical pose path (TF listener and /odom).
                      The bridge node's executor also runs depth decoding,
                      cloud_map ingestion, the IMU stream and the AprilTag timer;
                      when those callbacks take hundreds of milliseconds the TF
                      buffer only refreshes in bursts and the published camera
                      pose stutters.
                      Falls back to ``node`` when omitted.
    """
    global _tf_buffer, _ros_node
    mgr = get_manager()
    if pose_node is None:
        pose_node = node
    try:
        from nav_msgs.msg import Odometry
        from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
        from sensor_msgs.msg import CameraInfo, Image, PointCloud2
        from tf2_msgs.msg import TFMessage
        from tf2_ros.buffer import Buffer
        from tf2_ros.transform_listener import TransformListener
    except ImportError:
        log.warning("map_manager ROS deps missing — integration disabled")
        return

    tf_buffer = Buffer()
    # spin_thread MUST be False: main.py already drives each node with its own
    # executor.  spin_thread=True would add the SAME node to a second (internal)
    # executor and spin it from a dedicated thread — two executors servicing one
    # node.  Once SLAM starts publishing /tf (map→odom) both executors wake to
    # process the same node concurrently and rcl aborts the process with
    # "terminate called without an active exception".  The listener lives on the
    # pose node so TF is serviced independently of the heavy bridge callbacks;
    # tf2's BufferCore is mutex-protected, so zero-timeout lookups from other
    # threads (IMU/floor-cal callbacks, detection worker) are safe.
    TransformListener(tf_buffer, pose_node, spin_thread=False)
    _tf_buffer = tf_buffer
    _ros_node = pose_node

    sensor_qos = QoSProfile(
        reliability=ReliabilityPolicy.BEST_EFFORT,
        durability=DurabilityPolicy.VOLATILE,
        history=HistoryPolicy.KEEP_LAST,
        depth=1,
    )

    def _on_camera_info(msg: CameraInfo):
        global _intrinsic_set
        k = msg.k
        if len(k) < 9 or msg.width == 0 or msg.height == 0:
            return
        mgr.set_camera_intrinsic(
            msg.width,
            msg.height,
            float(k[0]),
            float(k[4]),
            float(k[2]),
            float(k[5]),
        )
        _intrinsic_set = True

    def _on_depth(msg: Image):
        """!Buffer latest depth for floor calibration."""
        global _latest_depth_m, _latest_depth_stamp, _latest_depth_at
        if msg.encoding not in ("16UC1", "mono16"):
            log.debug("map_manager: skipping depth encoding %s", msg.encoding)
            return
        try:
            depth = np.frombuffer(
                as_numpy_uint8(msg.data),
                dtype=np.uint16,
            ).reshape(msg.height, msg.width)
        except Exception as exc:
            log.warning("map_manager: depth frame decode failed: %s", exc)
            return
        with _lock:
            _latest_depth_m = depth.astype(np.float32) / 1000.0
            _latest_depth_stamp = msg.header.stamp
            _latest_depth_at = time.monotonic()

    def _on_keyframe_capture(ref_id, tf_buffer, node):
        """!Save RGB + pose prior for offline MapAnything reconstruction."""
        from handheld.detection.ros_sources import snapshot_color
        from handheld.map_manager.session_recorder import get_recorder

        if not get_recorder().active:
            return
        if not _quality_ok():
            return
        bgr, stamp = snapshot_color()
        if bgr is None or stamp is None:
            return
        # Prefer map→optical TF; fall back to odom chain when map frame not yet available
        map_T_optical = _resolve_map_T_optical(tf_buffer, stamp, node)
        if map_T_optical is None:
            map_T_optical = _odom_T_optical_direct()
        if map_T_optical is None:
            return
        get_recorder().save_keyframe(ref_id, bgr, stamp, map_T_optical)

    def _on_apriltag_live_tick():
        """!Live RGB AprilTag HUD (~5 Hz) while mapping (or awaiting mapping after floor cal)."""
        mgr_local = get_manager()
        floor = mgr_local.floor_cal_status()
        # slam_running is cleared before a mesh export so tag detection does not
        # keep a core busy while Poisson reconstruction runs.
        want_tags = bool(mgr_local.slam_running) and (
            bool(mgr_local.mapping_enabled)
            or bool(floor.get("pending_mapping") and floor.get("state") == "scanning")
        )
        if not want_tags:
            if not _apriltag_tick_state["cleared_idle"]:
                try:
                    from handheld.map_manager.tag_observations import get_tag_store

                    get_tag_store().ingest([], image_width=0, image_height=0)
                except Exception:
                    pass
                _apriltag_tick_state["cleared_idle"] = True
            return
        _apriltag_tick_state["cleared_idle"] = False
        now = time.monotonic()
        min_dt = 1.0 / max(_APRILTAG_LIVE_HZ, 1.0)
        if now - _apriltag_tick_state["last_mono"] < min_dt:
            return
        if not _intrinsic_set:
            return
        from handheld.detection.ros_sources import snapshot_color

        bgr, stamp = snapshot_color()
        if bgr is None or stamp is None:
            return
        map_T_optical = _resolve_map_T_optical(tf_buffer, stamp, node)
        if map_T_optical is None:
            map_T_optical = _odom_T_optical_direct()
        if map_T_optical is None:
            return
        _apriltag_tick_state["last_mono"] = now
        _observe_apriltags(bgr, map_T_optical)

    def _on_info(msg):
        global _last_ref_id, _stats_keys_dumped
        ref_id = int(getattr(msg, "ref_id", -1))
        lc_id = int(getattr(msg, "loop_closure_id", 0))
        is_new_kf = ref_id >= 0 and ref_id != _last_ref_id

        # Parse the (relatively costly) stats map only when there is something to
        # report — an accepted loop closure or a brand-new keyframe.  RTAB-Map emits
        # many intermediate Info messages between keyframes; skipping them keeps this
        # callback cheap.  Keys are "Category/Name/unit"; match by substring so a
        # unit-suffix change between versions doesn't silently drop a value.
        if lc_id > 0 or is_new_kf:
            wm_size = len(getattr(msg, "wm_state", []) or [])
            skeys = list(getattr(msg, "stats_keys", []) or [])
            svals = list(getattr(msg, "stats_values", []) or [])
            stats = dict(zip(skeys, svals))

            def _stat(substr):
                for k, v in stats.items():
                    if substr in k:
                        return v
                return None

            # One-time: dump the loop/proximity stat keys this RTAB-Map build publishes.
            if not _stats_keys_dumped and stats:
                relevant = sorted(
                    k
                    for k in stats
                    if any(s in k for s in ("Loop", "Proximity", "Neighbor", "Memory"))
                )
                log.info("rtabmap available loop/proximity stat keys: %s", relevant)
                _stats_keys_dumped = True

            with _lock:
                global _working_memory_empty
                _working_memory_empty = wm_size == 0
            if lc_id > 0:
                global _loop_closure_count
                _loop_closure_count += 1
                log.info(
                    "rtabmap LOOP CLOSURE ACCEPTED: ref_id=%d node=%d wm=%d "
                    "hyp_val=%s matches=%s inliers=%s",
                    ref_id,
                    lc_id,
                    wm_size,
                    _fmt(_stat("Loop/Highest_hypothesis_value")),
                    _fmt(_stat("Loop/Visual_matches")),
                    _fmt(_stat("Loop/Visual_inliers")),
                )
            elif wm_size == 0:
                log.warning(
                    "rtabmap: wm=0 — Working Memory empty; loop closure cannot fire "
                    "(check Mem/InitWMWithAllNodes and database_path)",
                )
            elif config.LOOP_DIAG_VERBOSE:
                # Full per-keyframe trace for a diagnostic loop walk.  Read it as:
                #   hyp low + inliers=—        → BoW found nothing (place not recognised)
                #   hyp ok  + inliers 0        → PnP/RANSAC failed (bad/absent depth)
                #   hyp ok  + inliers just <15 → rejected only by Vis/MinInliers gate
                #   prox=—                     → proximity detection not engaging
                lk_vals = list(getattr(msg, "likelihood_values", []) or [])
                best_bow = max(lk_vals) if lk_vals else 0.0
                log.info(
                    "rtabmap reloc: ref_id=%d wm=%d best_bow=%.3f hyp=%s/%s "
                    "matches=%s inliers=%s rejected=%s opt_err=%s prox=%s/%s",
                    ref_id,
                    wm_size,
                    best_bow,
                    _fmt(_stat("Loop/Highest_hypothesis_id")),
                    _fmt(_stat("Loop/Highest_hypothesis_value")),
                    _fmt(_stat("Loop/Visual_matches")),
                    _fmt(_stat("Loop/Visual_inliers")),
                    _fmt(_stat("Loop/RejectedHypothesis")),
                    _fmt(_stat("Loop/Optimization_error")),
                    _fmt(_stat("Proximity/Space_last_detection_id")),
                    _fmt(_stat("Proximity/Space_paths")),
                )
            else:
                # Non-verbose: only surface keyframes that had a real (but rejected)
                # hypothesis — the interesting near-misses — and stay silent otherwise.
                hyp_id = _stat("Loop/Highest_hypothesis_id")
                if hyp_id and hyp_id > 0:
                    log.info(
                        "rtabmap reloc attempt: ref_id=%d wm=%d hyp_node=%d hyp_val=%s "
                        "matches=%s inliers=%s rejected=%s opt_err=%s",
                        ref_id,
                        wm_size,
                        int(hyp_id),
                        _fmt(_stat("Loop/Highest_hypothesis_value")),
                        _fmt(_stat("Loop/Visual_matches")),
                        _fmt(_stat("Loop/Visual_inliers")),
                        _fmt(_stat("Loop/RejectedHypothesis")),
                        _fmt(_stat("Loop/Optimization_error")),
                    )

        if not is_new_kf:
            return
        _last_ref_id = ref_id
        log.debug("map_manager: RTAB-Map keyframe ref_id=%d → session capture", ref_id)
        _on_keyframe_capture(ref_id, tf_buffer, node)

    def _on_cloud_map(msg: PointCloud2):
        pts, cols = pointcloud2_to_map_xyz_rgb(msg)
        if len(pts) == 0:
            return
        mgr.ingest_cloud_map(pts, cols)

    def _on_map_graph(msg):
        """!Count pose-graph updates for the UI BA indicator."""
        global _bundle_adjustment_count
        ids = list(getattr(msg, "poses_id", None) or getattr(msg, "posesId", []) or [])
        poses = list(getattr(msg, "poses", []) or [])
        if not ids or len(ids) != len(poses):
            return
        _bundle_adjustment_count += 1

    def _on_odom(msg: Odometry):
        global _odom_T_cam, _odom_at
        p = msg.pose.pose.position
        q = msg.pose.pose.orientation
        with _lock:
            _odom_T_cam = _pose_to_matrix(
                (p.x, p.y, p.z),
                (q.x, q.y, q.z, q.w),
            )
            _odom_at = time.monotonic()

    def _on_tf(msg: TFMessage):
        global _map_T_odom, _have_map_T_odom
        for t in msg.transforms:
            parent = (t.header.frame_id or "").lstrip("/")
            child = (t.child_frame_id or "").lstrip("/")
            if parent == "map" and child == "odom":
                tr = t.transform.translation
                ro = t.transform.rotation
                with _lock:
                    _map_T_odom = _pose_to_matrix(
                        (tr.x, tr.y, tr.z),
                        (ro.x, ro.y, ro.z, ro.w),
                    )
                    _have_map_T_odom = True

    def _on_odom_info(msg):
        global _inliers, _odom_lost
        with _lock:
            _inliers = int(getattr(msg, "inliers", 0) or 0)
            _odom_lost = bool(getattr(msg, "lost", True))
        mgr.update_loc_confidence(_inliers, _odom_lost)

    node.create_subscription(
        CameraInfo,
        "/camera/camera/color/camera_info",
        _on_camera_info,
        sensor_qos,
    )
    node.create_subscription(
        Image,
        "/camera/camera/aligned_depth_to_color/image_raw",
        _on_depth,
        sensor_qos,
    )
    node.create_subscription(PointCloud2, "/cloud_map", _on_cloud_map, sensor_qos)
    pose_node.create_subscription(Odometry, "/odom", _on_odom, sensor_qos)
    pose_node.create_subscription(TFMessage, "/tf", _on_tf, sensor_qos)

    try:
        from rtabmap_msgs.msg import Info, MapGraph, OdomInfo

        node.create_subscription(OdomInfo, "/odom_info", _on_odom_info, sensor_qos)
        node.create_subscription(Info, "/info", _on_info, sensor_qos)
        # Pose-graph updates feed the UI BA counter only.
        node.create_subscription(MapGraph, "/mapGraph", _on_map_graph, sensor_qos)
        log.info(
            "map_manager: session keyframes + cloud_map preview "
            "(depth, camera_info, /cloud_map, /odom, /tf, /odom_info, /info, /mapGraph)",
        )
    except ImportError:
        log.warning("map_manager: rtabmap_msgs unavailable — keyframe + inlier gating disabled")

    if config.ALIGN_GRAVITY_FROM_IMU:
        try:
            import time as _imu_time

            import rclpy.duration
            import rclpy.time
            from sensor_msgs.msg import Imu

            from handheld.map_manager.gravity_estimator import get_estimator
            from handheld.map_manager.tf_utils import transform_to_matrix

            # Cached static rotation camera_link → IMU optical frame.  This transform
            # never changes, so it is looked up ONCE.  The IMU stream runs at
            # 200–400 Hz; doing a tf_buffer.lookup_transform() on every message
            # saturated the single-threaded rclpy executor and starved the 2 Hz
            # floor-calibration timer — the callback that would otherwise fall
            # through the 4 s gravity timeout.  That starvation is the "stuck at
            # 0/30 waiting for motion sensor" hang.  Composing gravity from the
            # already-tracked odom/map poses (below) is a few matrix multiplies and
            # never touches the TF buffer at IMU rate.
            _imu_cache: dict = {"link_T_imu": None}
            _imu_stats = {
                "recv": 0,
                "accepted": 0,
                "rej_mag": 0,
                "rej_omega": 0,
                "rej_pose": 0,
                "no_static_tf": 0,
                "last_log": 0.0,
                "last_mag": 0.0,
                "last_keep": 0.0,
            }

            def _log_imu_stats() -> None:
                now = _imu_time.monotonic()
                if now - _imu_stats["last_log"] < 2.0:
                    return
                # Only log until the minimum sample threshold is reached; after that
                # the gravity estimate is stable and continuous logging just floods the log.
                n = get_estimator().sample_count()
                from handheld.map_manager import config as _cfg

                if n >= _cfg.IMU_GRAVITY_MIN_SAMPLES and _imu_stats["last_log"] > 0.0:
                    # Already converged — log at most once more (the "stable" confirmation).
                    _imu_stats["last_log"] = now + 1e9  # silence forever
                    log.info(
                        "IMU gravity converged: %d samples (recv=%d accepted=%d)",
                        n,
                        _imu_stats["recv"],
                        _imu_stats["accepted"],
                    )
                    return
                _imu_stats["last_log"] = now
                log.info(
                    "IMU gravity: recv=%d accepted=%d rej_mag=%d rej_omega=%d rej_pose=%d "
                    "no_static_tf=%d last_|a|=%.2f samples=%d",
                    _imu_stats["recv"],
                    _imu_stats["accepted"],
                    _imu_stats["rej_mag"],
                    _imu_stats["rej_omega"],
                    _imu_stats["rej_pose"],
                    _imu_stats["no_static_tf"],
                    _imu_stats["last_mag"],
                    n,
                )

            def _ensure_link_T_imu(frame_id: str):
                """!Cache camera_link→IMU rotation (static); returns None until available."""
                if _imu_cache["link_T_imu"] is not None:
                    return _imu_cache["link_T_imu"]
                if not frame_id:
                    return None
                try:
                    tf = tf_buffer.lookup_transform(
                        "camera_link",
                        frame_id,
                        rclpy.time.Time(),
                        timeout=rclpy.duration.Duration(seconds=0),
                    )
                    m = transform_to_matrix(tf.transform.translation, tf.transform.rotation)
                    _imu_cache["link_T_imu"] = m
                    log.info("IMU gravity: cached static camera_link→%s transform", frame_id)
                    return m
                except Exception:
                    return None

            def _on_imu(msg: Imu):
                now = _imu_time.monotonic()
                # Gravity only needs a handful of samples; 400 Hz IMU callbacks
                # otherwise occupy the map ROS executor (and the GIL) and starve
                # colour/depth delivery to detection.
                if now - _imu_stats["last_keep"] < 0.05:
                    return
                _imu_stats["last_keep"] = now
                _imu_stats["recv"] += 1
                a = np.array(
                    [
                        msg.linear_acceleration.x,
                        msg.linear_acceleration.y,
                        msg.linear_acceleration.z,
                    ],
                    dtype=np.float64,
                )
                mag = float(np.linalg.norm(a))
                _imu_stats["last_mag"] = mag
                if abs(mag - 9.81) > config.IMU_GRAVITY_MAG_TOL:
                    _imu_stats["rej_mag"] += 1
                    _log_imu_stats()
                    return

                omega = float(
                    np.linalg.norm(
                        [
                            msg.angular_velocity.x,
                            msg.angular_velocity.y,
                            msg.angular_velocity.z,
                        ]
                    )
                )
                if omega > config.IMU_MAX_ANGULAR_RAD_S:
                    _imu_stats["rej_omega"] += 1
                    _log_imu_stats()
                    return

                # Static camera_link→imu (cached once) — the only TF the IMU path needs.
                link_T_imu = _ensure_link_T_imu(msg.header.frame_id)
                if link_T_imu is None:
                    _imu_stats["no_static_tf"] += 1
                    _log_imu_stats()
                    return

                # Rotate into the map frame with the pose tracked at this instant
                # (map→odom is identity until the backend publishes it, so this is
                # the odom frame at a fresh start). Averaging must happen in a frame
                # the device does not rotate with, otherwise every tilt of the camera
                # smears the estimate; see gravity_estimator.py.
                with _lock:
                    tracking = (
                        (not _odom_lost) and _odom_at > 0.0 and now - _odom_at <= _ODOM_MAX_AGE_S
                    )
                    R_map_link = (_map_T_odom @ _odom_T_cam)[:3, :3]
                if not tracking:
                    _imu_stats["rej_pose"] += 1
                    _log_imu_stats()
                    return
                up_link = link_T_imu[:3, :3] @ (a / mag)
                get_estimator().add_sample(R_map_link @ up_link)
                _imu_stats["accepted"] += 1
                _log_imu_stats()

            node.create_subscription(Imu, config.IMU_TOPIC, _on_imu, sensor_qos)
            log.info("map_manager: IMU gravity estimator on %s", config.IMU_TOPIC)
        except ImportError:
            log.warning("map_manager: sensor_msgs unavailable — IMU gravity disabled")

    # Track when floor cal last became active so we can gate on IMU readiness.
    _floor_cal_gravity_deadline: list[float] = [0.0]  # mutable cell for closure
    _floor_cal_wait_log_at: list[float] = [0.0]
    _floor_wait_noticed: list[bool] = [False]

    def _on_floor_cal_tick():
        try:
            _floor_cal_tick_inner()
        except Exception:
            log.exception("floor_cal_tick: unhandled exception")

    def _log_floor_wait(msg: str) -> None:
        import time as _time

        now = _time.monotonic()
        if now - _floor_cal_wait_log_at[0] < 2.0:
            return
        _floor_cal_wait_log_at[0] = now
        log.info("floor_cal: %s", msg)

    def _floor_cal_tick_inner():

        fc = mgr.floor_cal_status()

        if fc["state"] == "scanning":
            # ── Initial calibration phase ─────────────────────────────────────────
            if not _intrinsic_set:
                mgr.set_floor_cal_hint("Waiting for camera…")
                _log_floor_wait("waiting for camera_info")
                return
            depth_m, stamp = snapshot_depth()
            if depth_m is None or stamp is None:
                mgr.set_floor_cal_hint("Waiting for aligned depth…")
                _log_floor_wait("waiting for aligned depth")
                return
            # Prefer the full map→optical chain at the depth stamp; fall back to
            # odom→optical when the map frame does not exist yet.  Either way the
            # backend must actually be tracking: a plane locked on the identity
            # fallback before the first pose lands in a frame the map never uses.
            if not odom_fresh():
                mgr.set_floor_cal_hint("Waiting for tracking…")
                _log_floor_wait("waiting for SLAM pose (/odom)")
                if not _floor_wait_noticed[0]:
                    _floor_wait_noticed[0] = True
                    user_notice(
                        "Waiting for tracking — aim at a textured area first, then tap the floor"
                    )
                return
            _floor_wait_noticed[0] = False
            ref_T_optical = snapshot_map_T_optical_slam(stamp)
            if ref_T_optical is None:
                ref_T_optical = _odom_T_optical_direct()
            if ref_T_optical is None:
                mgr.set_floor_cal_hint("Waiting for camera pose…")
                _log_floor_wait("waiting for camera pose")
                return

            # Never lock a floor plane without gravity. The map/odom frame is still
            # unstable at fresh-map startup, so accepting a dominant depth plane
            # without an IMU reference can persist a visibly tilted scene frame.
            gravity_up = None
            if config.ALIGN_GRAVITY_FROM_IMU:
                from handheld.map_manager.gravity_estimator import get_estimator

                est = get_estimator()
                gravity_up = est.map_up_vector()
                if gravity_up is None:
                    n = est.sample_count()
                    need = config.IMU_GRAVITY_MIN_SAMPLES
                    mgr.set_floor_cal_hint(
                        f"Waiting for motion sensor… ({n}/{need})"
                        if n < need
                        else "Waiting for a steady motion sensor…"
                    )
                    return

            mgr.process_floor_cal_sample(
                depth_m,
                ref_T_optical.astype(np.float64),
                gravity_up,
            )

        else:
            _floor_cal_gravity_deadline[0] = 0.0

    node.create_timer(0.5, _on_floor_cal_tick)
    log.info("map_manager: floor calibration timer (2 Hz)")
    node.create_timer(0.1, _on_apriltag_live_tick)
    log.info(
        "map_manager: AprilTag live HUD timer (%.0f Hz while mapping)",
        _APRILTAG_LIVE_HZ,
    )
