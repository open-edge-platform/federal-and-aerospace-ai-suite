# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Full-screen startup splash with live progress and visible error reporting."""

import logging
import os
import traceback

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from handheld.ros.camera_process import (
    MultipleRealSenseDevicesError,
    NoRealSenseDeviceError,
)
from handheld.ui.app_icon import apply_app_icon
from handheld.ui.watermark import build_watermark, position_watermark

log = logging.getLogger(__name__)

_LOG_PATH = os.path.expanduser("~/.local/share/scenescape-handheld/handheld.log")

_STYLESHEET = """
QMainWindow, QWidget#root {
  background-color: #1a1a2e;
  color: #e0e0e0;
}
QLabel#title {
  font-size: 28px;
  font-weight: bold;
  color: #4a9eff;
}
QLabel#status {
  font-size: 16px;
  color: #e0e0e0;
}
QLabel#hint {
  font-size: 12px;
  color: #888;
}
QLabel#error-title {
  font-size: 15px;
  font-weight: bold;
  color: #ff6666;
}
QTextEdit#log, QTextEdit#error {
  background-color: #0f0f1a;
  color: #c8c8c8;
  border: 1px solid #333;
  border-radius: 6px;
  font-family: "Roboto Mono", monospace;
  font-size: 11px;
}
QPushButton {
  background-color: #4a9eff;
  color: #fff;
  border: none;
  border-radius: 6px;
  padding: 10px 24px;
  font-size: 14px;
  font-weight: bold;
}
QPushButton:hover { background-color: #3a8eef; }
"""


class InitWorker(QThread):
    """!Runs blocking startup work off the GUI thread."""

    step = Signal(str)  # human-readable status line
    log_line = Signal(str)  # append to rolling log
    failed = Signal(str, str)  # title, detail (traceback)
    succeeded = Signal(object)  # StartupContext

    def __init__(self, parent=None):
        super().__init__(parent)
        import threading

        self._cancelled = threading.Event()
        self._startup_succeeded = False
        self.camera_proc = None
        self.rb_proc = None

    def cancel(self):
        self._cancelled.set()

    def _check_cancelled(self):
        if self._cancelled.is_set():
            raise InterruptedError("Startup cancelled")

    def run(self):
        try:
            self._run_steps()
        except InterruptedError:
            log.info("Startup cancelled")
        except (MultipleRealSenseDevicesError, NoRealSenseDeviceError) as exc:
            log.error("Startup blocked: %s", exc)
            title = (
                "Multiple RealSense cameras"
                if isinstance(exc, MultipleRealSenseDevicesError)
                else "No RealSense camera"
            )
            self.failed.emit(title, str(exc))
        except Exception:
            self.failed.emit("Startup failed", traceback.format_exc())
        finally:
            if not self._startup_succeeded:
                self._stop_started_services()

    def _stop_started_services(self):
        from handheld.main import _shutdown_rclpy

        for name, stop in (
            ("rclpy", _shutdown_rclpy),
            ("camera", getattr(self.camera_proc, "stop", None)),
        ):
            if stop is None:
                continue
            try:
                stop()
            except Exception:
                log.exception("Startup cleanup failed for %s", name)
        if self.rb_proc is not None:
            try:
                from handheld.ros.launch_process import stop_process_group

                stop_process_group(self.rb_proc, "rosbridge", graceful_timeout=5)
            except Exception:
                log.exception("Startup cleanup failed for rosbridge")
        self.camera_proc = None
        self.rb_proc = None

    def _run_steps(self):
        self._check_cancelled()
        self.step.emit("Initializing logging…")
        self.log_line.emit("→ logging")
        from handheld.main import (
            _WEB_PORT,
            APP_SETTINGS_PATH,
            _configure_opencv_for_detection,
            _kill_orphans,
            _setup_logging,
            _start_file_server,
            _start_rclpy_node,
            _start_rosbridge,
            _start_web_video_server,
            log_effective_config,
            rosbridge_port,
        )

        _setup_logging()
        self.log_line.emit("  logging → " + _LOG_PATH)

        # Report the effective configuration before anything depends on it, so the
        # log always answers "which file was read, and what was in it".
        self.step.emit("Reading configuration…")
        log_effective_config()
        if os.path.isfile(APP_SETTINGS_PATH):
            self.log_line.emit(f"→ App Settings {APP_SETTINGS_PATH}")
        else:
            self.log_line.emit(f"→ App Settings not created yet ({APP_SETTINGS_PATH})")
        self.log_line.emit(f"  rosbridge port {rosbridge_port()}")

        self.step.emit("Loading Python modules…")
        self.log_line.emit("→ imports")
        from handheld.map_manager import get_manager
        from handheld.ros.camera_process import CameraProcess
        from handheld.ros.slam_process import SlamProcess
        from handheld.ui.window import HandheldWindow

        self.log_line.emit("  open3d, map manager, ROS helpers OK")

        self.step.emit("Cleaning stale ROS processes…")
        self.log_line.emit("→ orphan cleanup")
        _kill_orphans()

        self._check_cancelled()
        self.step.emit("Starting camera…")
        self.log_line.emit("→ RealSense camera.launch.py")
        camera_proc = CameraProcess()
        self.camera_proc = camera_proc
        CameraProcess.check_single_device()
        camera_proc.start()

        self.step.emit("Waiting for camera…")
        if CameraProcess.wait_ready():
            self.log_line.emit("  camera topic live")
            if camera_proc.ensure_depth_stream_async():
                self.log_line.emit("  aligned depth live")
            else:
                self.log_line.emit("  aligned depth not up yet — recovering in background")
        else:
            self.log_line.emit("  camera slow — continuing")

        self._check_cancelled()
        self.step.emit("Starting web server…")
        self.log_line.emit(f"→ HTTP :{_WEB_PORT}")
        _start_file_server()

        self._check_cancelled()
        self.step.emit("Starting ROS bridge…")
        self.log_line.emit("→ rclpy handheld_bridge + detection")
        _start_rclpy_node()
        self._check_cancelled()
        _configure_opencv_for_detection()

        self.step.emit("Starting camera stream…")
        self.log_line.emit(f"→ local MJPEG :{_WEB_PORT}")
        wvs_proc = _start_web_video_server()
        self._check_cancelled()

        from handheld.main import rosbridge_port

        rb_port = rosbridge_port()
        self.step.emit("Starting rosbridge…")
        self.log_line.emit(f"→ rosbridge :{rb_port}")
        rb_proc = _start_rosbridge()
        self.rb_proc = rb_proc
        self._check_cancelled()

        self.step.emit("Waiting for rosbridge…")
        if InitWorker._wait_for_rosbridge():
            self.log_line.emit("  rosbridge websocket ready")
        else:
            # Distinguish "not up yet" from "port taken by something else" — the
            # latter never resolves on its own and disables every ROS-driven feature.
            self.log_line.emit(
                f"  WARNING: no rosbridge websocket on :{rb_port} — localization and AR"
                " alignment will stay inactive. Free the port or change the port in App"
                " Settings (see log for detail)"
            )

        self.step.emit("Opening viewer…")
        self.log_line.emit("→ Qt WebEngine")

        self._check_cancelled()
        # pylint: disable=import-outside-toplevel
        ctx = StartupContext(
            HandheldWindow=HandheldWindow,
            CameraProcess=CameraProcess,
            camera_proc=camera_proc,
            SlamProcess=SlamProcess,
            get_manager=get_manager,
            wvs_proc=wvs_proc,
            rb_proc=rb_proc,
            web_port=_WEB_PORT,
        )
        self._startup_succeeded = True
        self.succeeded.emit(ctx)

    @staticmethod
    def _wait_for_mjpeg_stream(timeout: float = 10.0) -> bool:
        """!Poll the local camera cache until it can encode a JPEG frame."""
        import time
        import urllib.error
        import urllib.request

        from handheld.main import _WEB_PORT

        url = (
            f"http://127.0.0.1:{_WEB_PORT}/snapshot?topic=/camera/camera/color/image_raw&type=mjpeg"
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:  # nosec: B310 # hardcoded http to localhost
                    if resp.read(1):
                        return True
            except (urllib.error.URLError, TimeoutError, OSError):
                pass
            time.sleep(0.25)
        return False

    @staticmethod
    def _wait_for_rosbridge(timeout: float = 12.0) -> bool:
        """!Poll rosbridge until it completes a websocket handshake."""
        import socket
        import time

        from handheld.main import rosbridge_port

        port = rosbridge_port()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1.0) as sock:
                    # A bare TCP connect is not proof this is rosbridge — any process
                    # holding the port answers it, and the browser then fails its
                    # websocket upgrade with no visible error.  Complete the handshake
                    # so an imposter is caught here instead of silently disabling every
                    # ROS-driven feature in the UI.
                    sock.settimeout(2.0)
                    sock.sendall(
                        b"GET / HTTP/1.1\r\n"
                        b"Host: 127.0.0.1:" + str(port).encode() + b"\r\n"
                        b"Upgrade: websocket\r\n"
                        b"Connection: Upgrade\r\n"
                        b"Sec-WebSocket-Version: 13\r\n"
                        b"Sec-WebSocket-Key: x3JJHMbDL1EzLkh9GBhXDw==\r\n\r\n"
                    )
                    reply = sock.recv(256)
                    status = reply.split(b"\r\n", 1)[0].decode("ascii", "replace")
                    if b"101" in reply.split(b"\r\n", 1)[0]:
                        return True
                    log.warning(
                        "Port %d is answering but refused a websocket upgrade (%s). Something "
                        "other than rosbridge is bound to it — ROS topics will not reach the "
                        "viewer, so localization and AR alignment stay inactive. Free the port "
                        "or change the rosbridge port in App Settings (or use "
                        "SCENESCAPE_ROSBRIDGE_PORT).",
                        port,
                        status or "no response",
                    )
                    return False
            except OSError:
                time.sleep(0.25)
        log.warning("rosbridge did not accept a connection on port %d within %.0fs", port, timeout)
        return False


class StartupContext:
    """!Handles produced by InitWorker for the main window."""

    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


class ShutdownWorker(QThread):
    """!Runs ordered service teardown while the splash remains responsive."""

    step = Signal(str)

    def __init__(self, operations, parent=None):
        super().__init__(parent)
        self._operations = operations

    def run(self):
        for label, operation in self._operations:
            self.step.emit(label)
            try:
                operation()
            except Exception:
                log.exception("Shutdown step failed: %s", label)


class StartupWindow(QMainWindow):
    """!Visible splash shown before the WebEngine viewer loads."""

    ready = Signal(object)  # StartupContext
    shutdownRequested = Signal()

    def __init__(self):
        super().__init__()
        self._shutting_down = False
        self._shutdown_complete = False
        self.setWindowTitle("Scenescape Handheld")
        apply_app_icon(self)
        self.setStyleSheet(_STYLESHEET)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(48, 48, 48, 48)
        layout.setSpacing(16)

        self._watermark_container = root
        self._watermark = build_watermark(root)
        self._position_watermark()

        self._title = QLabel("Scenescape Handheld")
        self._title.setObjectName("title")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._title)

        self._status = QLabel("Starting…")
        self._status.setObjectName("status")
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._status)

        hint = QLabel(f"Log file: {_LOG_PATH}")
        hint.setObjectName("hint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)

        self._log = QTextEdit()
        self._log.setObjectName("log")
        self._log.setReadOnly(True)
        self._log.setMinimumHeight(180)
        layout.addWidget(self._log, stretch=1)

        self._error_title = QLabel("")
        self._error_title.setObjectName("error-title")
        self._error_title.setVisible(False)
        layout.addWidget(self._error_title)

        self._error = QTextEdit()
        self._error.setObjectName("error")
        self._error.setReadOnly(True)
        self._error.setVisible(False)
        self._error.setMinimumHeight(120)
        layout.addWidget(self._error)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._quit_btn = QPushButton("Quit")
        self._quit_btn.setVisible(False)
        self._quit_btn.clicked.connect(self.shutdownRequested.emit)
        btn_row.addWidget(self._quit_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self._worker = InitWorker(self)
        self._worker.step.connect(self._on_step)
        self._worker.log_line.connect(self._on_startup_log)
        self._worker.failed.connect(self._on_failed)
        self._worker.succeeded.connect(self._on_succeeded)

    def start(self):
        self._append_log("Scenescape Handheld startup")
        self._worker.start()

    def _position_watermark(self):
        position_watermark(self._watermark, self._watermark_container, corner="upper-right")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_watermark()

    def _on_step(self, text: str):
        if not self._shutting_down:
            self._status.setText(text)

    def _on_startup_log(self, text: str):
        if not self._shutting_down:
            self._append_log(text)

    def show_shutdown_progress(self):
        self._shutting_down = True
        self._title.setText("Shutting down Scenescape Handheld")
        self._status.setText("Shutting down…")
        self._error_title.setVisible(False)
        self._error.setVisible(False)
        self._quit_btn.setVisible(False)
        self._log.clear()
        self._append_log("Shutting down Scenescape Handheld")

    def show_shutdown_step(self, text: str):
        self._status.setText(text)
        self._append_log(text)

    def _append_log(self, line: str):
        self._log.append(line)

    def _on_failed(self, title: str, detail: str):
        if self._shutting_down:
            return
        self._status.setText(title)
        self._error_title.setText(title)
        self._error_title.setVisible(True)
        self._error.setPlainText(detail)
        self._error.setVisible(True)
        self._quit_btn.setVisible(True)
        self._append_log(f"ERROR: {title}")

    def _on_succeeded(self, ctx: StartupContext):
        if self._shutting_down:
            return
        self._status.setText("Ready")
        self._append_log("→ startup complete")
        self.ready.emit(ctx)

    def finish_shutdown(self):
        self._shutdown_complete = True

    def closeEvent(self, event):
        # QApplication.quit() closes every top-level window first and is
        # cancelled if any of them ignores the close.
        if self._shutdown_complete:
            super().closeEvent(event)
            return
        event.ignore()
        self.shutdownRequested.emit()
