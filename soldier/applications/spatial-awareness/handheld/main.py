# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Scenescape Handheld — web viewer edition.

Entry point: shows a startup splash immediately, then loads services and
opens the Qt/WebEngine host.  SLAM is started on demand via the UI.
"""

import glob
import http.server
import logging
import os
import signal
import socket
import subprocess  # nosec: B404 # used for local process management
import sys
import threading
import traceback

# Disable Fast DDS shared-memory transport before ANY DDS participant is created.
os.environ.setdefault("FASTDDS_BUILTIN_TRANSPORTS", "UDPv4")

log = logging.getLogger(__name__)

_ORPHAN_PATTERNS = [
    "realsense2_camera_node",
    "launch/camera.launch.py",
    "rtabmap",
    "launch/slam.launch.py",
    "web_video_server",
    "rosbridge",
    "rosapi_node",
]
_WEB_HOST = "127.0.0.1"
_WEB_PORT = 11314
_WEB_ROOT = os.path.join(os.path.dirname(__file__), "..", "web")

# rosbridge websocket port.  Configurable because 9090 is a popular default —
# Prometheus, Cockpit and assorted metrics services all claim it — and a
# squatter there silently kills every ROS-driven feature in the viewer (no
# /odom means no camera pose, so nothing tracks and AR alignment never
# engages). Resolution order: environment, then App Settings, then default.
_DEFAULT_ROSBRIDGE_PORT = 9090
_rosbridge_port_cache: int | None = None
_rosbridge_port_source = "built-in default"

APP_SETTINGS_PATH = os.path.expanduser("~/.local/share/scenescape-handheld/app_settings.json")
_LOCK_PATH = os.path.expanduser("~/.local/share/scenescape-handheld/app.lock")
_instance_lock_fd: int | None = None


def acquire_instance_lock(path: str = _LOCK_PATH) -> int | None:
    """!Hold an exclusive lock for this process; return the holder PID if taken.

    The lock is a kernel flock on an fd kept open for the life of the process,
    so it is released automatically on any exit, including SIGKILL — there is
    no stale-lock case. The PID written into the file is informational only.
    """
    global _instance_lock_fd
    import fcntl

    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            holder = int(os.read(fd, 32).decode().strip() or 0) or None
        except (OSError, ValueError):
            holder = None
        os.close(fd)
        return holder or -1
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    _instance_lock_fd = fd
    return None


def rosbridge_port() -> int:
    """!Resolve the rosbridge websocket port (env > App Settings > default)."""
    global _rosbridge_port_cache, _rosbridge_port_source
    if _rosbridge_port_cache is not None:
        return _rosbridge_port_cache

    port: int | None = None
    raw = os.environ.get("SCENESCAPE_ROSBRIDGE_PORT")
    if raw:
        try:
            port = int(raw)
            _rosbridge_port_source = "SCENESCAPE_ROSBRIDGE_PORT env var"
        except ValueError:
            log.warning("Ignoring invalid SCENESCAPE_ROSBRIDGE_PORT=%r", raw)

    if port is None:
        cfg_path = APP_SETTINGS_PATH
        try:
            if os.path.isfile(cfg_path):
                import json

                with open(cfg_path, encoding="utf-8") as fh:
                    raw_port = json.load(fh).get("rosbridge_port")
                if raw_port is not None:
                    port = int(raw_port)
                    _rosbridge_port_source = cfg_path
        except Exception as exc:  # noqa: BLE001 - config is best-effort
            log.warning("Could not read rosbridge_port from %s: %s", cfg_path, exc)

    _rosbridge_port_cache = port or _DEFAULT_ROSBRIDGE_PORT
    return _rosbridge_port_cache


_SECRET_KEY_HINTS = ("password", "passwd", "secret", "token", "api_key", "apikey")


def _redact(value, key: str = ""):
    """!Deep-copy *value* with credentials masked, for safe logging."""
    import re

    if isinstance(value, dict):
        return {k: _redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, key) for v in value]
    if isinstance(value, str):
        if any(hint in key.lower() for hint in _SECRET_KEY_HINTS):
            return "***"
        # Credentials embedded in URLs (e.g. the ip_cameras "command" field:
        # https://<username>:<password>@host/path) would otherwise leak into the log.
        return re.sub(r"(?<=://)[^/@\s]+:[^/@\s]+@", "***:***@", value)
    return value


def log_effective_config() -> None:
    """!Log which config is actually in effect, so the source of every value is
    visible in the log rather than guessed at.  Credentials are redacted."""
    import json

    log.info("Config: data root  %s", os.path.expanduser("~/.local/share/scenescape-handheld"))
    log.info("Config: reading    %s", APP_SETTINGS_PATH)

    if not os.path.isfile(APP_SETTINGS_PATH):
        log.warning("Config: %s does not exist — open App Settings in the UI", APP_SETTINGS_PATH)
    else:
        try:
            with open(APP_SETTINGS_PATH, encoding="utf-8") as fh:
                cfg = json.load(fh)
            for line in json.dumps(_redact(cfg), indent=2, sort_keys=True).splitlines():
                log.info("Config:   %s", line)
        except Exception as exc:  # noqa: BLE001 - never block startup
            log.error(
                "Config: %s could not be parsed (%s) — built-in defaults apply. "
                "Fix the JSON or delete the file to regenerate it.",
                APP_SETTINGS_PATH,
                exc,
            )

    log.info("Config: rosbridge port %d (from %s)", rosbridge_port(), _rosbridge_port_source)
    log.info("Config: web viewer port %d", _WEB_PORT)


_wvs_lock = threading.Lock()
_wvs_proc: subprocess.Popen | None = None
_wvs_restart_lock = threading.Lock()
_wvs_restart_timer: threading.Timer | None = None
_rclpy_lock = threading.Lock()
_rclpy_nodes: list = []
_rclpy_executors: list = []
_rclpy_threads: list[threading.Thread] = []

# Client disconnects during map teardown — harmless.
_CONN_RESET = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


def _setup_logging():
    """!Configure logging to both stdout and a rotating file on disk."""
    from logging.handlers import RotatingFileHandler

    log_dir = os.path.expanduser("~/.local/share/scenescape-handheld")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "handheld.log")

    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.INFO)

    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    root.addHandler(stream)

    file_handler = RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=3)
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    log.info("Logging to %s", log_path)


def _configure_opencv_for_detection():
    """!Keep in-app OpenCV off the iGPU so OpenVINO detection owns it.

    Mapping ORB OpenCL lives in the SLAM child process, not here.  Warming OpenCL
    in the Qt process compiled kernels the child never sees and left an OpenCL
    context on the same Arc GPU as the detector.
    """
    try:
        import cv2

        cv2.ocl.setUseOpenCL(False)
        cv2.setNumThreads(2)
        log.info("OpenCV in-app: OpenCL off, threads=2 (OpenVINO owns the iGPU)")
    except Exception as e:
        log.debug("OpenCV in-app config skipped: %s", e)


def _clean_dds_shm():
    for pattern in ("/dev/shm/fastrtps_*", "/dev/shm/fast_rtps_*"):
        for path in glob.glob(pattern):
            try:
                os.remove(path)
            except OSError:
                pass


def _kill_orphans():
    for pattern in _ORPHAN_PATTERNS:
        try:
            subprocess.run(["pkill", "-KILL", "-f", pattern], capture_output=True, timeout=3)
        except Exception:
            pass
    import time

    time.sleep(2.5)
    _clean_dds_shm()


def _cleanup_port(port: int, timeout: float = 3.0) -> None:
    """!Kill any process listening on the given port to allow reuse."""
    import time

    # Try to connect; if it succeeds, something is listening and we need to kill it
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            sock = socket.create_connection(("127.0.0.1", port), timeout=0.5)
            sock.close()
            # Port is in use — try to kill the process holding it
            try:
                subprocess.run(
                    ["lsof", "-ti", f":{port}"],
                    capture_output=True,
                    timeout=1,
                    text=True,
                    check=False,
                )
                # lsof succeeded; try to kill the PID
                pids = (
                    subprocess.check_output(["lsof", "-ti", f":{port}"], timeout=1, text=True)
                    .strip()
                    .split()
                )
                for pid in pids:
                    try:
                        os.kill(int(pid), 9)
                        log.info("Killed process %s holding port %d", pid, port)
                    except (ValueError, ProcessLookupError, OSError):
                        pass
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
                # lsof not available or failed — wait for port to become available
                pass
            time.sleep(0.25)
        except (TimeoutError, OSError):
            # Port is free
            return


def _create_file_server(
    host=_WEB_HOST,
    port=_WEB_PORT,
    rosbridge_enabled=True,
    webchannel_port=None,
):
    """!Build the local HTTP server without starting services or claiming a port."""
    from handheld.map_manager import get_manager
    from handheld.ros import cloud_map_bridge

    root = os.path.abspath(_WEB_ROOT)

    def _latest_color_jpeg(last_stamp_ns: int | None = None):
        """!Return a newly cached camera JPEG, or (None, last_stamp_ns)."""
        from handheld.detection.ros_sources import snapshot_color_jpeg

        jpeg, stamp = snapshot_color_jpeg(min_stamp_ns=last_stamp_ns)
        if jpeg is None or stamp is None:
            return None, last_stamp_ns
        stamp_ns = int(stamp.sec) * 1_000_000_000 + int(stamp.nanosec)
        return jpeg, stamp_ns

    class _Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def handle_one_request(self):
            try:
                super().handle_one_request()
            except _CONN_RESET:
                pass

        def _send_bytes(self, data: bytes, content_type: str):
            try:
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            except _CONN_RESET:
                pass

        def _send_json(self, status: int, payload: dict):
            import json

            body = json.dumps(payload).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except _CONN_RESET:
                pass

        def do_GET(self):
            try:
                self._do_GET()
            except _CONN_RESET:
                pass
            except Exception:
                log.exception("HTTP GET %s failed", self.path)

        def _do_GET(self):
            mgr = get_manager()
            if self.path.startswith("/managed_map/baseline.bin"):
                self._send_bytes(mgr.get_baseline_bin(), "application/octet-stream")
                return
            if self.path.startswith("/managed_map/preview.bin"):
                self._send_bytes(mgr.get_preview_bin(), "application/octet-stream")
                return
            if self.path.startswith("/managed_map/baseline.glb"):
                from handheld.map_manager import config as _mm_config

                glb = _mm_config.BASELINE_GLB
                data = b""
                if os.path.isfile(glb):
                    with open(glb, "rb") as fh:
                        data = fh.read()
                self._send_bytes(data, "model/gltf-binary")
                return
            if self.path.startswith("/scene_thumb/"):
                from handheld.map_manager import config as _mm_config

                name = self.path.split("?", 1)[0].rsplit("/", 1)[-1]
                sid = name.replace(".jpg", "").replace(".jpeg", "")
                thumb = os.path.join(_mm_config.scene_map_dir(sid), "thumbnail.jpg")
                data = b""
                if os.path.isfile(thumb):
                    with open(thumb, "rb") as fh:
                        data = fh.read()
                self._send_bytes(data, "image/jpeg")
                return
            if self.path.startswith("/app_config.json"):
                # Runtime wiring the page cannot hardcode — currently just the
                # rosbridge port, which is configurable to dodge port conflicts.
                self._send_json(
                    200,
                    {
                        "rosbridge_port": rosbridge_port(),
                        "rosbridge_enabled": rosbridge_enabled,
                        "webchannel_port": webchannel_port,
                    },
                )
                return
            if self.path.split("?", 1)[0] == "/qwebchannel.js" and webchannel_port is not None:
                from PySide6.QtCore import QFile

                qwebchannel = QFile(":/qtwebchannel/qwebchannel.js")
                if not qwebchannel.open(QFile.OpenModeFlag.ReadOnly):
                    self.send_error(404)
                    return
                self._send_bytes(bytes(qwebchannel.readAll()), "application/javascript")
                qwebchannel.close()
                return
            if self.path.startswith("/managed_map/colors.json"):
                self._send_bytes(mgr.get_colors_json(), "application/json")
                return
            if self.path.startswith("/managed_map/status.json"):
                from handheld.map_manager.persistence import status_json

                self._send_bytes(status_json(), "application/json")
                return
            if self.path.startswith("/telemetry.json"):
                from handheld.ui.telemetry import snapshot

                self._send_json(200, snapshot())
                return
            if self.path.startswith("/detection/status.json"):
                import json

                from handheld.detection import overlay
                from handheld.detection.control import get_detection_enabled

                snap = overlay.snapshot()
                body = json.dumps(
                    {
                        "enabled": get_detection_enabled(),
                        "running": snap.get("running", False),
                        "model_ready": snap.get("model_ready", False),
                        "error": snap.get("error"),
                        "fps": snap.get("fps", 0.0),
                    }
                ).encode()
                self._send_bytes(body, "application/json")
                return
            if self.path.startswith("/detection/latest.json"):
                import json

                from handheld.detection import overlay

                self._send_bytes(json.dumps(overlay.snapshot()).encode(), "application/json")
                return
            if self.path.startswith("/apriltag/latest.json"):
                import json

                from handheld.map_manager.tag_observations import get_tag_store

                self._send_bytes(
                    json.dumps(get_tag_store().overlay_snapshot()).encode(),
                    "application/json",
                )
                return
            if self.path.startswith("/cloud_map.bin"):
                data = cloud_map_bridge.get_cloud_bin()
                self._send_bytes(data, "application/octet-stream")
                return
            if self.path.startswith("/cloud_map.json"):
                data = cloud_map_bridge.get_cloud_json()
                self._send_bytes(data, "application/json")
                return
            if self.path.startswith("/snapshot"):
                jpeg, _ = _latest_color_jpeg()
                if jpeg is None:
                    self.send_error(503, "Camera frame not ready")
                    return
                self._send_bytes(jpeg, "image/jpeg")
                return
            if self.path.startswith("/stream"):
                import time

                boundary = "handheld-frame"
                try:
                    self.send_response(200)
                    self.send_header(
                        "Content-Type", f"multipart/x-mixed-replace; boundary={boundary}"
                    )
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    last_stamp_ns = None
                    while True:
                        jpeg, last_stamp_ns = _latest_color_jpeg(last_stamp_ns)
                        if jpeg is None:
                            time.sleep(0.02)
                            continue
                        self.wfile.write(f"--{boundary}\r\n".encode())
                        self.wfile.write(b"Content-Type: image/jpeg\r\n")
                        self.wfile.write(f"Content-Length: {len(jpeg)}\r\n\r\n".encode())
                        self.wfile.write(jpeg)
                        self.wfile.write(b"\r\n")
                        self.wfile.flush()
                except _CONN_RESET:
                    return
                except Exception as exc:
                    log.debug("Local MJPEG stream stopped: %s", exc)
                return
            path = self.path.split("?")[0].lstrip("/") or "index.html"
            full = os.path.join(root, path)
            if not os.path.isfile(full):
                self.send_error(404)
                return
            import mimetypes

            mime, _ = mimetypes.guess_type(full)
            with open(full, "rb") as f:
                data = f.read()
            try:
                self.send_response(200)
                self.send_header("Content-Type", mime or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except _CONN_RESET:
                pass

        def log_message(self, *_):
            pass

    # Custom server class with SO_REUSEADDR to allow quick restarts
    class _ReuseAddrHTTPServer(http.server.ThreadingHTTPServer):
        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            super().server_bind()

    return _ReuseAddrHTTPServer((host, port), _Handler)


def _start_file_server() -> threading.Thread:
    """!Serve web assets, map data, and the local camera MJPEG stream over HTTP."""
    _cleanup_port(_WEB_PORT)
    server = _create_file_server()
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    log.info("Web viewer: http://%s:%d", _WEB_HOST, _WEB_PORT)
    return t


def _start_web_video_server() -> None:
    """!Camera MJPEG is served directly by the local HTTP server."""
    return None


def _restart_wvs(clean_dds: bool = False):
    global _wvs_proc
    import time

    time.sleep(2)
    if clean_dds:
        _clean_dds_shm()
    with _wvs_lock:
        if _wvs_proc and _wvs_proc.poll() is None:
            _wvs_proc.terminate()
            try:
                _wvs_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                _wvs_proc.kill()
        _wvs_proc = None
    log.info("Local camera MJPEG stream remains active")


def _cancel_wvs_restart():
    """!Abort a pending MJPEG bridge restart (e.g. user started SLAM again)."""
    global _wvs_restart_timer
    with _wvs_restart_lock:
        if _wvs_restart_timer is not None:
            _wvs_restart_timer.cancel()
            _wvs_restart_timer = None


def _schedule_wvs_restart(delay: float = 5.0):
    """!Coalesce MJPEG bridge restarts so stop+clear don't kill DDS twice."""
    global _wvs_restart_timer

    def _run():
        global _wvs_restart_timer
        with _wvs_restart_lock:
            _wvs_restart_timer = None
        _restart_wvs()

    with _wvs_restart_lock:
        if _wvs_restart_timer is not None:
            _wvs_restart_timer.cancel()
        _wvs_restart_timer = threading.Timer(delay, _run)
        _wvs_restart_timer.daemon = True
        _wvs_restart_timer.start()


def _start_rclpy_node() -> threading.Thread:
    def _spin():
        try:
            import rclpy
            from rclpy.executors import SingleThreadedExecutor

            from handheld.detection import worker as detection_worker
            from handheld.map_manager import ros_integration as map_ros
            from handheld.ros import cloud_map_bridge

            rclpy.init()
            node = rclpy.create_node("handheld_bridge")
            det_node = rclpy.create_node("handheld_detection")
            # The pose path (TF listener, /odom, ORB tracking flags) gets its own node
            # and executor so heavy bridge callbacks (depth decode, cloud_map, IMU,
            # AprilTag timer) can never delay the camera
            # pose that the detection worker publishes to Scenescape.
            pose_node = rclpy.create_node("handheld_pose")
            with _rclpy_lock:
                _rclpy_nodes.extend((node, det_node, pose_node))
            cloud_map_bridge.start(node)
            map_ros.start(node, pose_node=pose_node)
            detection_worker.start(det_node)

            det_exec = SingleThreadedExecutor()
            det_exec.add_node(det_node)
            with _rclpy_lock:
                _rclpy_executors.append(det_exec)

            def _spin_detection():
                try:
                    det_exec.spin()
                except Exception as exc:
                    log.warning("detection rclpy spin failed: %s", exc)

            det_thread = threading.Thread(
                target=_spin_detection,
                daemon=True,
                name="rclpy-detection",
            )
            with _rclpy_lock:
                _rclpy_threads.append(det_thread)
            det_thread.start()
            log.info("rclpy: colour frames on dedicated handheld_detection executor")

            pose_exec = SingleThreadedExecutor()
            pose_exec.add_node(pose_node)
            with _rclpy_lock:
                _rclpy_executors.append(pose_exec)

            def _spin_pose():
                try:
                    pose_exec.spin()
                except Exception as exc:
                    log.warning("pose rclpy spin failed: %s", exc)

            pose_thread = threading.Thread(
                target=_spin_pose,
                daemon=True,
                name="rclpy-pose",
            )
            with _rclpy_lock:
                _rclpy_threads.append(pose_thread)
            pose_thread.start()
            log.info("rclpy: TF/odom on dedicated handheld_pose executor")
            # rclpy.spin() uses one process-wide executor — a second spin() raises
            # "Executor is already spinning" and leaves map/TF callbacks dead.
            map_exec = SingleThreadedExecutor()
            map_exec.add_node(node)
            with _rclpy_lock:
                _rclpy_executors.append(map_exec)
            map_exec.spin()
        except Exception as e:
            log.warning("rclpy node failed: %s", e)

    t = threading.Thread(target=_spin, daemon=True, name="rclpy-bridge")
    with _rclpy_lock:
        _rclpy_threads.append(t)
    t.start()
    return t


def _shutdown_rclpy() -> None:
    """!Stop the handheld ROS workers and release their nodes and DDS context."""
    try:
        from handheld.detection.worker import stop_worker

        stop_worker()
    except Exception:
        log.exception("Failed to stop detection worker")

    with _rclpy_lock:
        executors = list(reversed(_rclpy_executors))
        nodes = list(reversed(_rclpy_nodes))
        threads = list(_rclpy_threads)
        _rclpy_executors.clear()
        _rclpy_nodes.clear()
        _rclpy_threads.clear()

    for executor in executors:
        try:
            executor.shutdown(timeout_sec=5.0)
        except Exception:
            log.exception("Failed to stop rclpy executor")
    for thread in threads:
        if thread is not threading.current_thread():
            thread.join(timeout=5.0)
            if thread.is_alive():
                log.warning("ROS spin thread %s did not stop", thread.name)
    for node in nodes:
        try:
            node.destroy_node()
        except Exception:
            log.exception("Failed to destroy rclpy node")
    try:
        rclpy = sys.modules.get("rclpy")
        if rclpy is not None and rclpy.ok():
            rclpy.shutdown()
    except Exception:
        log.exception("Failed to shut down rclpy context")


def _start_rosbridge() -> subprocess.Popen:
    port = rosbridge_port()
    # Do NOT discard stderr: a bind failure ("address already in use") is the
    # single most likely reason the viewer goes dead, and sending it to DEVNULL
    # is what made that failure invisible.  Pump it into the app log instead.
    proc = subprocess.Popen(
        [
            "ros2",
            "launch",
            "rosbridge_server",
            "rosbridge_websocket_launch.xml",
            f"port:={port}",
            "address:=127.0.0.1",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )

    def _pump() -> None:
        try:
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    log.warning("[rosbridge] %s", line)
        except Exception:  # noqa: BLE001 - best-effort logging
            pass

    threading.Thread(target=_pump, daemon=True, name="rosbridge-stderr").start()
    log.info("rosbridge websocket on port %d", port)
    return proc


def _install_ctrl_c(app, on_quit=None) -> object:
    """!Map SIGINT/SIGTERM to a clean Qt quit.

    Ctrl+C otherwise delivers SIGINT into Qt/WebEngine C++ while Python would
    raise KeyboardInterrupt, which cannot unwind those stacks and typically
    SIGSEGVs.  A repeating QTimer is required so the interpreter runs between
    Qt events and can dispatch the signal handler.
    """
    from PySide6.QtCore import QTimer

    def _quit(*_args):
        log.info("Quit signal received — shutting down")
        (on_quit or app.quit)()

    signal.signal(signal.SIGINT, _quit)
    signal.signal(signal.SIGTERM, _quit)
    keepalive = QTimer(app)
    keepalive.setInterval(200)
    keepalive.timeout.connect(lambda: None)
    keepalive.start()
    return keepalive


def _configure_qt_ime_for_osk() -> None:
    """!Wayland/GNOME OSK + Qt WebEngine need Chromium text-input enabled.

    Must run before QApplication / QWebEngineView construction.
    Exclusive fullscreen still hides the OSK (compositor layer order); leave
    fullscreen only while editing forms (see HandheldWindow.ensure_osk_visible).
    """
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
    extras = [
        "--enable-wayland-ime",
        "--ozone-platform-hint=auto",
    ]
    merged = flags
    for flag in extras:
        if flag not in merged:
            merged = f"{merged} {flag}".strip()
    if merged:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = merged
    # Keep compositor IM (ibus on GNOME); do not force qtvirtualkeyboard —
    # it is unsupported client-side on Wayland.
    if not os.environ.get("QT_IM_MODULE"):
        os.environ["QT_IM_MODULE"] = "ibus"


def main():
    # Refuse to run twice: a second copy would kill the first instance's
    # camera driver and ROS nodes out from under it (and wedge the RealSense).
    holder = acquire_instance_lock(_LOCK_PATH)
    if holder is not None:
        who = f"pid {holder}" if holder > 0 else "another process"
        msg = f"Scenescape Handheld is already running ({who}); not starting a second instance."
        print(msg, file=sys.stderr)
        try:
            logging.basicConfig(level=logging.INFO)
            log.warning(msg)
        except Exception:
            pass
        sys.exit(0)

    from PySide6.QtWidgets import QApplication

    from handheld.ui import idle_inhibit
    from handheld.ui.startup import ShutdownWorker, StartupWindow

    _configure_qt_ime_for_osk()

    idle_inhibit.start()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    from handheld.ui.app_icon import apply_app_icon

    apply_app_icon(app)

    splash = StartupWindow()
    splash.showFullScreen()
    app.processEvents()

    state: dict = {}

    def _stop_startup():
        worker = splash._worker
        worker.cancel()
        worker.wait()

    def _prepare_window_shutdown():
        win = state.get("window")
        bridge = getattr(win, "_bridge", None) if win is not None else None
        if bridge is not None:
            bridge.prepare_shutdown()

    def _stop_slam():
        proc = state.get("slam_proc")
        if proc is not None:
            proc.stop()

    def _stop_camera():
        proc = state.get("camera_proc") or splash._worker.camera_proc
        if proc is not None:
            proc.stop()

    def _stop_wvs():
        global _wvs_proc
        with _wvs_lock:
            proc = _wvs_proc
            _wvs_proc = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    def _stop_rosbridge():
        proc = state.get("rb_proc") or splash._worker.rb_proc
        if proc is not None:
            from handheld.ros.launch_process import stop_process_group

            stop_process_group(proc, "rosbridge", graceful_timeout=5)

    def _finish_shutdown():
        state["shutdown_complete"] = True
        splash.finish_shutdown()
        win = state.get("window")
        if win is not None:
            win.allow_close()
        app.quit()

    def _begin_shutdown():
        if state.get("shutdown_requested"):
            return
        state["shutdown_requested"] = True
        splash.show_shutdown_progress()
        splash.showFullScreen()
        win = state.get("window")
        if win is not None:
            win.hide()
        worker = ShutdownWorker(
            [
                ("Stopping startup…", _stop_startup),
                ("Stopping voice services and detaching the camera…", _prepare_window_shutdown),
                ("Stopping ROS workers…", _shutdown_rclpy),
                ("Stopping SLAM…", _stop_slam),
                ("Stopping the camera…", _stop_camera),
                ("Stopping rosbridge…", _stop_rosbridge),
                ("Restoring power settings…", idle_inhibit.stop),
            ],
            parent=splash,
        )
        worker.step.connect(splash.show_shutdown_step)
        worker.finished.connect(_finish_shutdown)
        state["shutdown_worker"] = worker
        worker.start()

    def _open_main(ctx):
        global _wvs_proc
        try:
            camera_proc = ctx.camera_proc
            slam_proc = ctx.SlamProcess()
            _wvs_proc = ctx.wvs_proc
            rb_proc = ctx.rb_proc

            url = f"http://127.0.0.1:{ctx.web_port}/index.html"
            log.info("Opening main viewer at %s", url)
            window = ctx.HandheldWindow(
                camera_proc=camera_proc,
                slam_proc=slam_proc,
                map_manager=ctx.get_manager(),
                restart_wvs=_schedule_wvs_restart,
                cancel_wvs=_cancel_wvs_restart,
                request_shutdown=_begin_shutdown,
                url=url,
            )
            splash.hide()
            # Mapping / gallery use exclusive fullscreen. Forms call ensureOskVisible
            # so the Wayland OSK is not stacked behind the window while typing.
            window.show_main_fullscreen()
            state["window"] = window
            state["camera_proc"] = camera_proc
            state["slam_proc"] = slam_proc
            state["rb_proc"] = rb_proc
            log.info("Main viewer opened")
        except Exception:
            detail = traceback.format_exc()
            log.exception("Failed to open main viewer")
            splash._on_failed("Failed to open main viewer", detail)

    splash.shutdownRequested.connect(_begin_shutdown)
    _install_ctrl_c(app, _begin_shutdown)
    splash.ready.connect(_open_main)
    splash.start()

    rc = 0
    try:
        rc = app.exec()
    finally:
        startup_worker = splash._worker
        shutdown_worker = state.get("shutdown_worker")
        if shutdown_worker is not None and shutdown_worker.isRunning():
            shutdown_worker.wait()
        if not state.get("shutdown_complete"):
            startup_worker.cancel()
            startup_worker.wait()

            def _cleanup(name, action):
                try:
                    action()
                except Exception:
                    log.exception("Shutdown failed for %s", name)

            _cleanup("rclpy", _shutdown_rclpy)
            slam_proc = state.get("slam_proc")
            camera_proc = state.get("camera_proc") or startup_worker.camera_proc
            if slam_proc:
                _cleanup("SLAM", slam_proc.stop)
            if camera_proc:
                _cleanup("camera", camera_proc.stop)
            _cleanup("web video server", _stop_wvs)
            _cleanup("rosbridge", _stop_rosbridge)
            _cleanup("idle inhibit", idle_inhibit.stop)
    sys.exit(rc)


if __name__ == "__main__":
    main()
