# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Main application window — Qt/WebEngine host for the handheld viewer."""

import json
import logging
import os
import subprocess  # nosec: B404 # used for local process management
import threading
import time
from urllib.parse import urlparse

from PySide6.QtCore import QFile, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript
    from PySide6.QtWebEngineWidgets import QWebEngineView

    _QWEBENGINE_IMPORT_ERROR = None
except ImportError as exc:
    QWebEngineView = None
    QWebEngineScript = None
    QWebEnginePage = QObject
    _QWEBENGINE_IMPORT_ERROR = exc

from handheld.map_manager.scenescape_config import load_scenescape_config
from handheld.ui.app_icon import apply_app_icon
from handheld.ui.notify import user_notice
from handheld.ui.watermark import build_watermark, position_watermark

log = logging.getLogger(__name__)

_WEB_ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "web")


class _ScenescapeWizard(QDialog):
    """!Two-step wizard: (1) connection credentials, (2) scene selection."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connect to Scenescape")
        self.setMinimumWidth(460)
        self.result_credentials: dict | None = None
        self.result_scene: dict | None = None

        self._stack = QStackedWidget()
        self._btn_box = QDialogButtonBox()
        self._btn_back = self._btn_box.addButton("Back", QDialogButtonBox.ButtonRole.ResetRole)
        self._btn_next = self._btn_box.addButton("Next", QDialogButtonBox.ButtonRole.ActionRole)
        self._btn_cancel = self._btn_box.addButton(QDialogButtonBox.StandardButton.Cancel)
        self._btn_back.setEnabled(False)
        self._btn_next.clicked.connect(self._on_next)
        self._btn_back.clicked.connect(self._on_back)
        self._btn_cancel.clicked.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self._stack)
        layout.addWidget(QLabel("Close the on-screen keyboard before pressing Next or Cancel."))
        layout.addWidget(self._btn_box)

        self._build_step1()
        self._build_step2()

    # ── Step 1: credentials ────────────────────────────────────────────────────

    def _build_step1(self):
        from handheld.app_settings import load_app_settings

        settings = load_app_settings()
        linked_uid = str(settings.get("scene_uid") or "").strip()
        linked_name = str(settings.get("scene_name") or "").strip()
        self._has_existing_link = bool(linked_uid)
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(12, 12, 12, 12)
        form.setSpacing(10)
        form.addRow(QLabel("<b>Scenescape Connection</b>"))
        if self._has_existing_link:
            linked_label = linked_name or linked_uid
            self._linked_scene_status = QLabel(f"Currently linked: {linked_label} ({linked_uid})")
            self._linked_scene_status.setWordWrap(True)
            form.addRow(self._linked_scene_status)
            self._btn_remove_link = QPushButton("Remove Existing Link")
            self._btn_remove_link.clicked.connect(self._on_remove_link)
            form.addRow(self._btn_remove_link)
        self._url = QLineEdit(settings.get("url") or "https://")
        self._url.setPlaceholderText("https://192.168.1.10")
        self._user = QLineEdit(settings.get("username") or "")
        self._user.setPlaceholderText("admin")
        self._pw = QLineEdit(settings.get("password") or "")
        self._pw.setEchoMode(QLineEdit.EchoMode.Password)
        self._pw.setPlaceholderText("password")
        form.addRow("URL:", self._url)
        form.addRow("Username:", self._user)
        form.addRow("Password:", self._pw)
        self._step1_status = QLabel("")
        self._step1_status.setWordWrap(True)
        form.addRow(self._step1_status)
        self._stack.addWidget(w)

    # ── Step 2: scene selection ────────────────────────────────────────────────

    def _build_step2(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        layout.addWidget(QLabel("<b>Select or create a scene</b>"))
        self._scene_list = QListWidget()
        self._scene_list.itemDoubleClicked.connect(lambda _: self._on_next())
        layout.addWidget(self._scene_list)
        self._step2_status = QLabel("")
        self._step2_status.setWordWrap(True)
        layout.addWidget(self._step2_status)
        self._stack.addWidget(w)

    def _populate_scenes(self, scenes: list[dict]):
        self._scene_list.clear()
        new_item = QListWidgetItem("＋  Create new scene")
        new_item.setData(Qt.ItemDataRole.UserRole, {"create_new": True})
        self._scene_list.addItem(new_item)
        for s in sorted(scenes, key=lambda x: str(x.get("name") or "").lower()):
            uid = str(s.get("uid") or "")
            name = str(s.get("name") or uid or "Unnamed")
            item = QListWidgetItem(f"{name}  ({uid[:8]}…)" if len(uid) > 8 else name)
            item.setData(
                Qt.ItemDataRole.UserRole,
                {"create_new": False, "scene_uid": uid, "scene_name": name},
            )
            self._scene_list.addItem(item)
        if self._scene_list.count() > 1:
            self._scene_list.setCurrentRow(1)

    # ── Navigation ─────────────────────────────────────────────────────────────

    def _on_next(self):
        if self._stack.currentIndex() == 0:
            self._step1_status.setText("Connecting…")
            QApplication.processEvents()
            url = self._url.text().strip()
            username = self._user.text().strip()
            password = self._pw.text()
            if not url or not username or not password:
                self._step1_status.setText("Please fill in all fields.")
                return
            try:
                from handheld.app_settings import load_app_settings, save_app_settings
                from handheld.map_manager.scenescape_config import build_scene_client
                from handheld.tls_util import skip_tls_verify

                skip = skip_tls_verify({"url": url, "skip_tls": True})
                cfg = {"url": url, "username": username, "password": password, "skip_tls": True}
                client = build_scene_client(cfg)
                if client is None:
                    self._step1_status.setText("Authentication failed — check credentials.")
                    return
                scenes = client.list_scenes()
                settings = load_app_settings()
                settings.update(
                    {"url": url, "username": username, "password": password, "skip_tls": skip}
                )
                save_app_settings(settings)
                self.result_credentials = cfg
                self._populate_scenes(scenes)
                self._step1_status.setText("")
                self._stack.setCurrentIndex(1)
                self._btn_back.setEnabled(True)
                self._btn_next.setText("Link Scene")
            except Exception as exc:
                self._step1_status.setText(f"Connection failed: {exc}")
        else:
            item = self._scene_list.currentItem()
            if item is None:
                self._step2_status.setText("Please select a scene.")
                return
            self.result_scene = item.data(Qt.ItemDataRole.UserRole)
            self.accept()

    def _on_back(self):
        self._stack.setCurrentIndex(0)
        self._btn_back.setEnabled(False)
        self._btn_next.setText("Next")

    def _on_remove_link(self):
        if not getattr(self, "_has_existing_link", False):
            return
        confirm = QMessageBox.question(
            self,
            "Remove Scene Link",
            "Remove the existing linked scene association?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.result_scene = {"remove_link": True}
        self.accept()


class AppSettingsDialog(QDialog):
    """!Single app-managed settings form for the handheld runtime."""

    def _hide_virtual_keyboard(self):
        """!Release the active input method so the OSK cannot stick over the app."""
        for field in getattr(self, "_input_fields", ()):
            try:
                field.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)
                field.clearFocus()
            except Exception:
                pass
        try:
            focus = self.focusWidget()
            if focus is not None:
                focus.clearFocus()
        except Exception:
            pass
        try:
            if self.isVisible():
                self.clearFocus()
        except Exception:
            pass
        try:
            app = QApplication.instance()
            if app is not None:
                active = app.focusWidget()
                if active is not None and active != self:
                    active.clearFocus()
        except Exception:
            pass
        try:
            QGuiApplication.inputMethod().hide()
        except Exception:
            pass
        try:
            QTimer.singleShot(0, lambda: QGuiApplication.inputMethod().hide())
        except Exception:
            pass
        try:
            QApplication.processEvents()
        except Exception:
            pass

    def _finish_accept(self):
        super().accept()

    def _finish_reject(self):
        super().reject()

    def _finish_close(self):
        self._closing = True
        super().close()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("App Settings")
        self.resize(560, 420)
        self._closing = False

        from handheld.app_settings import load_app_settings

        self._settings = load_app_settings()

        form = QFormLayout(self)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(10)

        self._url = QLineEdit(self._settings.get("url") or "https://")
        self._username = QLineEdit(self._settings.get("username") or "")
        self._password = QLineEdit(self._settings.get("password") or "")
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._scene_name = QLineEdit(self._settings.get("scene_name") or "handheld-01")
        self._camera_id = QLineEdit(self._settings.get("camera_id") or "handheld-01")
        self._detection_prompt = QLineEdit(
            (self._settings.get("detection") or {}).get("prompt") or "chair, person, luggage"
        )
        self._rosbridge_port = QSpinBox()
        self._rosbridge_port.setRange(1, 65535)
        self._rosbridge_port.setValue(int(self._settings.get("rosbridge_port") or 9090))
        self._input_fields = (
            self._url,
            self._username,
            self._password,
            self._scene_name,
            self._camera_id,
            self._detection_prompt,
        )

        form.addRow("Scenescape URL", self._url)
        form.addRow("Username", self._username)
        form.addRow("Password", self._password)
        form.addRow("Scene Name", self._scene_name)
        form.addRow("Camera ID", self._camera_id)
        form.addRow("Detection prompt", self._detection_prompt)
        form.addRow("ROS bridge port", self._rosbridge_port)
        form.addRow(QLabel("Close the on-screen keyboard before pressing Save or Cancel."))

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        form.addRow(button_box)

    def accept(self):
        from handheld.app_settings import load_app_settings, save_app_settings

        self._hide_virtual_keyboard()

        cfg = load_app_settings()
        cfg.update(
            {
                "url": self._url.text().strip(),
                "username": self._username.text().strip(),
                "password": self._password.text(),
                "scene_name": self._scene_name.text().strip() or "handheld-01",
                "camera_id": self._camera_id.text().strip() or "handheld-01",
                "rosbridge_port": int(self._rosbridge_port.value()),
                "detection": {
                    "prompt": self._detection_prompt.text().strip() or "chair, person, luggage",
                },
            }
        )
        save_app_settings(cfg)
        QTimer.singleShot(0, self._finish_accept)

    def reject(self):
        self._hide_virtual_keyboard()
        QTimer.singleShot(0, self._finish_reject)

    def closeEvent(self, event):
        if self._closing:
            super().closeEvent(event)
            return
        event.ignore()
        self._hide_virtual_keyboard()
        QTimer.singleShot(0, self._finish_close)


class _BridgeLogHandler(logging.Handler):
    """!Forward Python logs to the JS log panel via a Qt signal."""

    def __init__(self, signal):
        super().__init__()
        self._signal = signal

    def emit(self, record):
        try:
            self._signal.emit(record.levelname, self.format(record))
        except Exception:
            pass


class _UiPromptBridge(QObject):
    """!Private UI-thread prompt bridge (not exposed to QWebChannel)."""

    sceneSelectionRequested = Signal(object)
    snapshotTimeoutRequested = Signal(object)


class JsBridge(QObject):
    """!Python ↔ JS bridge object exposed via QWebChannel as ``window.backend``."""

    # Signals emitted to JS
    slamStateChanged = Signal(str)  # "idle" | "running" | "stopping"
    exportDone = Signal(bool, str)  # success, message
    busyChanged = Signal(bool, str)  # active, status message
    logMessage = Signal(str, str)  # level, text — forwarded to in-app log panel
    detectionStateChanged = Signal(bool)  # enabled
    fullscreenChanged = Signal(bool)  # fullscreen state changed
    floorCalReady = Signal()  # floor plane locked — enable mapping in JS
    floorCalStateChanged = Signal()  # hint/status updated — refresh JS overlay
    sceneLinkChanged = Signal(str, str)  # scene_uid, scene_name — emitted after Link to Scene
    sceneMeshPoseChanged = Signal(
        str, "QVariantList", "QVariantList", "QVariantList"
    )  # uid, translation, rotation, scale
    voiceStateChanged = Signal(str)  # idle | listening | processing | error
    voiceHeard = Signal("QVariantMap")  # {text, intent}
    pairingUriDetected = Signal(str)  # raw s2:// URI from live QR scan
    pairingFinished = Signal("QVariantMap")  # openFromPairing result

    def __init__(
        self,
        slam_proc,
        map_manager,
        restart_wvs,
        cancel_wvs=None,
        parent=None,
        request_shutdown=None,
    ):
        super().__init__(parent)
        self._slam = slam_proc
        self._map_manager = map_manager
        self._restart_wvs = restart_wvs
        self._cancel_wvs = cancel_wvs
        self._request_shutdown = request_shutdown
        self._slam_epoch = 0
        self._slam_op_lock = threading.Lock()
        self._slam_stopping = False
        self._slam_starting = False
        self._reconstruct_running = False
        # Attach log handler — forwards WARNING+ to the JS panel/toasts (INFO stays
        # in handheld.log / stdout only so the UI is not flooded).
        _handler = _BridgeLogHandler(self.logMessage)
        _handler.setLevel(logging.WARNING)
        _handler.setFormatter(logging.Formatter("%(name)s: %(message)s"))
        logging.getLogger().addHandler(_handler)
        from handheld.ui import notify as _notify

        _notify.set_sink(self._deliver_user_notice)
        self._ui_prompt = _UiPromptBridge(self)
        self._ui_prompt.sceneSelectionRequested.connect(self._handle_scene_selection_request)
        self._ui_prompt.snapshotTimeoutRequested.connect(self._handle_snapshot_timeout_request)
        # Scene mesh pose cache/refresh state (server-side, event-driven).
        self._scene_pose_lock = threading.Lock()
        self._scene_pose_refreshing: set[str] = set()
        self._scene_update_mqtt = None
        self._scene_update_topic = None
        self._scene_database_topic = None
        self._s2_health_lock = threading.Lock()
        self._s2_health_checking = False
        self._s2_health_last_check = 0.0
        self._s2_health = {
            "linked": False,
            "scene_uid": "",
            "scene_name": "",
            "rest_alive": False,
            "mqtt_alive": False,
            "mapping_available": False,
            "mapping_method": "",
            "error": "",
            "checked_at": 0.0,
        }
        # Initialize snapshot handler (will be wired to MQTT and canvas in window setup)
        from handheld.ui.snapshot_handler import SnapshotHandler

        self._snapshot_handler = SnapshotHandler(camera_id="handheld-01")
        self._voice = None
        self._pairing_last_uri = ""
        self._pairing_scan_timer = QTimer(self)
        self._pairing_scan_timer.setInterval(300)
        self._pairing_scan_timer.timeout.connect(self._pairing_scan_tick)
        try:
            from handheld.map_manager.scene_library import ensure_active_scene

            ensure_active_scene()
            # The map manager is created before the active scene is chosen, so it
            # would otherwise keep an empty baseline and hide the saved mesh.
            if self._map_manager is not None:
                self._map_manager.reload_baseline_from_disk()
        except Exception:
            log.exception("scene library activate failed")

    def _set_busy(self, active: bool, message: str = "") -> None:
        QTimer.singleShot(0, self, lambda a=active, m=message: self._deliver_busy(a, m))

    def _set_upload_progress(self, label: str, sent: int, total: int) -> None:
        from handheld.sensor_agent.scene_client import format_upload_progress

        self._set_busy(True, format_upload_progress(label, sent, total))

    def _request_dialog_result(
        self,
        signal: Signal,
        payload: dict,
        *,
        wait_timeout_s: float | None = None,
    ) -> dict | None:
        request = {
            "payload": payload,
            "event": threading.Event(),
            "result": None,
        }
        signal.emit(request)
        if wait_timeout_s is None:
            request["event"].wait()
        else:
            if not request["event"].wait(timeout=wait_timeout_s):
                log.error(
                    "Dialog request timed out (type=%s, timeout=%.1fs)", signal, wait_timeout_s
                )
                return None
        return request["result"]

    def _prompt_scene_selection(
        self,
        scenes: list[dict],
        preferred_name: str,
        *,
        allow_create_new: bool = True,
        create_label: str | None = None,
    ) -> dict | None:
        return self._request_dialog_result(
            self._ui_prompt.sceneSelectionRequested,
            {
                "scenes": scenes,
                "preferred_name": preferred_name,
                "allow_create_new": allow_create_new,
                "create_label": create_label,
            },
        )

    def _prompt_snapshot_timeout(self, missing_camera_ids: list[str]) -> bool:
        result = self._request_dialog_result(
            self._ui_prompt.snapshotTimeoutRequested,
            {"missing_camera_ids": missing_camera_ids},
            wait_timeout_s=120.0,
        )
        if result is None:
            return False
        return bool(result.get("continue", False))

    @staticmethod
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

    @Slot(object)
    def _handle_scene_selection_request(self, request: object) -> None:
        payload = request["payload"]
        scenes = payload.get("scenes") or []
        preferred_name = str(payload.get("preferred_name") or "handheld-01")
        allow_create_new = bool(payload.get("allow_create_new", True))
        create_label = payload.get("create_label")

        options = []
        values = {}
        current_index = 0

        if allow_create_new:
            create_label = str(create_label or f"Create new scene from config: {preferred_name}")
            options.append(create_label)
            values[create_label] = {
                "create_new": True,
                "scene_uid": None,
                "scene_name": preferred_name,
            }
        elif create_label:
            create_label = str(create_label)
            options.append(create_label)
            values[create_label] = {
                "create_new": False,
                "scene_uid": None,
                "scene_name": preferred_name,
            }

        start_index = len(options)
        for idx, scene in enumerate(
            sorted(scenes, key=lambda item: str(item.get("name") or "").lower()),
            start=start_index,
        ):
            scene_name = str(scene.get("name") or scene.get("uid") or "Unnamed scene")
            scene_uid = str(scene.get("uid") or "")
            label = f"Attach: {scene_name}"
            if scene_uid:
                label = (
                    f"{label} ({scene_uid[:8]}…)"
                    if len(scene_uid) > 8
                    else f"{label} ({scene_uid})"
                )
            options.append(label)
            values[label] = {
                "create_new": False,
                "scene_uid": scene_uid,
                "scene_name": scene_name,
            }
            if scene_name.lower() == preferred_name.lower():
                current_index = idx

        choice, ok = QInputDialog.getItem(
            self.parent(),
            "Scene not on manager",
            (
                "Select an existing scene, or cancel for Not now:"
                if not allow_create_new
                else f'Scene "{preferred_name}" — Create, Attach, or cancel (Not now):'
            ),
            options,
            current_index,
            False,
        )
        request["result"] = values.get(choice) if ok else None
        request["event"].set()

    @Slot(object)
    def _handle_snapshot_timeout_request(self, request: object) -> None:
        payload = request["payload"]
        missing = payload.get("missing_camera_ids") or []
        detail = ", ".join(str(camera_id) for camera_id in missing) or "unknown cameras"
        box = QMessageBox(self.parent())
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Calibration Snapshots Timed Out")
        box.setText("Not all calibration snapshots were received before the timeout.")
        box.setInformativeText(
            f"Missing snapshots: {detail}\n\n"
            "Choose Continue to proceed without the missing snapshots, or Abort to stop publishing."
        )
        continue_button = box.addButton("Continue", QMessageBox.ButtonRole.AcceptRole)
        abort_button = box.addButton("Abort", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(continue_button)
        box.exec()
        request["result"] = {
            "continue": box.clickedButton() is continue_button
            and box.clickedButton() is not abort_button
        }
        request["event"].set()

    def _bump_slam_epoch(self) -> int:
        """!Invalidate in-flight SLAM helper threads (publish_map, mode switch, …)."""
        self._slam_epoch += 1
        return self._slam_epoch

    def _slam_epoch_alive(self, epoch: int) -> bool:
        return epoch == self._slam_epoch

    @staticmethod
    def _set_cloud_expectation(expect: bool) -> None:
        from handheld.ros import cloud_map_bridge

        cloud_map_bridge.set_expect_cloud(expect)

    def _recover_from_corrupt_db(self, epoch: int, wait_s: float = 6.0) -> bool:
        """!Detect RTAB DB corruption during startup and relaunch with a fresh DB."""
        import time

        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if not self._slam_epoch_alive(epoch):
                return False
            bad, detail = self._slam.consume_db_corruption()
            if bad:
                log.error("Corrupt rtabmap.db detected at startup: %s", detail)
                if self._slam.running:
                    self._slam.stop()
                backup = self._slam.quarantine_db()
                if backup:
                    log.warning("Starting with a fresh map DB (backup: %s)", backup)
                self._slam.start(localization_only=False, load_db=False)
                return True
            time.sleep(0.2)
        return False

    @Slot(bool)
    def startSlam(self, enable_mapping: bool = False):
        """!JS → Python: start SLAM; Map toggle enables growth.

        RTAB-Map always runs in mapping mode (Mem/IncrementalMemory=true).
        When a saved DB exists it is loaded into Working Memory with
        Mem/InitWMWithAllNodes=true; loop closure and proximity detection work
        immediately.  set_mode_localization is intentionally NEVER called:
        that service clears the in-memory vocabulary dictionary, which causes
        rtabmap to write an empty Word table on shutdown.  The next load then
        fails with a loadWordsQuery mismatch → SIGABRT.

        Geometry integration is controlled exclusively by the Python map manager
        (mapping_enabled flag), giving the same user-visible localize-vs-map
        distinction without corrupting the vocabulary.
        """
        if self._slam.running or self._slam_starting:
            log.info("startSlam: ignored — already running or starting")
            return
        from handheld.ros.slam_process import mapping_on_start

        enable_mapping = mapping_on_start(enable_mapping, self._slam.has_saved_db())
        if enable_mapping:
            self._stop_detection_for_mapping()
        if self._cancel_wvs:
            self._cancel_wvs()
        self._set_busy(True, "Starting SLAM…")
        requested_mapping = enable_mapping

        def _run():
            self._slam_starting = True
            try:
                pending_mapping = requested_mapping
                mapping_enabled = requested_mapping
                needs_floor = False
                load_db = False
                with self._slam_op_lock:
                    epoch = self._bump_slam_epoch()
                    if self._map_manager:
                        self._map_manager.reset_live()
                        self._map_manager.set_slam_running(True)
                        # Always check if floor calibration is needed on fresh starts
                        # (floor plane is required for localization too, not just mapping).
                        if self._map_manager.needs_floor_calibration(for_mapping=True):
                            needs_floor = True
                            mapping_enabled = False
                        else:
                            mapping_enabled = requested_mapping
                        self._map_manager.set_mapping_enabled(mapping_enabled)
                    load_db = self._slam.has_saved_db()
                    if load_db:
                        log.info(
                            "SLAM from saved rtabmap.db (mapping=%s, opencl_gpu=True)",
                            pending_mapping,
                        )
                        self._slam.start(
                            localization_only=not pending_mapping,
                            load_db=True,
                            opencl_gpu=True,
                        )
                        if self._recover_from_corrupt_db(epoch):
                            load_db = False
                    else:
                        log.info(
                            "SLAM fresh start (mapping mode%s)",
                            ", mapping after floor cal"
                            if needs_floor
                            else (
                                ""
                                if pending_mapping
                                else ", RTAB-Map map builds; mapping gated off"
                            ),
                        )
                        self._slam.start(
                            localization_only=not pending_mapping,
                            load_db=False,
                            opencl_gpu=True,
                        )
                if not self._slam_epoch_alive(epoch):
                    log.info("startSlam: cancelled — stop requested during startup")
                    with self._slam_op_lock:
                        if self._slam.running:
                            self._slam.stop()
                        if self._map_manager:
                            self._map_manager.set_slam_running(False)
                    return
                if needs_floor and self._map_manager:
                    self._map_manager.begin_floor_calibration(pending_mapping=pending_mapping)
                    log.info("Floor calibration started (mapping deferred until floor locked)")
                self._emit_slam_state("running")
                self._set_cloud_expectation(True)
                from handheld.map_manager.session_recorder import get_recorder

                get_recorder().begin()
                threading.Thread(
                    target=self._slam_diagnostics,
                    args=(epoch,),
                    daemon=True,
                ).start()
                if needs_floor:
                    self.floorCalStateChanged.emit()
                    threading.Thread(
                        target=self._wait_floor_cal_mapping,
                        args=(epoch,),
                        daemon=True,
                    ).start()
                else:
                    threading.Thread(
                        target=self._publish_rtabmap_cloud,
                        args=(epoch,),
                        daemon=True,
                    ).start()
                # set_mode_localization is never called — it destroys the vocabulary.
                # RTAB-Map stays in mapping mode; the map manager gates session capture
                # / preview via mapping_enabled.  set_mode_mapping is still called
                # when resuming a saved DB in mapping mode so the WM is fully writable.
                if load_db and mapping_enabled and not needs_floor:
                    threading.Thread(
                        target=self._enable_mapping_after_start,
                        args=(epoch,),
                        daemon=True,
                    ).start()
            except Exception:
                log.exception("startSlam failed")
                if self._map_manager:
                    self._map_manager.set_slam_running(False)
                self._emit_slam_state("idle")
            finally:
                self._slam_starting = False
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True, name="slam-start").start()

    def _wait_floor_cal_mapping(self, epoch: int) -> None:
        """!Poll floor calibration until mapping can unlock."""
        import time

        from handheld.map_manager import config as map_config

        threading.Thread(
            target=self._publish_rtabmap_cloud,
            args=(epoch,),
            daemon=True,
        ).start()
        self._set_odom_reset_countdown(map_config.FLOOR_CAL_ODOM_RESET_COUNTDOWN)
        try:
            # Tap-to-set-floor waits on the user; allow a few minutes, not 60 s.
            for _ in range(3000):
                time.sleep(0.1)
                if not self._slam_epoch_alive(epoch):
                    log.info("floor cal: aborted — SLAM epoch changed (during scan)")
                    return
                if self._map_manager and self._map_manager.consume_mapping_unlock():
                    log.info("Floor calibrated — enabling mapping")
                    # RTAB-Map is already mapping (fresh start launches in mapping mode);
                    # only the map-manager mapping gate needs to open now that the floor
                    # frame is established.  No set_mode service call required.
                    self._map_manager.set_mapping_enabled(True)
                    self.floorCalReady.emit()
                    return
            log.warning("Floor calibration timed out — mapping still disabled")
            user_notice(
                "No floor set — mapping stays off. Stop and start again to retry.", "warning"
            )
        finally:
            # The node is already gone when Stop aborts calibration. ros2 param set
            # then waits out its timeout and logs "Could not set rgbd_odometry reset".
            if self._slam_epoch_alive(epoch) and self._slam.running:
                self._set_odom_reset_countdown(map_config.ODOM_RESET_COUNTDOWN)

    @staticmethod
    def _set_odom_reset_countdown(frame_count: int) -> None:
        """!Set RGB-D odometry's reset delay; calibration uses a longer grace window."""
        env = os.environ.copy()
        env["FASTDDS_BUILTIN_TRANSPORTS"] = "UDPv4"
        try:
            result = subprocess.run(
                [
                    "ros2",
                    "param",
                    "set",
                    "/rgbd_odometry",
                    "Odom/ResetCountdown",
                    str(int(frame_count)),
                ],
                env=env,
                timeout=6,
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                log.info("rgbd_odometry reset countdown set to %d frames", frame_count)
            else:
                log.warning(
                    "Could not set rgbd_odometry reset countdown: %s",
                    result.stderr.strip(),
                )
        except Exception as exc:
            log.warning("Could not set rgbd_odometry reset countdown: %s", exc)

    def _publish_rtabmap_cloud(self, epoch: int) -> None:
        """!Ask rtabmap to republish /cloud_map so late subscribers receive the map."""
        import time

        from handheld.ros import cloud_map_bridge

        env = os.environ.copy()
        env["FASTDDS_BUILTIN_TRANSPORTS"] = "UDPv4"
        req = "{global_map: true, optimized: true, graph_only: false}"
        services = ("/rtabmap/publish_map", "/publish_map")
        deadline = time.monotonic() + 30.0
        for delay in (2.0, 5.0, 10.0):
            if not self._slam_epoch_alive(epoch):
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(delay, remaining))
            if not self._slam_epoch_alive(epoch):
                return
            if cloud_map_bridge.has_cloud():
                log.info("cloud_map already cached — publish_map not needed")
                return
            for svc in services:
                try:
                    result = subprocess.run(
                        ["ros2", "service", "call", svc, "rtabmap_msgs/srv/PublishMap", req],
                        env=env,
                        timeout=12,
                        capture_output=True,
                        text=True,
                    )
                    if result.returncode == 0:
                        log.info("publish_map via %s — cloud_map refresh requested", svc)
                        break
                    log.warning("publish_map %s failed: %s", svc, result.stderr.strip())
                except subprocess.TimeoutExpired:
                    log.warning("publish_map %s timed out", svc)
                except Exception as exc:
                    log.warning("publish_map %s: %s", svc, exc)

    def _enable_mapping_after_start(self, epoch: int) -> None:
        """!Switch rtabmap to mapping mode once the node is accepting services."""
        import time

        for delay in (2.0, 4.0, 8.0):
            time.sleep(delay)
            if not self._slam_epoch_alive(epoch):
                return
            self._call_mode_service(True)
            return

    @Slot(bool)
    def setMappingMode(self, mapping_enabled: bool):
        """!JS → Python: toggle map-growth. Localization and mapping both use iGPU ORB.

        RTAB-Map stays in mapping mode. Localization does not call
        set_mode_localization — that service empties the Word table.
        """
        requested = mapping_enabled
        needs_floor = False
        if self._map_manager and requested:
            if self._map_manager.needs_floor_calibration(for_mapping=True):
                if not self._slam.running:
                    log.info("setMappingMode: floor cal deferred until SLAM is running")
                else:
                    needs_floor = True
        mapping_gate = False if needs_floor else requested
        if requested:
            self._stop_detection_for_mapping()
        if self._map_manager:
            self._map_manager.set_mapping_enabled(mapping_gate)

        if needs_floor:
            label = "Finding floor…"
        else:
            label = "Enabling mapping…" if requested else "Enabling localization…"
        self._set_busy(True, label)

        def _run():
            try:
                if needs_floor:
                    threading.Thread(
                        target=self._wait_floor_cal_mapping,
                        args=(self._slam_epoch,),
                        daemon=True,
                    ).start()
                    return
                # In-process mapping gate only.  Never call set_mode_localization:
                # it wipes the vocabulary.  ORB stays on the iGPU in both modes.
                if requested:
                    self._call_mode_service(True)
            finally:
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True).start()

    def _stop_detection_for_mapping(self) -> None:
        """!Turn object detection off so mapping can use the iGPU. Does not resume."""
        from handheld.detection.control import get_detection_enabled, set_detection_enabled

        if not get_detection_enabled():
            return
        set_detection_enabled(False)
        self.detectionStateChanged.emit(False)
        log.info("Detection disabled for mapping")

    @Slot(str)
    def setLocState(self, state: str):
        """!JS → Python: forward localization state for map-integration gating."""
        if self._map_manager:
            self._map_manager.set_loc_state(state)

    @Slot(float, float, result=bool)
    def tapFloor(self, u: float, v: float) -> bool:
        """!JS → Python: user tapped the camera image at normalised (u, v) to set the floor."""
        if not self._map_manager:
            return False
        return bool(self._map_manager.request_floor_tap(u, v))

    def _call_mode_service(self, mapping_enabled: bool):
        """!Ask RTAB-Map to enter mapping mode. Localization is never requested.

        ``set_mode_localization`` clears the in-memory vocabulary and then writes
        an empty Word table on shutdown, which Scenescape rejects on mapping-bundle
        PUT. The localize-vs-map UX is the Python ``mapping_enabled`` gate only.
        """
        if not mapping_enabled:
            log.info(
                "Localization stays in mapping-mode RTAB-Map — not calling "
                "set_mode_localization (it empties the Word table)",
            )
            return
        services = ("/rtabmap/set_mode_mapping", "/set_mode_mapping")
        env = os.environ.copy()
        env["FASTDDS_BUILTIN_TRANSPORTS"] = "UDPv4"
        for svc in services:
            try:
                result = subprocess.run(
                    ["ros2", "service", "call", svc, "std_srvs/srv/Empty"],
                    env=env,
                    timeout=8,
                    capture_output=True,
                    text=True,
                )
                if result.returncode == 0:
                    log.info("setMappingMode via %s", svc)
                    return
                log.warning("setMappingMode %s failed: %s", svc, result.stderr.strip())
            except subprocess.TimeoutExpired:
                log.warning("setMappingMode %s timed out", svc)
            except Exception as exc:
                log.warning("setMappingMode %s: %s", svc, exc)

    def _slam_diagnostics(self, epoch: int):
        """!Log available ROS topics 12 s after SLAM starts via the rclpy node."""
        import time

        time.sleep(12)
        if not self._slam_epoch_alive(epoch):
            return
        from handheld.ros import cloud_map_bridge

        topics = cloud_map_bridge.get_topic_list()
        if topics:
            log.info("ROS topics (%d): %s", len(topics), ", ".join(sorted(topics)))
        else:
            log.warning("ROS topics: none visible (rclpy node not ready?)")

    def _stop_slam_blocking(self) -> None:
        """!Stop RTAB-Map and persist the session. Caller owns busy/_slam_stopping."""
        self._emit_slam_state("stopping")
        with self._slam_op_lock:
            self._bump_slam_epoch()
            # Mark SLAM not-running FIRST so map-manager callbacks (cloud-map
            # preview, session capture) bail out immediately and release the
            # shared map lock.  Otherwise autosave below can block indefinitely
            # behind a busy ROS callback holding the same lock (this was the
            # "stopping SLAM hangs" bug).
            if self._map_manager:
                self._map_manager.cancel_floor_calibration()
                self._map_manager.set_slam_running(False)
            if self._slam.running:
                log.info(
                    "stopSlam: shutting down RTAB-Map (may take up to ~30 s on large maps)",
                )
                self._slam.stop()
        log.info("stopSlam: persisting session snapshot")
        if self._map_manager:
            self._map_manager.autosave_session()
        from handheld.map_manager.session_recorder import get_recorder

        get_recorder().end()
        self._set_cloud_expectation(False)
        self._emit_slam_state("idle")
        log.info("stopSlam: SLAM stopped")
        self._restart_wvs()

    @Slot()
    def stopSlam(self):
        """!JS → Python: stop SLAM (runs in background thread to avoid freezing UI)."""
        if self._slam_stopping:
            return
        self._slam_stopping = True
        self._bump_slam_epoch()
        self._set_busy(True, "Stopping SLAM…")

        def _stop():
            try:
                self._stop_slam_blocking()
            except Exception:
                log.exception("stopSlam failed")
                self._emit_slam_state("idle")
            finally:
                self._slam_stopping = False
                self._set_busy(False, "")

        threading.Thread(target=_stop, daemon=True, name="slam-stop").start()

    @Slot()
    def stopMapping(self):
        """!JS → Python: save the live mapping session, then stop SLAM.

        Voice ``stop mapping`` must not drop into localization — that leaves
        ``baseline.glb`` unwritten and Send Map disabled.
        """
        if self._slam_stopping:
            return
        self._slam_stopping = True
        self._bump_slam_epoch()
        self._set_busy(True, "Saving map…")

        def _run():
            save_ok = True
            save_msg = ""
            stopped = False
            try:
                if self._map_manager is not None:
                    self._map_manager.set_slam_running(False)
                self._set_busy(True, "Pausing mapping…")
                self._stop_slam_blocking()
                stopped = True
                if self._map_manager is not None:
                    self._set_busy(True, "Creating mesh…")
                    save_ok, save_msg = self._map_manager.save_map_local(
                        on_progress=lambda m: self._set_busy(True, m),
                    )
                    log.info("stopMapping save: %s — %s", "OK" if save_ok else "FAIL", save_msg)
                    if save_ok:
                        save_msg = self._append_bundle_status(save_msg)
                    self._map_manager.set_mapping_enabled(False)
                parts = [p for p in (save_msg, "SLAM stopped") if p]
                self._emit_export_done(save_ok, " · ".join(parts))
            except Exception as exc:
                log.exception("stopMapping failed")
                if not stopped:
                    try:
                        self._stop_slam_blocking()
                    except Exception:
                        log.exception("stopMapping: SLAM stop after failure also failed")
                        self._emit_slam_state("idle")
                self._emit_export_done(False, str(exc))
            finally:
                self._slam_stopping = False
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True, name="slam-stop-mapping").start()

    @Slot()
    def saveMap(self):
        """!JS → Python: save map locally (no Scenescape upload).

        "Save" must persist the SLAM map, not just the viewer artifact.  rtabmap
        only serializes rtabmap.db on a clean shutdown, so when SLAM is running we
        stop it first (flushing the DB), write the mesh and mapping_bundle.zip,
        and leave the session stopped.  The user saves by stopping mapping; SLAM
        is not started again.
        """
        if self._map_manager is None:
            self._emit_export_done(False, "Map manager not configured")
            return

        self._set_busy(True, "Creating mesh…")

        def _run():
            try:
                was_running = self._pause_mapping_for_mesh()
                self._set_busy(True, "Creating mesh…")
                ok, msg = self._map_manager.save_map_local(
                    on_progress=lambda m: self._set_busy(True, m),
                )
                if ok:
                    msg = self._append_bundle_status(msg)
                if was_running and self._map_manager is not None:
                    self._map_manager.set_mapping_enabled(False)
                self._emit_export_done(ok, msg)
            except Exception as exc:
                log.exception("saveMap failed")
                self._emit_export_done(False, str(exc))
            finally:
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True).start()

    def setup_mqtt_snapshots(self, mqtt_agent) -> None:
        """!Wire MQTT snapshot requests to canvas capture.

        @param mqtt_agent  MqttAgent instance for MQTT pub/sub.
        """
        if not mqtt_agent:
            log.warning("MQTT agent not available for snapshot handler")
            return
        try:
            from handheld.app_settings import load_app_settings
            from handheld.ui.snapshot_handler import TOPIC_CMD_CAMERA, parse_snapshot_command

            camera_id = (
                str(load_app_settings().get("camera_id") or "handheld-01").strip() or "handheld-01"
            )
            self._snapshot_handler.set_camera_id(camera_id)

            def _on_mqtt_command(client, userdata, message):
                try:
                    raw = message.payload.decode("utf-8", errors="replace")
                    command = parse_snapshot_command(raw)
                    if not command:
                        return
                    log.info("Snapshot %s for camera %s", command, camera_id)
                    self._snapshot_handler.handle_command(command)
                except Exception as exc:
                    log.exception("Error handling MQTT snapshot command: %s", exc)

            cmd_topic = TOPIC_CMD_CAMERA.format(camera_id=camera_id)
            previous = getattr(self, "_snapshot_cmd_topic", None)
            if previous and previous != cmd_topic:
                mqtt_agent.remove_subscription(previous)
            mqtt_agent.add_subscription(cmd_topic, _on_mqtt_command, qos=1)
            self._snapshot_cmd_topic = cmd_topic

            def _publish_mqtt(topic: str, message: str) -> None:
                """Publish MQTT message."""
                if mqtt_agent._client:
                    mqtt_agent._client.publish(topic, message, qos=1)

            # Canvas capture callback will be set up after window loads
            self._snapshot_handler.set_callbacks(
                on_canvas_snapshot=self._capture_snapshot_jpeg,
                on_publish=_publish_mqtt,
            )
            log.info("MQTT snapshot handler registered for %s", camera_id)
        except Exception as exc:
            log.exception("Failed to setup MQTT snapshots: %s", exc)

    @Slot(bool, result=str)
    def captureCanvas(self, decorated: bool) -> str:
        """!JS → Python: capture canvas to base64 JPEG.

        @param decorated  If True, include detection overlays (if available).
        @return           Base64-encoded JPEG or empty string on error.
        """
        try:
            # This method is called from JS via QWebChannel
            # The actual canvas capture happens in JavaScript and returns base64 data
            # This is a placeholder that the JS will invoke to trigger snapshot saving
            # For now, return empty (JS will handle canvas capture and pass it back)
            log.debug("captureCanvas requested (decorated=%s)", decorated)
            return ""
        except Exception as exc:
            log.exception("captureCanvas failed: %s", exc)
            return ""

    @staticmethod
    def _capture_snapshot_jpeg(decorated: bool) -> bytes | None:
        """!Capture the latest RealSense color frame for MQTT snapshot replies."""
        try:
            import cv2

            from handheld.detection.ros_sources import snapshot_color

            frame, _ = snapshot_color()
            if frame is None:
                return None
            if decorated:
                from handheld.detection import overlay

                state = overlay.snapshot()
                fps = state.get("fps")
                if isinstance(fps, (int, float)) and float(fps) > 0:
                    cv2.putText(
                        frame,
                        f"FPS {float(fps):.1f}",
                        (12, 28),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.75,
                        (0, 220, 0),
                        2,
                        cv2.LINE_AA,
                    )
                for detection in state.get("detections", []):
                    bbox = detection.get("bbox") or detection.get("bounding_box_px") or detection
                    if not isinstance(bbox, dict):
                        continue
                    x = int(round(float(bbox.get("x", 0))))
                    y = int(round(float(bbox.get("y", 0))))
                    width = int(round(float(bbox.get("width", 0))))
                    height = int(round(float(bbox.get("height", 0))))
                    if width <= 0 or height <= 0:
                        continue
                    label = str(detection.get("category") or "object")
                    confidence = detection.get("confidence")
                    distance = detection.get("distance")
                    if isinstance(confidence, (int, float)):
                        label = f"{label} {float(confidence):.2f}"
                    if isinstance(distance, (int, float)) and float(distance) > 0:
                        label = f"{label} {float(distance):.2f}m"
                    cv2.rectangle(frame, (x, y), (x + width, y + height), (0, 220, 0), 2)
                    cv2.putText(
                        frame,
                        label,
                        (x, max(18, y - 6)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.55,
                        (0, 220, 0),
                        2,
                        cv2.LINE_AA,
                    )
            ok, encoded = cv2.imencode(".jpg", frame)
            return bytes(encoded) if ok else None
        except Exception:
            log.exception("snapshot frame capture failed")
            return None

    def _flush_slam_db(self) -> bool:
        """!Clean-stop SLAM so rtabmap.db is serialized. Leaves SLAM stopped.

        @return True if a usable rtabmap.db is on disk after the stop.
        """
        self._emit_slam_state("stopping")
        with self._slam_op_lock:
            self._bump_slam_epoch()
            # Drop Python-side mapping before the node exits so tag detection
            # releases CPU during the shutdown wait and the mesh that follows.
            if self._map_manager:
                self._map_manager.set_slam_running(False)
            self._slam.stop()
            if not self._slam.has_saved_db():
                self._set_cloud_expectation(False)
                self._emit_slam_state("idle")
                return False
        return True

    def _pause_mapping_for_mesh(self) -> bool:
        """!Stop live mapping and AprilTag detection before a heavy mesh export.

        Returns True when SLAM was running. The session stays stopped; saving is
        part of the user ending a mapping pass.
        """
        was = bool(self._slam.running)
        if self._map_manager is not None:
            self._map_manager.set_slam_running(False)
        if was:
            self._set_busy(True, "Pausing mapping…")
            self._stop_slam_blocking()
        return was

    def _resume_slam_from_db(self, *, opencl_gpu: bool | None = None) -> bool:
        """!Start SLAM from the flushed rtabmap.db.

        Always starts in mapping mode so the DB loads into Working Memory. The
        Python map manager's mapping_enabled flag gates geometry integration;
        set_mode_localization is never used.
        """
        mapping_enabled = self._map_manager.mapping_enabled
        if opencl_gpu is None:
            opencl_gpu = self._slam.opencl_gpu
        with self._slam_op_lock:
            if not self._slam.has_saved_db():
                self._set_cloud_expectation(False)
                self._emit_slam_state("idle")
                return False
            epoch = self._bump_slam_epoch()
            self._map_manager.reset_live()
            self._map_manager.set_slam_running(True)
            self._map_manager.set_mapping_enabled(mapping_enabled)
            self._slam.start(
                localization_only=not mapping_enabled,
                load_db=True,
                opencl_gpu=opencl_gpu,
            )
        self._emit_slam_state("running")
        self._set_cloud_expectation(True)
        threading.Thread(
            target=self._slam_diagnostics,
            args=(epoch,),
            daemon=True,
        ).start()
        threading.Thread(
            target=self._publish_rtabmap_cloud,
            args=(epoch,),
            daemon=True,
        ).start()
        if mapping_enabled:
            threading.Thread(
                target=self._enable_mapping_after_start,
                args=(epoch,),
                daemon=True,
            ).start()
        return True

    def _reload_slam(self, *, opencl_gpu: bool | None = None) -> bool:
        """!Clean-stop SLAM (flushing rtabmap.db) and resume from it in the current
        mode (mapping vs localization).  Keeps the user in their session — no app
        exit.  Returns False if the DB holds no usable map after the stop.
        """
        if not self._flush_slam_db():
            return False
        return self._resume_slam_from_db(opencl_gpu=opencl_gpu)

    def _write_local_mapping_bundle(self) -> tuple[bool, str]:
        """!Zip the flushed rtabmap.db + baseline so Send Map can PUT it as-is."""
        from handheld.map_manager import mapping_bundle
        from handheld.map_manager.scenescape_sync import _camera_id

        self._set_busy(True, "Creating .zip bundle…")
        return mapping_bundle.write_local_bundle(camera_id=_camera_id())

    def _append_bundle_status(self, msg: str) -> str:
        ok, detail = self._write_local_mapping_bundle()
        if ok:
            return msg + " · mapping bundle ready"
        log.warning("mapping bundle not written: %s", detail)
        return msg + f" · mapping bundle not written ({detail})"

    @Slot()
    def restartSlam(self):
        """!JS → Python: reload SLAM from the saved map to recover a stalled
        relocalization.  This is the manual stop/start fix, automated — the reload
        repopulates Working Memory so loop closure can match the mapped area again."""
        if self._map_manager is None or not self._slam.running:
            return
        self._set_busy(True, "Recovering localization…")

        def _run():
            try:
                log.info("Auto-recovery: reloading SLAM from saved map (relocalization stalled)")
                self._reload_slam()
            except Exception:
                log.exception("restartSlam failed")
            finally:
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True).start()

    @Slot()
    def exportAndSend(self):
        """!JS → Python: export GLB, upload to Scenescape if configured, commit baseline."""
        if self._map_manager is None:
            self._emit_export_done(False, "Map manager not configured")
            return

        log.info("Publish to Scenescape requested")
        self._set_busy(True, "Saving and sending…")

        def _run():
            try:
                was_running = self._pause_mapping_for_mesh()
                ok, msg = self._map_manager.commit_and_upload()
                if ok:
                    msg = self._append_bundle_status(msg)
                if was_running and self._map_manager is not None:
                    self._map_manager.set_mapping_enabled(False)
                log.info("Publish to Scenescape: %s — %s", "OK" if ok else "FAIL", msg)
                self._emit_export_done(ok, msg)
            except Exception as exc:
                log.exception("exportAndSend failed")
                self._emit_export_done(False, str(exc))
            finally:
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True).start()

    @Slot()
    @Slot()
    def linkScene(self):
        """!JS → Python: open the connection wizard and link to a Scenescape scene."""
        wizard = _ScenescapeWizard(self.parent())
        if wizard.exec() != QDialog.DialogCode.Accepted:
            self._emit_export_done(False, "Link to scene cancelled")
            return
        creds = wizard.result_credentials
        scene_choice = wizard.result_scene
        if not scene_choice:
            self._emit_export_done(False, "Link to scene cancelled")
            return
        if not creds and not bool(scene_choice.get("remove_link")):
            self._emit_export_done(False, "Link to scene cancelled")
            return

        self._set_busy(True, "Linking to Scenescape scene…")

        def _run():
            try:
                from handheld.app_settings import load_app_settings, save_app_settings
                from handheld.map_manager import config as mm_config
                from handheld.map_manager.scenescape_config import build_scene_client
                from handheld.map_manager.scenescape_sync import _camera_id, _intrinsics_dict

                if bool(scene_choice.get("remove_link")):
                    existing = load_app_settings()
                    camera_id = (
                        str(existing.get("camera_id") or _camera_id()).strip() or "handheld-01"
                    )
                    existing.update({"scene_uid": "", "scene_name": "", "camera_id": camera_id})
                    save_app_settings(existing)
                    self._clear_scene_update_subscription()
                    self.sceneLinkChanged.emit("", "")
                    self._emit_export_done(True, "Scene link removed")
                    return

                client = build_scene_client(creds)
                if client is None:
                    self._emit_export_done(False, "Authentication failed")
                    return

                glb_path = (
                    mm_config.BASELINE_GLB if os.path.isfile(mm_config.BASELINE_GLB) else None
                )
                mesh_uploaded = False

                if scene_choice.get("create_new"):
                    scene_name = str(creds.get("scene_name") or "handheld-01")
                    try:
                        if glb_path:
                            self._set_busy(True, "Creating scene with map…")
                            try:
                                scene_uid = client.create_scene_with_map(
                                    scene_name,
                                    glb_path,
                                    on_progress=lambda sent, total: self._set_upload_progress(
                                        "Uploading mesh",
                                        sent,
                                        total,
                                    ),
                                )
                                mesh_uploaded = True
                            except Exception as exc:
                                log.warning(
                                    "create_scene_with_map failed (%s) — linking existing name "
                                    "and uploading",
                                    exc,
                                )
                                scene_uid = client.ensure_scene_uid("", scene_name)
                        else:
                            scene_uid = client.ensure_scene_uid("", scene_name)
                    except Exception as exc:
                        self._emit_export_done(False, f"Failed to create scene: {exc}")
                        return
                else:
                    scene_uid = str(scene_choice.get("scene_uid") or "")
                    scene_name = str(scene_choice.get("scene_name") or "")
                    if not scene_uid:
                        self._emit_export_done(False, "No scene selected")
                        return
                    try:
                        client.get_scene(scene_uid)
                    except Exception as exc:
                        self._emit_export_done(False, f"Selected scene is not available: {exc}")
                        return

                # Register handheld camera on the scene.
                camera_id = _camera_id()
                intrinsics = _intrinsics_dict()
                if intrinsics is not None:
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
                        log.warning("Camera registration skipped: %s", exc)

                settings = load_app_settings()
                settings.update(
                    {"scene_uid": scene_uid, "scene_name": scene_name, "camera_id": camera_id}
                )
                save_app_settings(settings)
                self.sceneLinkChanged.emit(scene_uid, scene_name)
                self._refresh_s2_link_health_async(scene_uid, scene_name, force=True)

                # Upload GLB immediately if one already exists and was not sent at create.
                if glb_path and not mesh_uploaded:
                    self._set_busy(True, "Uploading mesh to scene…")
                    try:
                        from handheld.app_settings import slam_backend

                        scene_uid = client.upload_map(
                            scene_uid,
                            glb_path,
                            scene_name=scene_name,
                            allow_recreate_on_500=True,
                            on_progress=lambda sent, total: self._set_upload_progress(
                                "Uploading mesh",
                                sent,
                                total,
                            ),
                            source=slam_backend(),
                        )
                        mesh_uploaded = True
                        settings = load_app_settings()
                        settings.update(
                            {
                                "scene_uid": scene_uid,
                                "scene_name": scene_name,
                                "camera_id": camera_id,
                            }
                        )
                        save_app_settings(settings)
                        self.sceneLinkChanged.emit(scene_uid, scene_name)
                    except Exception as exc:
                        log.warning("GLB upload at link time failed: %s", exc)
                        self._emit_export_done(
                            False,
                            f"Linked to scene '{scene_name}' ({scene_uid}) — mesh upload "
                            f"failed: {exc}",
                        )
                        return

                if mesh_uploaded:
                    self._emit_export_done(
                        True, f"Linked and mesh uploaded to scene '{scene_name}' ({scene_uid})"
                    )
                else:
                    self._emit_export_done(True, f"Linked to scene '{scene_name}' ({scene_uid})")

                self._kick_scene_pose_refresh(scene_uid)
            except Exception as exc:
                log.exception("linkScene failed")
                self._emit_export_done(False, str(exc))
            finally:
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True).start()

    @Slot()
    def processScan(self):
        """!JS → Python: legacy name; runs the server-side reconstruction flow."""
        self.reconstructScene()

    @Slot()
    def reconstructScene(self):
        """!JS → Python: upload keyframes and start a world-model reconstruction.

        The manager owns the job. This returns as soon as the job is accepted; a
        background poller posts a notice when a candidate mesh is ready. Nothing
        replaces the scene's default map — the user reviews it in Scenescape.
        """
        if self._reconstruct_running:
            user_notice("A reconstruction is already in progress", "info")
            return
        self._reconstruct_running = True
        self._set_busy(True, "Uploading keyframes…")

        def _run():
            try:
                from handheld.map_manager.scenescape_config import (
                    build_scene_client,
                    load_scenescape_config,
                )
                from handheld.map_manager.scenescape_sync import push_keyframes_to_scenescape

                cfg = load_scenescape_config() or {}
                scene_uid = str(cfg.get("scene_uid") or "").strip()
                if not scene_uid:
                    self._emit_export_done(
                        False, "Link a scene first (Send Map) before reconstructing"
                    )
                    return
                client = build_scene_client(cfg)
                if client is None:
                    self._emit_export_done(
                        False, "Scenescape credentials missing — open App Settings"
                    )
                    return
                camera_id = str(cfg.get("camera_id") or "handheld-01")

                ok, msg = push_keyframes_to_scenescape(
                    scene_uid,
                    client,
                    camera_id,
                    on_progress=lambda m: self._set_busy(True, m),
                )
                if not ok:
                    self._emit_export_done(False, msg)
                    return

                self._set_busy(True, "Starting reconstruction…")
                try:
                    job = client.start_reconstruction(scene_uid)
                except Exception as exc:
                    self._emit_export_done(False, f"Could not start reconstruction: {exc}")
                    return
                request_id = str(job.get("request_id") or "")
                method = str(job.get("method") or "world model")
                self._set_busy(False, "")
                user_notice(
                    f"{msg}. {method} reconstruction started — you'll be notified when a "
                    "candidate mesh is ready.",
                    "success",
                )
                self._poll_reconstruction(client, scene_uid, request_id, method)
            except Exception as exc:
                log.exception("reconstructScene failed")
                self._emit_export_done(False, str(exc))
            finally:
                self._set_busy(False, "")
                self._reconstruct_running = False

        threading.Thread(target=_run, daemon=True, name="reconstruct").start()

    def _poll_reconstruction(self, client, scene_uid: str, request_id: str, method: str) -> None:
        """!Poll the manager until the job finalizes; notify, never block the UI."""
        import time as _time

        deadline = _time.monotonic() + 30 * 60
        delay = 5.0
        misses = 0
        while _time.monotonic() < deadline:
            _time.sleep(delay)
            try:
                status = client.reconstruction_status(scene_uid, request_id)
            except Exception as exc:
                misses += 1
                # WARNING lines surface as toasts; one dropped poll is not news.
                if misses == 4:
                    log.warning("Reconstruction status unreachable for %d polls: %s", misses, exc)
                else:
                    log.info("Reconstruction poll failed (%d): %s", misses, exc)
                delay = min(delay * 1.5, 30.0)
                continue
            misses = 0
            state = str(status.get("state") or "")
            if status.get("finalized"):
                art = status.get("artifact") or {}
                n = len((art.get("manifest") or {}).get("cameras") or [])
                user_notice(
                    f"{method} mesh ready for review in Scenescape"
                    + (f" ({n} camera poses proposed)" if n else "")
                    + ". It is not the default map until you set it.",
                    "success",
                )
                return
            if state == "failed" or status.get("error"):
                user_notice(
                    f"{method} reconstruction failed: {status.get('error') or 'unknown error'}",
                    "error",
                )
                return
            delay = min(delay * 1.5, 30.0)
        user_notice(f"{method} reconstruction is still running; check Scenescape later.", "warning")

    @Slot()
    def publishScene(self):
        """!JS → Python: PUT the already-saved mesh + mapping bundle to the linked scene.

        Does not create the mesh or zip — Save Map does that. If either file is
        missing, upload what is present and report the rest as not sent.
        """
        self.publishSceneWithOptions(True)

    @Slot(bool)
    def publishSceneWithOptions(self, replace_map: bool = True):
        """!JS → Python: publish mesh/bundle; *replace_map* controls GLB overwrite."""
        if self._map_manager is None:
            self._emit_export_done(False, "Map manager not configured")
            return

        log.info("Publish scene to Scenescape requested (replace_map=%s)", replace_map)
        self._set_busy(True, "Uploading map…")

        def _run():
            try:
                from handheld.app_settings import load_app_settings, save_app_settings
                from handheld.map_manager import mapping_bundle
                from handheld.map_manager.scenescape_config import (
                    build_scene_client,
                    load_scenescape_config,
                )
                from handheld.map_manager.scenescape_sync import push_to_linked_scene

                if not mapping_bundle.saved_mesh_ready():
                    self._emit_export_done(False, "No saved mesh — save the map locally first")
                    return
                if mapping_bundle.saved_bundle_ready():
                    log.info("Publish scene: uploading saved mesh and mapping bundle")
                else:
                    log.info("Publish scene: uploading saved mesh (no mapping bundle on disk)")

                cfg = load_scenescape_config() or {}
                scene_uid = str(cfg.get("scene_uid") or "").strip()
                scene_name = str(cfg.get("scene_name") or "handheld-01").strip() or "handheld-01"

                # Create / Attach / Not now when unlinked or stale UID.
                need_link = not scene_uid
                client = None
                if not need_link:
                    client = build_scene_client(cfg)
                    if client is None:
                        self._emit_export_done(False, "Scenescape credentials missing")
                        return
                    try:
                        client.get_scene(scene_uid)
                    except Exception:
                        need_link = True
                        scene_uid = ""

                if need_link:
                    self._set_busy(False, "")
                    client = client or build_scene_client(cfg)
                    if client is None:
                        self._emit_export_done(
                            False, "Scenescape credentials missing — open App Settings"
                        )
                        return
                    try:
                        scenes = client.list_scenes()
                    except Exception as exc:
                        self._emit_export_done(False, f"Could not list scenes: {exc}")
                        return
                    # Quiet attach on exact name match.
                    match = next(
                        (
                            s
                            for s in scenes
                            if str(s.get("name") or "").strip().lower() == scene_name.lower()
                        ),
                        None,
                    )
                    if match and str(match.get("uid") or "").strip():
                        scene_uid = str(match["uid"]).strip()
                        scene_name = str(match.get("name") or scene_name).strip() or scene_name
                    else:
                        choice = self._prompt_scene_selection(
                            scenes,
                            scene_name,
                            allow_create_new=True,
                            create_label=f'Create "{scene_name}"',
                        )
                        if choice is None:
                            self._emit_export_done(
                                False, "Upload cancelled — still mapping locally"
                            )
                            return
                        if choice.get("create_new"):
                            try:
                                scene_uid = client.ensure_scene_uid("", scene_name)
                            except Exception as exc:
                                self._emit_export_done(False, f"Failed to create scene: {exc}")
                                return
                        else:
                            scene_uid = str(choice.get("scene_uid") or "").strip()
                            scene_name = (
                                str(choice.get("scene_name") or scene_name).strip() or scene_name
                            )
                        if not scene_uid:
                            self._emit_export_done(False, "Upload cancelled — no scene selected")
                            return
                    settings = load_app_settings()
                    settings.update(
                        {
                            "scene_uid": scene_uid,
                            "scene_name": scene_name,
                            "camera_id": str(
                                settings.get("camera_id") or cfg.get("camera_id") or "handheld-01"
                            ),
                        }
                    )
                    save_app_settings(settings)
                    self.sceneLinkChanged.emit(scene_uid, scene_name)
                    self._set_busy(True, "Uploading map…")

                if replace_map:
                    from handheld.map_manager.apriltag_align import glb_replace_allowed
                    from handheld.map_manager.apriltag_scene_align import fetch_scene_markers

                    meta = {}
                    try:
                        store = getattr(self._map_manager, "_store", None)
                        if store is not None:
                            meta = dict(getattr(store, "meta", None) or {})
                    except Exception:
                        meta = {}
                    markers = None
                    if client is not None and scene_uid:
                        try:
                            markers = fetch_scene_markers(client, scene_uid)
                        except Exception as exc:
                            log.warning("Could not fetch scene markers for GLB replace: %s", exc)
                    try:
                        from handheld.map_manager.tag_observations import get_tag_store

                        live = get_tag_store().centers_map()
                        cached = meta.get("tag_centers_map") or {}
                        if live and len(live) >= len(cached):
                            meta["tag_centers_map"] = {
                                str(tid): xyz.reshape(3).tolist() for tid, xyz in live.items()
                            }
                    except Exception:
                        log.debug("live tag centers unavailable for GLB replace", exc_info=True)
                    allowed, why = glb_replace_allowed(meta, markers)
                    log.info("GLB replace alignment: %s — %s", "OK" if allowed else "BLOCK", why)
                    if not allowed:
                        self._emit_export_done(False, why)
                        return

                scene_uid, msg, complete = push_to_linked_scene(
                    on_progress=lambda m: self._set_busy(True, m),
                    replace_map=bool(replace_map),
                )
                ok = bool(complete)
                log.info(
                    "Publish scene: %s uid=%s — %s",
                    "OK" if ok else "FAIL",
                    scene_uid or "-",
                    msg,
                )
                self._emit_export_done(ok, msg)
            except Exception as exc:
                log.exception("publishScene failed")
                self._emit_export_done(False, str(exc))
            finally:
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True).start()

    @Slot()
    def pullSceneGlb(self):
        """!JS → Python: download the shared scene GLB into the local map frame."""
        if self._map_manager is None:
            self._emit_export_done(False, "Map manager not configured")
            return
        self._set_busy(True, "Downloading scene map…")

        def _run():
            try:
                from handheld.map_manager.scenescape_sync import install_scene_glb_locally

                ok, msg = install_scene_glb_locally(
                    on_progress=lambda m: self._set_busy(True, m),
                )
                log.info("pullSceneGlb: %s — %s", "OK" if ok else "FAIL", msg)
                self._emit_export_done(ok, msg)
            except Exception as exc:
                log.exception("pullSceneGlb failed")
                self._emit_export_done(False, str(exc))
            finally:
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True).start()

    @Slot(result="QVariantMap")
    def getSceneMapPlan(self) -> dict:
        """!JS → Python: whether Send should confirm GLB replace vs keep."""
        try:
            from handheld.map_manager.scenescape_config import (
                build_scene_client,
                load_scenescape_config,
            )

            cfg = load_scenescape_config() or {}
            scene_uid = str(cfg.get("scene_uid") or "").strip()
            camera_id = str(cfg.get("camera_id") or "").strip()
            if not scene_uid:
                return {"ok": False, "error": "No scene linked", "has_map": False}
            client = build_scene_client(cfg)
            if not client:
                return {"ok": False, "error": "Credentials missing", "has_map": False}
            scene = client.get_scene(scene_uid)
            has_map = bool(scene.get("map"))
            from handheld.app_settings import slam_backend

            source = str(scene.get("map_source") or "").strip()
            contributor = str(scene.get("map_contributor") or "").strip()
            same = (not has_map) or (not source) or source == slam_backend()
            return {
                "ok": True,
                "has_map": has_map,
                "map_source": source,
                "map_contributor": contributor,
                "apriltag_size": scene.get("apriltag_size"),
                "suggest_replace": same,
                "camera_id": camera_id,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc), "has_map": False}

    @Slot(result="QVariantMap")
    def getTagAlignStatus(self) -> dict:
        """!JS → Python: live AprilTag observation summary while mapping."""
        try:
            from handheld.map_manager.tag_observations import get_tag_store

            summary = get_tag_store().summary()
            mapping = bool(self._map_manager and self._map_manager.mapping_enabled)
            return {"ok": True, "mapping": mapping, **summary}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "unique_tags": 0}

    @Slot()
    def alignToSceneTags(self):
        """!Tags are placed when the map is saved, not while walking."""
        count = 0
        try:
            from handheld.map_manager.tag_observations import get_tag_store

            count = get_tag_store().unique_count()
        except Exception:
            log.exception("alignToSceneTags: tag count failed")
        self._emit_export_done(
            True,
            f"AprilTags are placed when the map is saved ({count} sampled)",
        )

    @Slot()
    def recallMap(self):
        """!JS → Python: pull the linked scene's mesh + shared mapping bundle
        (SLAM DB + baseline) from Scenescape and cache them locally, the same
        artifacts a restarting handheld reloads from its own disk cache."""
        if self._map_manager is None:
            self._emit_export_done(False, "Map manager not configured")
            return
        if self._slam.running:
            self._emit_export_done(False, "Stop SLAM before downloading a map from Scenescape")
            return

        log.info("Download map from Scenescape requested")
        self._set_busy(True, "Downloading map…")

        def _run():
            try:
                from handheld.map_manager.scenescape_sync import pull_scene_map

                ok, msg = pull_scene_map(on_progress=lambda m: self._set_busy(True, m))
                log.info("Recall map: %s — %s", "OK" if ok else "FAIL", msg)
                self._emit_export_done(ok, msg)
            except Exception as exc:
                log.exception("recallMap failed")
                self._emit_export_done(False, str(exc))
            finally:
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True).start()

    @Slot()
    def clearMap(self):
        """!JS → Python: delete all persisted map data and stop SLAM if running."""
        if self._map_manager is None:
            self._emit_export_done(False, "Map manager not configured")
            return

        # Prevent clearing while SLAM is actively mapping (race condition risk).
        # User must wait for SLAM to stop naturally or click "Stop SLAM" first.
        if self._slam and self._slam.running:
            self._emit_export_done(
                False, "Cannot clear map while SLAM is running. Please stop SLAM first."
            )
            return

        self._bump_slam_epoch()
        self._set_busy(True, "Clearing map…")

        def _run():
            try:
                from handheld.map_manager.session_recorder import get_recorder

                get_recorder().end()
                with self._slam_op_lock:
                    self._bump_slam_epoch()
                    if self._slam.running:
                        log.info("clearMap: stopping SLAM before delete")
                        self._slam.stop()
                    if self._map_manager:
                        self._map_manager.set_slam_running(False)
                self._set_cloud_expectation(False)
                ok, msg = self._map_manager.clear_all_maps()
                try:
                    from handheld.map_manager.tag_observations import get_tag_store

                    get_tag_store().clear()
                except Exception:
                    pass
                self._emit_slam_state("idle")
                self._emit_export_done(ok, msg)
                self._restart_wvs()
            except Exception as exc:
                log.exception("clearMap failed")
                self._emit_export_done(False, str(exc))
            finally:
                self._set_busy(False, "")

        threading.Thread(target=_run, daemon=True, name="map-clear").start()

    def _attach_scene_camera(self) -> str:
        """!Register this device on the open scene and listen for snapshot requests."""
        from handheld.map_manager.scenescape_config import load_scenescape_config
        from handheld.map_manager.scenescape_sync import register_open_scene_camera

        camera_id = register_open_scene_camera()
        cfg = load_scenescape_config() or {}
        self._ensure_scene_update_subscription(str(cfg.get("scene_uid") or ""))
        if self._scene_update_mqtt is not None:
            self.setup_mqtt_snapshots(self._scene_update_mqtt)
        return camera_id

    def _detach_scene_camera(self) -> None:
        """!Remove this device from the scene. Local close still proceeds on failure."""
        from handheld.map_manager.scenescape_sync import remove_open_scene_camera

        remove_open_scene_camera()

    @Slot()
    def closeApp(self):
        """!JS → Python: quit the application."""
        if self._request_shutdown is not None:
            self._request_shutdown()
            return
        self.prepare_shutdown()
        QApplication.instance().quit()

    def prepare_shutdown(self):
        """!Stop voice services and detach this camera before app shutdown."""
        if self._voice is not None:
            try:
                self._voice.shutdown()
            except Exception:
                log.exception("Could not stop voice services")
            self._voice = None
        try:
            self._detach_scene_camera()
        except Exception:
            log.warning("Could not remove handheld camera on quit", exc_info=True)

    @Slot(result="QVariantList")
    def listScenes(self) -> list:
        """!JS → Python: scene gallery cards."""
        from handheld.map_manager import config as mm_config
        from handheld.map_manager.scene_library import load_library

        out = []
        for scene in load_library():
            sid = scene.get("id") or ""
            thumb = os.path.join(mm_config.scene_map_dir(sid), "thumbnail.jpg")
            glb = os.path.join(mm_config.scene_map_dir(sid), "baseline.glb")
            out.append(
                {
                    "id": sid,
                    "scene_name": scene.get("scene_name") or "Untitled",
                    "scene_uid": scene.get("scene_uid") or "",
                    "url": scene.get("url") or "",
                    "has_map": os.path.isfile(glb) and os.path.getsize(glb) > 0,
                    "thumbnail": f"/scene_thumb/{sid}.jpg" if os.path.isfile(thumb) else "",
                }
            )
        return out

    @Slot(str, result="QVariantMap")
    def saveSceneThumbnail(self, data_url: str) -> dict:
        """!JS → Python: store the orbit view as this scene's gallery thumbnail."""
        try:
            import base64

            from handheld.map_manager import config as mm_config

            sid = mm_config.active_scene_id()
            if not sid:
                return {"ok": False, "error": "no active scene"}
            raw = str(data_url or "")
            comma = raw.find(",")
            if comma >= 0:
                raw = raw[comma + 1 :]
            jpeg = base64.b64decode(raw, validate=False)
            if len(jpeg) < 32 or not jpeg.startswith(b"\xff\xd8"):
                return {"ok": False, "error": "empty thumbnail"}
            dest = os.path.join(mm_config.scene_map_dir(sid), "thumbnail.jpg")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(jpeg)
            os.replace(tmp, dest)
            return {"ok": True}
        except Exception as exc:
            log.exception("saveSceneThumbnail failed")
            return {"ok": False, "error": str(exc)}

    @Slot(str, result="QVariantMap")
    def getScene(self, scene_id: str) -> dict:
        """!JS → Python: full scene record for the edit form."""
        try:
            from handheld.map_manager.scene_library import get_scene

            scene = get_scene(scene_id)
            if scene is None:
                return {"ok": False, "error": "not found"}
            return {"ok": True, "scene": scene}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @Slot(str, result="QVariantMap")
    def openScene(self, scene_id: str) -> dict:
        """!JS → Python: activate a library scene and enter the session.

        Only the local switch happens here; registering the camera on the manager
        (login + REST + MQTT) runs in the background so the gallery can show
        progress and the session view opens immediately.
        """
        try:
            from handheld.map_manager.scene_library import activate_scene

            if self._slam.running:
                return {"ok": False, "error": "Stop SLAM before opening another scene"}
            scene = activate_scene(scene_id)
            if self._map_manager is not None:
                self._map_manager.switch_scene()
            if str(scene.get("scene_uid") or "").strip():
                self._attach_scene_camera_async()
            return {"ok": True, "scene": scene}
        except Exception as exc:
            log.exception("openScene failed")
            return {"ok": False, "error": str(exc)}

    def _attach_scene_camera_async(self) -> None:
        thread = getattr(self, "_attach_thread", None)
        if thread is not None and thread.is_alive():
            return

        def _run():
            try:
                self._attach_scene_camera()
            except Exception as exc:
                log.warning("Could not add handheld camera: %s", exc)
                user_notice(
                    f"Scene opened, but the camera could not be registered: {exc}", "warning"
                )

        self._attach_thread = threading.Thread(target=_run, daemon=True, name="attach-scene-camera")
        self._attach_thread.start()

    @Slot(result="QVariantMap")
    def attachSceneCamera(self) -> dict:
        """!JS → Python: re-add the camera after the session view is restored."""
        try:
            self._attach_scene_camera_async()
            return {"ok": True}
        except Exception as exc:
            log.warning("Could not add handheld camera: %s", exc)
            return {"ok": False, "error": str(exc)}

    @Slot(result="QVariantMap")
    def closeSceneToGallery(self) -> dict:
        """!JS → Python: leave session UI (map stays on disk for the active scene)."""
        try:
            if self._slam.running:
                return {"ok": False, "error": "Stop SLAM before closing the scene"}
            if self._map_manager:
                self._map_manager.autosave_session()
            warning = ""
            try:
                self._detach_scene_camera()
            except Exception as exc:
                log.warning("Could not remove handheld camera: %s", exc)
                warning = str(exc)
            result = {"ok": True}
            if warning:
                result["warning"] = warning
            return result
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @Slot("QVariantMap", result="QVariantMap")
    def upsertScene(self, fields) -> dict:
        """!JS → Python: create or update a gallery scene card."""
        try:
            from handheld.map_manager.scene_library import upsert_scene

            payload = dict(fields or {})
            scene = upsert_scene(payload)
            return {"ok": True, "scene": scene}
        except Exception as exc:
            log.exception("upsertScene failed")
            return {"ok": False, "error": str(exc)}

    @Slot(str, result="QVariantMap")
    def deleteScene(self, scene_id: str) -> dict:
        """!JS → Python: remove a gallery scene and its map dir."""
        try:
            from handheld.map_manager.scene_library import delete_scene

            ok = delete_scene(scene_id)
            return {"ok": ok}
        except Exception as exc:
            log.exception("deleteScene failed")
            return {"ok": False, "error": str(exc)}

    @Slot()
    def startPairingScan(self):
        """!JS → Python: begin decoding RealSense color frames for s2:// QR codes."""
        self._pairing_last_uri = ""
        if not self._pairing_scan_timer.isActive():
            self._pairing_scan_timer.start()
            log.info("Pairing QR scan started")

    @Slot()
    def stopPairingScan(self):
        """!JS → Python: stop live QR decoding."""
        if self._pairing_scan_timer.isActive():
            self._pairing_scan_timer.stop()
            log.info("Pairing QR scan stopped")
        self._pairing_last_uri = ""

    def _pairing_scan_tick(self) -> None:
        try:
            import cv2

            from handheld.detection.ros_sources import snapshot_color
            from handheld.map_manager.scene_pairing import parse

            frame, _ = snapshot_color()
            if frame is None:
                return
            detector = getattr(self, "_qr_detector", None)
            if detector is None:
                detector = cv2.QRCodeDetector()
                self._qr_detector = detector
            data, _pts, _ = detector.detectAndDecode(frame)
            if not data:
                return
            pairing = parse(data)
            if pairing is None:
                return
            uri = str(data).strip()
            if uri == self._pairing_last_uri:
                return
            self._pairing_last_uri = uri
            log.info("Pairing QR detected host=%s user=%s", pairing["host"], pairing["username"])
            self.pairingUriDetected.emit(uri)
            self._run_js(f"window.__onPairingUri && window.__onPairingUri({json.dumps(uri)});")
        except Exception:
            log.debug("pairing scan tick failed", exc_info=True)

    @Slot("QVariantMap")
    def openFromPairing(self, fields) -> None:
        """!JS → Python: login, resolve fingerprint, save scene, open session (iOS parity)."""
        payload = dict(fields or {})
        self._set_busy(True, "Pairing with scene…")

        def _run():
            result = {"ok": False, "error": "Pairing failed"}
            try:
                result = self._open_from_pairing_blocking(payload)
            except Exception as exc:
                log.exception("openFromPairing failed")
                if self._is_auth_failure(exc):
                    result = {"ok": False, "error": "Incorrect password", "auth_failed": True}
                else:
                    result = {"ok": False, "error": str(exc)}
            finally:
                self._set_busy(False, "")
            QTimer.singleShot(0, self, lambda r=result: self._deliver_pairing_finished(r))

        threading.Thread(target=_run, daemon=True, name="scene-pairing").start()

    def _deliver_pairing_finished(self, result: dict) -> None:
        self.pairingFinished.emit(result)
        self._run_js(
            f"window.__onPairingFinished && window.__onPairingFinished({json.dumps(result)});"
        )

    def _open_from_pairing_blocking(self, fields: dict) -> dict:
        from handheld.map_manager.scene_library import activate_scene, upsert_scene
        from handheld.map_manager.scene_pairing import matches, parse
        from handheld.sensor_agent.scene_client import SceneClient

        password = str(fields.get("password") or "")
        pairing_key = str(fields.get("pairing_key") or "").strip().lower()
        url = str(fields.get("url") or "").strip()
        username = str(fields.get("username") or "").strip()
        skip_tls = bool(fields.get("skip_tls", True))
        scene_name = str(fields.get("scene_name") or "").strip()
        scene_id = str(fields.get("id") or "").strip() or None

        if not password:
            return {"ok": False, "error": "Enter the manager password", "auth_failed": False}
        if not pairing_key:
            # Allow raw URI passthrough from the scanner path.
            raw = str(fields.get("pairing_uri") or "")
            pairing = parse(raw)
            if pairing is None:
                return {"ok": False, "error": "That QR code is not a Scenescape scene code"}
            pairing_key = pairing["key"]
            url = url or pairing["manager_url"]
            username = username or pairing["username"]
            if not scene_name:
                scene_name = pairing["scene_name"]

        if not url or not username:
            return {"ok": False, "error": "Manager URL and username are required"}
        if not scene_name:
            return {"ok": False, "error": "Scene name is required"}

        client = SceneClient(url, ca_cert=False if skip_tls else True)
        try:
            client.login(username, password)
        except Exception as exc:
            if self._is_auth_failure(exc):
                return {
                    "ok": False,
                    "error": "Incorrect password",
                    "auth_failed": True,
                }
            raise
        scenes = client.list_scenes()
        hits = [
            s
            for s in scenes
            if matches(str(s.get("name") or ""), str(s.get("uid") or ""), pairing_key)
        ]
        if not hits:
            return {"ok": False, "error": "No scene on the manager matches that QR code"}
        if len(hits) > 1:
            return {"ok": False, "error": "Multiple scenes match that QR code"}
        match = hits[0]
        entry = {
            "id": scene_id,
            "url": url,
            "username": username,
            "password": password,
            "skip_tls": skip_tls,
            "scene_name": str(match.get("name") or scene_name),
            "scene_uid": str(match.get("uid") or ""),
            "pairing_key": "",
            "detection_prompt": str(fields.get("detection_prompt") or "person, chair"),
            "detection_enabled": bool(fields.get("detection_enabled", False)),
        }
        saved = upsert_scene(entry)
        activate_scene(saved["id"])
        if self._map_manager is not None:
            self._map_manager.switch_scene()
        log.info(
            "Paired scene '%s' (%s) from QR",
            saved.get("scene_name"),
            saved.get("scene_uid"),
        )
        return {"ok": True, "scene": saved}

    @staticmethod
    def _is_auth_failure(exc: BaseException) -> bool:
        msg = str(exc or "").lower()
        return (
            "incorrect password" in msg
            or "incorrect username" in msg
            or "not authenticated" in msg
            or "login failed (401" in msg
            or "login failed (403" in msg
            or "http 401" in msg
            or "http 403" in msg
            or "unauthorized" in msg
        )

    @Slot("QVariantMap")
    def verifyManagerLogin(self, fields) -> None:
        """!JS → Python: probe manager auth and resolve the scene by name before a local save."""
        payload = dict(fields or {})
        self._set_busy(True, "Checking credentials…")

        def _run():
            result = {"ok": False, "error": "Login check failed"}
            try:
                result = self._verify_manager_login_blocking(payload)
            except Exception as exc:
                log.exception("verifyManagerLogin failed")
                if self._is_auth_failure(exc):
                    result = {"ok": False, "error": "Incorrect password", "auth_failed": True}
                else:
                    result = {"ok": False, "error": str(exc)}
            finally:
                self._set_busy(False, "")
            QTimer.singleShot(0, self, lambda r=result: self._deliver_pairing_finished(r))

        threading.Thread(target=_run, daemon=True, name="scene-login-check").start()

    def _verify_manager_login_blocking(self, fields: dict) -> dict:
        from handheld.sensor_agent.scene_client import SceneClient

        url = str(fields.get("url") or "").strip()
        username = str(fields.get("username") or "").strip()
        password = str(fields.get("password") or "")
        skip_tls = bool(fields.get("skip_tls", True))
        if not url or not username or not password:
            return {"ok": False, "error": "URL, username, and password are required"}
        client = SceneClient(url, ca_cert=False if skip_tls else True)
        try:
            client.login(username, password)
        except Exception as exc:
            if self._is_auth_failure(exc):
                return {"ok": False, "error": "Incorrect password", "auth_failed": True}
            raise
        result = {"ok": True}
        # Managers without scene QR codes are linked by name alone; resolve the
        # UID now so the session can register its camera without a Publish first.
        scene_name = str(fields.get("scene_name") or "").strip()
        if scene_name:
            try:
                scenes = client.list_scenes()
            except Exception as exc:
                log.warning("Could not list scenes to resolve '%s': %s", scene_name, exc)
                scenes = []
            hits = [
                s
                for s in scenes
                if str(s.get("name") or "").strip().lower() == scene_name.lower()
                and str(s.get("uid") or "").strip()
            ]
            if len(hits) == 1:
                result["scene_uid"] = str(hits[0]["uid"]).strip()
                result["scene_name"] = str(hits[0].get("name") or scene_name).strip()
            elif len(hits) > 1:
                return {
                    "ok": False,
                    "error": f"Multiple scenes named '{scene_name}' on the manager",
                }
        return result

    def _ensure_voice(self):
        """!Lazy-create the voice controller on first use."""
        if self._voice is None:
            from handheld.voice.controller import VoiceController

            self._voice = VoiceController(self)
            self._voice.voiceStateChanged.connect(
                self.voiceStateChanged,
                Qt.ConnectionType.QueuedConnection,
            )
            self._voice.utteranceReady.connect(
                self._on_voice_utterance,
                Qt.ConnectionType.QueuedConnection,
            )
        return self._voice

    def _on_voice_utterance(self, transcript: str) -> None:
        from handheld.voice.phrases import utterance_payload

        payload = utterance_payload(transcript)
        if payload["text"]:
            log.info("Voice heard %r → %s", payload["text"], payload["intent"] or "unrecognized")
        self.voiceHeard.emit(payload)
        self._run_js(f"window.__onVoiceHeard && window.__onVoiceHeard({json.dumps(payload)});")

    def _run_js(self, script: str) -> None:
        """!Run JS in the WebEngine page.

        QWebChannel signals are unreliable from worker threads.
        """
        win = self.parent()
        view = getattr(win, "_view", None) if win is not None else None
        if view is None:
            return
        view.page().runJavaScript(script)

    def _deliver_user_notice(self, text: str, tone: str) -> None:
        """!Sink for ``handheld.ui.notify.user_notice`` — hops to the GUI thread."""
        QTimer.singleShot(
            0,
            self,
            lambda t=text, k=tone: self._run_js(
                f"window.__onUserNotice && window.__onUserNotice({json.dumps(t)}, {json.dumps(k)});"
            ),
        )

    def _emit_slam_state(self, state: str) -> None:
        """!Publish SLAM state on the GUI thread and into JS."""
        QTimer.singleShot(0, self, lambda s=state: self._deliver_slam_state(s))

    def _deliver_slam_state(self, state: str) -> None:
        self.slamStateChanged.emit(state)
        self._run_js(f"window.__onSlamState && window.__onSlamState({json.dumps(state)});")

    def _deliver_busy(self, active: bool, message: str) -> None:
        self.busyChanged.emit(active, message)
        self._run_js(
            f"window.__onBusyChanged && window.__onBusyChanged({json.dumps(bool(active))}, "
            f"{json.dumps(message or '')});",
        )

    def _emit_export_done(self, ok: bool, message: str) -> None:
        """!Publish export/clear result on the GUI thread and into JS.

        QWebChannel signals from worker threads are unreliable — Clear Map
        completing on a background thread was silently dropped, so the viewer
        kept the previous cloud and ignored a later identical 'start mapping'.
        """
        QTimer.singleShot(0, self, lambda o=ok, m=message: self._deliver_export_done(o, m))

    def _deliver_export_done(self, ok: bool, message: str) -> None:
        self.exportDone.emit(ok, message)
        self._run_js(
            f"window.__onExportDone && window.__onExportDone({json.dumps(bool(ok))}, "
            f"{json.dumps(message or '')});",
        )

    @Slot(str)
    def submitVoiceTranscript(self, text: str):
        """!Inject a transcript as if Whisper produced it (tests / debug)."""
        self._on_voice_utterance(text)

    @Slot(bool)
    def setVoiceEnabled(self, enabled: bool):
        """!JS → Python: rail mic listen-session toggle."""
        self._ensure_voice().set_listen_session(bool(enabled))

    @Slot(result="QVariantList")
    def getLinkedScene(self) -> list:
        """!JS → Python: return [scene_uid, scene_name] from config, or ['', '']."""
        try:
            from handheld.map_manager.scenescape_config import load_scenescape_config

            cfg = load_scenescape_config() or {}
            uid = str(cfg.get("scene_uid") or "").strip()
            name = str(cfg.get("scene_name") or "").strip()
            return [uid, name]
        except Exception:
            return ["", ""]

    def _refresh_s2_link_health_async(
        self,
        scene_uid: str,
        scene_name: str,
        *,
        force: bool = False,
    ) -> None:
        """!Validate the linked scene off the UI thread.

        The initial validation happens once. Later checks are driven by the
        Scenescape ``cmd/database`` MQTT notification, rather than polling.
        """
        with self._s2_health_lock:
            if self._s2_health_checking:
                return
            if not force and self._s2_health_last_check > 0.0:
                return
            self._s2_health_checking = True

        uid = str(scene_uid or "").strip()
        name = str(scene_name or "").strip()

        def _run():
            rest_alive = False
            mqtt_alive = False
            mapping_available = False
            mapping_method = ""
            error_msg = ""
            link_deleted = False
            client = None
            try:
                # Ensure scene-update subscription is active so MQTT health is meaningful.
                self._ensure_scene_update_subscription(uid)
                mqtt_alive = bool(self._scene_update_mqtt and self._scene_update_mqtt.connected)

                from handheld.map_manager.scenescape_config import build_scene_client

                cfg = load_scenescape_config() or {}
                client = build_scene_client(cfg)
                if not client:
                    error_msg = "REST auth unavailable"
                else:
                    client.get_scene(uid)
                    rest_alive = True
                    try:
                        mapping = client.mapping_service_status()
                        mapping_available = bool(mapping.get("available"))
                        mapping_method = str(mapping.get("method") or "")
                    except Exception as exc:
                        log.info("Mapping service status unavailable: %s", exc)
            except Exception as exc:
                error_msg = str(exc)
                response = getattr(exc, "response", None)
                if (
                    getattr(response, "status_code", None) == 404
                    and client is not None
                    and self._scene_link_confirmed_deleted(client, uid)
                ):
                    self._clear_deleted_scene_link(uid)
                    link_deleted = True
            finally:
                checked_at = time.time()
                with self._s2_health_lock:
                    self._s2_health = {
                        "linked": bool(uid) and not link_deleted,
                        "scene_uid": "" if link_deleted else uid,
                        "scene_name": "" if link_deleted else name,
                        "rest_alive": rest_alive,
                        "mqtt_alive": mqtt_alive,
                        "mapping_available": mapping_available,
                        "mapping_method": mapping_method,
                        "error": "Linked scene was deleted on Scenescape"
                        if link_deleted
                        else error_msg,
                        "checked_at": checked_at,
                    }
                    self._s2_health_last_check = time.monotonic()
                    self._s2_health_checking = False

        threading.Thread(target=_run, daemon=True, name="s2-link-health").start()

    def _scene_link_confirmed_deleted(self, client, scene_uid: str) -> bool:
        """!True only when *scene_uid* is absent from the scene list.

        A lone GET /scene/<uid> 404 after a failed mapping-bundle upload can be a
        transient manager blip (the aborted PUT left nginx/Django recovering).
        Clearing the link on that 404 alone made Recall Map impossible even though
        the scene still existed.
        """
        try:
            listed = {str(item.get("uid") or "") for item in client.list_scenes()}
        except Exception:
            log.warning(
                "Could not confirm deletion of scene %s — keeping the local link",
                scene_uid,
            )
            return False
        return scene_uid not in listed

    def _clear_deleted_scene_link(self, scene_uid: str) -> None:
        """!Forget the persisted link if *scene_uid* was deleted on Scenescape."""
        from handheld.app_settings import load_app_settings, save_app_settings

        linked = load_app_settings()
        if str(linked.get("scene_uid") or "").strip() != scene_uid:
            return
        camera_id = str(linked.get("camera_id") or "handheld-01")
        linked.update({"scene_uid": "", "scene_name": "", "camera_id": camera_id})
        save_app_settings(linked)
        self._clear_scene_update_subscription()
        with self._s2_health_lock:
            self._s2_health = {
                "linked": False,
                "scene_uid": "",
                "scene_name": "",
                "rest_alive": False,
                "mqtt_alive": False,
                "error": "Linked scene was deleted on Scenescape",
                "checked_at": time.time(),
            }
            self._s2_health_last_check = time.monotonic()
        self.sceneLinkChanged.emit("", "")
        log.warning("Cleared deleted Scenescape scene link %s", scene_uid)

    @Slot(result="QVariantMap")
    def getS2LinkHealth(self) -> dict:
        """!JS -> Python: return cached link health and trigger background refresh."""
        try:
            cfg = load_scenescape_config() or {}
            uid = str(cfg.get("scene_uid") or "").strip()
            name = str(cfg.get("scene_name") or "").strip()

            if not uid:
                self._clear_scene_update_subscription()
                out = {
                    "linked": False,
                    "scene_uid": "",
                    "scene_name": "",
                    "rest_alive": False,
                    "mqtt_alive": False,
                    "mapping_available": False,
                    "mapping_method": "",
                    "error": "Not linked",
                    "checked_at": time.time(),
                }
                with self._s2_health_lock:
                    self._s2_health = out
                return out

            self._refresh_s2_link_health_async(uid, name)
            with self._s2_health_lock:
                cached = dict(self._s2_health)

            # Keep scene identity in sync even before the first health refresh returns.
            cached["linked"] = True
            cached["scene_uid"] = uid
            cached["scene_name"] = name
            if self._scene_update_mqtt is not None:
                cached["mqtt_alive"] = bool(self._scene_update_mqtt.connected)
            return cached
        except Exception as exc:
            return {
                "linked": False,
                "scene_uid": "",
                "scene_name": "",
                "rest_alive": False,
                "mqtt_alive": False,
                "mapping_available": False,
                "mapping_method": "",
                "error": str(exc),
                "checked_at": time.time(),
            }

    @Slot(result="QVariantMap")
    def getS2MqttConfig(self) -> dict:
        """!JS -> Python: derive websocket MQTT endpoint from Scenescape API URL."""
        try:
            cfg = load_scenescape_config() or {}
            base_url = str(cfg.get("url") or "").strip()
            scene_uid = str(cfg.get("scene_uid") or "").strip()
            # Return the cached pose synchronously (no network on the UI thread); a
            # background refresh + CMD_SCENE_UPDATE subscription keep it current.
            scene_pose = self._scene_pose_cached(scene_uid)
            scene_mesh_translation = scene_pose["scene_mesh_translation"]
            scene_mesh_rotation = scene_pose["scene_mesh_rotation"]
            scene_mesh_scale = scene_pose["scene_mesh_scale"]
            scene_mesh_pose_ok = scene_pose["scene_mesh_pose_ok"]
            if scene_uid:
                self._kick_scene_pose_refresh(scene_uid)

            if not base_url:
                return {
                    "url": "",
                    "urls": [],
                    "topic_prefix": "scenescape/regulated/scene/",
                    "scene_mesh_translation": scene_mesh_translation,
                    "scene_mesh_rotation": scene_mesh_rotation,
                    "scene_mesh_scale": scene_mesh_scale,
                    "scene_mesh_pose_ok": scene_mesh_pose_ok,
                }

            parsed = urlparse(base_url)
            host = parsed.hostname or self._resolve_mqtt_broker_host(cfg)
            # Prefer secure websocket first; keep WS fallbacks for deployments where
            # TLS is terminated elsewhere.
            ws_primary = f"wss://{host}/mqtt"
            ws_443_fallback = f"ws://{host}:443/mqtt"
            ws_fallback = f"ws://{host}/mqtt"

            return {
                "url": ws_primary,
                "urls": [ws_primary, ws_443_fallback, ws_fallback],
                "topic_prefix": "scenescape/regulated/scene/",
                "scene_mesh_translation": scene_mesh_translation,
                "scene_mesh_rotation": scene_mesh_rotation,
                "scene_mesh_scale": scene_mesh_scale,
                "scene_mesh_pose_ok": scene_mesh_pose_ok,
            }
        except Exception:
            return {
                "url": "",
                "urls": [],
                "topic_prefix": "scenescape/regulated/scene/",
                "scene_mesh_translation": [0.0, 0.0, 0.0],
                "scene_mesh_rotation": [0.0, 0.0, 0.0],
                "scene_mesh_scale": [1.0, 1.0, 1.0],
                "scene_mesh_pose_ok": False,
            }

    def _scene_pose_cached(self, scene_uid: str) -> dict:
        """!Return the on-disk cached mesh pose for *scene_uid* (no network)."""
        from handheld.map_manager.scene_pose_cache import load_cached_pose

        cached = load_cached_pose(scene_uid)
        if cached:
            return {
                "scene_mesh_translation": cached["translation"],
                "scene_mesh_rotation": cached["rotation"],
                "scene_mesh_scale": cached["scale"],
                "scene_mesh_pose_ok": True,
            }
        return {
            "scene_mesh_translation": [0.0, 0.0, 0.0],
            "scene_mesh_rotation": [0.0, 0.0, 0.0],
            "scene_mesh_scale": [1.0, 1.0, 1.0],
            "scene_mesh_pose_ok": False,
        }

    def _kick_scene_pose_refresh(self, scene_uid: str) -> None:
        """!Subscribe to scene-update events and refresh the cache off-thread."""
        uid = str(scene_uid or "").strip()
        if not uid:
            return
        self._ensure_scene_update_subscription(uid)
        self._refresh_scene_pose_async(uid)

    def _refresh_scene_pose_async(self, scene_uid: str) -> None:
        """!Fetch the pose from the Scene API off the UI thread and cache/emit it."""
        uid = str(scene_uid or "").strip()
        if not uid:
            return
        with self._scene_pose_lock:
            if uid in self._scene_pose_refreshing:
                return
            self._scene_pose_refreshing.add(uid)

        def _run():
            try:
                cfg = load_scenescape_config() or {}
                pose = self._get_s2_scene_mesh_pose(cfg, uid)
                if not pose.get("scene_mesh_pose_ok"):
                    return
                from handheld.map_manager.scene_pose_cache import store_cached_pose

                t = pose["scene_mesh_translation"]
                r = pose["scene_mesh_rotation"]
                s = pose["scene_mesh_scale"]
                store_cached_pose(uid, t, r, s)
                self.sceneMeshPoseChanged.emit(uid, t, r, s)
            except Exception as exc:
                log.info("scene pose refresh failed for %s: %s", uid, exc)
            finally:
                with self._scene_pose_lock:
                    self._scene_pose_refreshing.discard(uid)

        threading.Thread(target=_run, daemon=True, name="scene-pose-refresh").start()

    def _ensure_scene_update_subscription(self, scene_uid: str) -> None:
        """!Subscribe to linked-scene and global database-change MQTT notifications."""
        uid = str(scene_uid or "").strip()
        if not uid:
            return
        topic = f"scenescape/cmd/scene/update/{uid}"
        if self._scene_update_topic == topic and self._scene_update_mqtt is not None:
            return
        try:
            from handheld.detection.config import resolve_mqtt_options, resolve_mqtt_settings
            from handheld.sensor_agent.mqtt_agent import MqttAgent

            cfg = load_scenescape_config() or {}
            created_agent = False
            if self._scene_update_mqtt is None:
                host, port, ca_cert = resolve_mqtt_settings(cfg)
                if not host:
                    return
                agent = MqttAgent(host, port, ca_cert=ca_cert, **resolve_mqtt_options(cfg))
                agent.connect()
                self._scene_update_mqtt = agent
                created_agent = True
            else:
                agent = self._scene_update_mqtt
                if self._scene_update_topic:
                    try:
                        agent._client.unsubscribe(self._scene_update_topic)
                        agent._client.message_callback_remove(self._scene_update_topic)
                    except Exception:
                        pass

            def _on_database_update(client, userdata, message):
                log.info("Database update notification on %s", message.topic)
                cfg = load_scenescape_config() or {}
                current_uid = str(cfg.get("scene_uid") or "").strip()
                current_name = str(cfg.get("scene_name") or "").strip()
                if current_uid:
                    self._refresh_s2_link_health_async(current_uid, current_name, force=True)

            def _on_scene_update(client, userdata, message):
                log.info("Scene update notification on %s", message.topic)
                self._refresh_scene_pose_async(uid)

            database_topic = "scenescape/cmd/database"
            if self._scene_database_topic != database_topic:
                agent._client.subscribe(database_topic, qos=1)
                agent._client.message_callback_add(database_topic, _on_database_update)
                self._scene_database_topic = database_topic
            agent._client.subscribe(topic, qos=1)
            agent._client.message_callback_add(topic, _on_scene_update)
            self._scene_update_topic = topic
            if created_agent:
                self.setup_mqtt_snapshots(agent)
            log.info("Subscribed to scene-update notifications: %s", topic)
        except Exception as exc:
            log.info("Could not subscribe to scene updates for %s: %s", uid, exc)

    def _clear_scene_update_subscription(self) -> None:
        """!Stop scene-update subscriptions and disconnect helper MQTT client."""
        agent = self._scene_update_mqtt
        topic = self._scene_update_topic
        database_topic = self._scene_database_topic
        self._scene_update_topic = None
        self._scene_database_topic = None
        self._scene_update_mqtt = None
        if agent is None:
            return
        try:
            if topic:
                try:
                    agent._client.unsubscribe(topic)
                    agent._client.message_callback_remove(topic)
                except Exception:
                    pass
            if database_topic:
                try:
                    agent._client.unsubscribe(database_topic)
                    agent._client.message_callback_remove(database_topic)
                except Exception:
                    pass
            agent.disconnect()
            log.debug("Scene-update MQTT helper disconnected")
        except Exception as exc:
            log.debug("Scene-update MQTT helper disconnect skipped: %s", exc)

    def _get_s2_scene_mesh_pose(self, cfg: dict, scene_uid: str) -> dict:
        scene_mesh_translation = [0.0, 0.0, 0.0]
        scene_mesh_rotation = [0.0, 0.0, 0.0]
        scene_mesh_scale = [1.0, 1.0, 1.0]
        scene_mesh_pose_ok = False
        uid = str(scene_uid or "").strip()
        if not uid:
            return {
                "scene_mesh_translation": scene_mesh_translation,
                "scene_mesh_rotation": scene_mesh_rotation,
                "scene_mesh_scale": scene_mesh_scale,
                "scene_mesh_pose_ok": scene_mesh_pose_ok,
            }
        try:
            from handheld.map_manager.scenescape_config import build_scene_client

            client = build_scene_client(cfg)
            if not client:
                log.info("Could not load scene mesh pose for %s: no authenticated SceneClient", uid)
                return {
                    "scene_mesh_translation": scene_mesh_translation,
                    "scene_mesh_rotation": scene_mesh_rotation,
                    "scene_mesh_scale": scene_mesh_scale,
                    "scene_mesh_pose_ok": scene_mesh_pose_ok,
                }
            scene = client.get_scene(uid) or {}
            scene_mesh_pose_ok = True
            mesh_translation = scene.get("mesh_translation")
            if isinstance(mesh_translation, list) and len(mesh_translation) >= 3:
                scene_mesh_translation = [
                    float(mesh_translation[0]),
                    float(mesh_translation[1]),
                    float(mesh_translation[2]),
                ]
            mesh_rotation = scene.get("mesh_rotation")
            if isinstance(mesh_rotation, list) and len(mesh_rotation) >= 3:
                scene_mesh_rotation = [
                    float(mesh_rotation[0]),
                    float(mesh_rotation[1]),
                    float(mesh_rotation[2]),
                ]
            mesh_scale = scene.get("mesh_scale")
            if isinstance(mesh_scale, list) and len(mesh_scale) >= 3:
                scene_mesh_scale = [
                    float(mesh_scale[0]),
                    float(mesh_scale[1]),
                    float(mesh_scale[2]),
                ]
            log.info(
                "Loaded scene mesh pose for %s: trans=%s rot=%s scale=%s",
                uid,
                scene_mesh_translation,
                scene_mesh_rotation,
                scene_mesh_scale,
            )
        except Exception as exc:
            log.info("Could not load scene mesh pose for %s: %s", uid, exc)

        return {
            "scene_mesh_translation": scene_mesh_translation,
            "scene_mesh_rotation": scene_mesh_rotation,
            "scene_mesh_scale": scene_mesh_scale,
            "scene_mesh_pose_ok": scene_mesh_pose_ok,
        }

    @Slot(str, result="QVariantMap")
    def getS2SceneMeshPose(self, scene_uid: str) -> dict:
        """!JS -> Python: return cached mesh pose and kick a background refresh."""
        uid = str(scene_uid or "").strip()
        try:
            pose = self._scene_pose_cached(uid)
            if uid:
                self._kick_scene_pose_refresh(uid)
            return pose
        except Exception:
            return {
                "scene_mesh_translation": [0.0, 0.0, 0.0],
                "scene_mesh_rotation": [0.0, 0.0, 0.0],
                "scene_mesh_scale": [1.0, 1.0, 1.0],
                "scene_mesh_pose_ok": False,
            }

    @Slot(result=bool)
    def getDetectionEnabled(self) -> bool:
        """!JS → Python: return whether object detection is enabled."""
        from handheld.detection.control import get_detection_enabled

        return get_detection_enabled()

    @Slot(bool)
    def setDetectionEnabled(self, enabled: bool):
        """!JS → Python: enable or disable object detection."""
        from handheld.detection.control import set_detection_enabled

        on = set_detection_enabled(enabled)
        self.detectionStateChanged.emit(on)
        log.info("Detection %s", "enabled" if on else "disabled")

    @Slot()
    def toggleFullscreen(self):
        """!JS → Python: toggle app fullscreen/windowed mode."""
        win = self.parent()
        if win and hasattr(win, "toggle_fullscreen_mode"):
            win.toggle_fullscreen_mode()
            self.fullscreenChanged.emit(win.isFullScreen())

    @Slot(bool)
    def setFullscreen(self, enabled: bool):
        """!JS → Python: set app fullscreen/windowed mode explicitly."""
        win = self.parent()
        if win and hasattr(win, "set_fullscreen_mode"):
            win.set_fullscreen_mode(enabled)
            self.fullscreenChanged.emit(win.isFullScreen())

    @Slot(result=bool)
    def isFullscreen(self) -> bool:
        """!JS → Python: current app fullscreen state."""
        win = self.parent()
        return bool(win and win.isFullScreen())

    @Slot()
    def showSettings(self):
        """!JS → Python: open the in-page Device settings form (camera + ROS port)."""
        self.ensureOskVisible()
        self._run_js("window.__openDeviceSettings && window.__openDeviceSettings();")

    @Slot()
    def ensureOskVisible(self):
        """!JS → Python: leave exclusive fullscreen so the system OSK can show."""
        win = self.parent()
        if win and hasattr(win, "ensure_osk_visible"):
            win.ensure_osk_visible()
            if hasattr(win, "isFullScreen"):
                self.fullscreenChanged.emit(win.isFullScreen())

    @Slot()
    def restoreFullscreenAfterOsk(self):
        """!JS → Python: re-enter fullscreen after leaving an edit form."""
        win = self.parent()
        if win and hasattr(win, "restore_fullscreen_after_osk"):
            win.restore_fullscreen_after_osk()
            if hasattr(win, "isFullScreen"):
                self.fullscreenChanged.emit(win.isFullScreen())

    @Slot(result="QVariantMap")
    def getDeviceSettings(self) -> dict:
        """!JS → Python: device-global camera name, ROS bridge port, tag size."""
        from handheld.app_settings import (
            FLOOR_SNAP_MAX_DEG,
            FLOOR_SNAP_MIN_DEG,
            MAX_DEPTH_MAX_M,
            MAX_DEPTH_MIN_M,
            assume_level_floor,
            floor_snap_deg,
            load_app_settings,
            max_depth_m,
            slam_backend,
            tag_size_m,
        )

        cfg = load_app_settings()
        return {
            "camera_id": str(cfg.get("camera_id") or "handheld-01"),
            "rosbridge_port": int(cfg.get("rosbridge_port") or 9090),
            "apriltag_size_m": tag_size_m(cfg),
            "slam_backend": slam_backend(cfg),
            "max_depth_m": max_depth_m(cfg),
            "max_depth_min_m": MAX_DEPTH_MIN_M,
            "max_depth_max_m": MAX_DEPTH_MAX_M,
            "assume_level_floor": assume_level_floor(cfg),
            "floor_snap_deg": floor_snap_deg(cfg),
            "floor_snap_min_deg": FLOOR_SNAP_MIN_DEG,
            "floor_snap_max_deg": FLOOR_SNAP_MAX_DEG,
        }

    @Slot("QVariantMap", result="QVariantMap")
    def saveDeviceSettings(self, fields) -> dict:
        """!JS → Python: persist device-global camera name, ROS port, and tag size."""
        try:
            from handheld.app_settings import (
                FLOOR_SNAP_MAX_DEG,
                FLOOR_SNAP_MIN_DEG,
                MAX_DEPTH_MAX_M,
                MAX_DEPTH_MIN_M,
                SLAM_BACKENDS,
                assume_level_floor,
                floor_snap_deg,
                load_app_settings,
                max_depth_m,
                save_app_settings,
                slam_backend,
                tag_size_m,
            )
            from handheld.map_manager import config as map_config

            payload = dict(fields or {})
            camera = str(payload.get("camera_id") or "").strip()
            if not camera:
                return {"ok": False, "error": "Enter a camera name"}
            try:
                port = int(payload.get("rosbridge_port") or 0)
            except (TypeError, ValueError):
                return {"ok": False, "error": "ROS bridge port must be 1–65535"}
            if port < 1 or port > 65535:
                return {"ok": False, "error": "ROS bridge port must be 1–65535"}
            try:
                tag_size = float(payload.get("apriltag_size_m"))
            except (TypeError, ValueError):
                return {"ok": False, "error": "AprilTag size must be greater than 0"}
            if tag_size <= 0:
                return {"ok": False, "error": "AprilTag size must be greater than 0"}
            backend = str(payload.get("slam_backend") or "rtabmap").strip().lower()
            if backend not in SLAM_BACKENDS:
                return {"ok": False, "error": "Unsupported SLAM backend"}
            depth_err = f"Max depth must be {MAX_DEPTH_MIN_M:g}–{MAX_DEPTH_MAX_M:g} m"
            try:
                max_depth = float(payload.get("max_depth_m"))
            except (TypeError, ValueError):
                return {"ok": False, "error": depth_err}
            if not (MAX_DEPTH_MIN_M <= max_depth <= MAX_DEPTH_MAX_M):
                return {"ok": False, "error": depth_err}
            level = payload.get("assume_level_floor", True)
            if isinstance(level, str):
                level = level.strip().lower() not in ("0", "false", "no", "off")
            level = bool(level)
            snap_err = f"Snap angle must be {FLOOR_SNAP_MIN_DEG:g}–{FLOOR_SNAP_MAX_DEG:g}°"
            try:
                snap = float(payload.get("floor_snap_deg", 2.0))
            except (TypeError, ValueError):
                return {"ok": False, "error": snap_err}
            if not (FLOOR_SNAP_MIN_DEG <= snap <= FLOOR_SNAP_MAX_DEG):
                return {"ok": False, "error": snap_err}
            cfg = load_app_settings()
            cfg["camera_id"] = camera
            cfg["rosbridge_port"] = port
            cfg["apriltag_size_m"] = tag_size
            cfg["slam_backend"] = backend
            cfg["max_depth_m"] = max_depth
            cfg["assume_level_floor"] = level
            cfg["floor_snap_deg"] = snap
            detection = dict(cfg.get("detection") or {})
            detection["camera_id"] = camera
            cfg["detection"] = detection
            save_app_settings(cfg)
            if self._map_manager is not None:
                self._map_manager.apriltag_size_m = tag_size_m(cfg)
            applied = map_config.set_max_depth(max_depth_m(cfg))
            log.info("Max depth set to %.2f m (SLAM picks it up on next start)", applied)
            return {
                "ok": True,
                "camera_id": camera,
                "rosbridge_port": port,
                "apriltag_size_m": tag_size,
                "slam_backend": slam_backend(cfg),
                "max_depth_m": applied,
                "assume_level_floor": assume_level_floor(cfg),
                "floor_snap_deg": floor_snap_deg(cfg),
            }
        except Exception as exc:
            log.exception("saveDeviceSettings failed")
            return {"ok": False, "error": str(exc)}


class _Page(QWebEnginePage):
    """!WebEnginePage subclass that forwards JS console output to Python logging."""

    def __init__(self, parent=None):
        super().__init__(parent)
        # Accept overridable TLS certificate errors (self-signed deployments),
        # including WSS handshakes used by browser MQTT.
        self.certificateError.connect(self._on_certificate_error)

    @Slot(object)
    def _on_certificate_error(self, cert_error):
        try:
            if cert_error.isOverridable():
                log.warning(
                    "Accepting certificate error for %s: %s",
                    cert_error.url().toString(),
                    cert_error.description(),
                )
                cert_error.acceptCertificate()
            else:
                log.error(
                    "Non-overridable certificate error for %s: %s",
                    cert_error.url().toString(),
                    cert_error.description(),
                )
        except Exception as exc:
            log.error("Failed to process certificate error: %s", exc)

    def javaScriptConsoleMessage(self, level, message, line, source):
        try:
            lvl_idx = level.value if hasattr(level, "value") else int(level)
        except Exception:
            lvl_idx = 1
        lvl = (log.debug, log.info, log.warning, log.error)[min(lvl_idx, 3)]
        # console.info arrives as level 0 (debug) and is dropped by the INFO root
        # logger; keep the state-machine traces since they are how we debug walks.
        if lvl is log.debug and message.startswith(("[loc]", "[floor]")):
            lvl = log.info
        lvl("[js] %s:%d %s", source.split("/")[-1], line, message)
        # Signal the renderer watchdog that the page is alive.
        win = self.parent()
        if win is not None and hasattr(win, "_ws_ever_connected") and "rosbridge" in message:
            win._ws_ever_connected = True


class HandheldWindow(QMainWindow):
    """!Full-screen Qt window hosting the WebEngine viewer."""

    def __init__(
        self,
        camera_proc,
        slam_proc,
        map_manager,
        restart_wvs,
        url: str,
        cancel_wvs=None,
        request_shutdown=None,
        parent=None,
        bridge=None,
    ):
        if QWebEngineView is None:
            raise RuntimeError(
                "Qt WebEngine is required to create the handheld window"
            ) from _QWEBENGINE_IMPORT_ERROR
        super().__init__(parent)
        self.setWindowTitle("Scenescape Handheld")
        apply_app_icon(self)
        # Keep the app chrome dark and consistent with the web UI.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)

        self._camera_proc = camera_proc
        self._slam_proc = slam_proc
        self._request_shutdown = request_shutdown
        self._close_allowed = request_shutdown is None

        page = _Page(self)

        # QWebEngineView paints via a native child surface that always stays on
        # top of ordinary QWidget children, so the watermark must be a sibling
        # inside a container widget (not a child of the view) and raised above it.
        container = QWidget(self)
        self.setCentralWidget(container)
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)

        self._view = QWebEngineView(container)
        self._view.setPage(page)
        # Keep IME / OSK attached to the web view while typing in HTML forms.
        self._view.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self._view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        container_layout.addWidget(self._view)

        self._watermark_container = container
        self._watermark = build_watermark(container)
        self._position_watermark()

        self._channel = QWebChannel(self)
        if bridge is None:
            bridge = JsBridge(
                slam_proc,
                map_manager,
                restart_wvs,
                cancel_wvs=cancel_wvs,
                parent=self,
                request_shutdown=self._request_shutdown,
            )
        else:
            bridge.setParent(self)
        self._bridge = bridge
        self._channel.registerObject("backend", self._bridge)
        page.setWebChannel(self._channel)
        self._inject_qwebchannel(page)

        self._view.load(QUrl(url))

        # White-screen watchdog: Qt WebEngine's renderer (a separate process) can
        # crash or stall on Wayland/Intel Arc, leaving the window blank.  Poll the
        # renderer every 15 s; if the page reports an empty title AND the rosbridge
        # websocket was previously connected (so we know the page loaded once), force
        # a reload to recover without requiring a full app restart.
        self._ws_ever_connected = False
        self._renderer_watchdog = QTimer(self)
        self._renderer_watchdog.setInterval(15_000)
        self._renderer_watchdog.timeout.connect(self._check_renderer)
        self._renderer_watchdog.start()

    def allow_close(self):
        self._close_allowed = True

    def closeEvent(self, event):
        if self._close_allowed:
            super().closeEvent(event)
            return
        event.ignore()
        self._request_shutdown()

    def _position_watermark(self):
        if not hasattr(self, "_watermark"):
            return
        position_watermark(self._watermark, self._watermark_container, corner="lower-right")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_watermark()

    def _show_app_settings(self):
        """!Open the in-page Device settings form (no Qt dialog)."""
        if hasattr(self, "_bridge") and self._bridge is not None:
            self._bridge.showSettings()

    def show_main_fullscreen(self):
        """!Exclusive fullscreen for gallery + mapping (splash already used this).

        Edit / Device forms temporarily leave fullscreen via ``ensure_osk_visible``
        so the Wayland OSK is not hidden behind this window.
        """
        self._osk_was_fullscreen = False
        self.set_fullscreen_mode(True)
        log.info("Showing main viewer in exclusive fullscreen")

    def show_kiosk(self):
        """!Deprecated alias — prefer ``show_main_fullscreen`` + form OSK suspend."""
        self.show_main_fullscreen()

    def ensure_osk_visible(self):
        """!Drop exclusive fullscreen so the system OSK can paint above us."""
        if self.isFullScreen():
            self._osk_was_fullscreen = True
            log.info("Leaving exclusive fullscreen so the OSK can appear")
            self.set_fullscreen_mode(False)
            if hasattr(self, "_bridge") and self._bridge is not None:
                try:
                    self._bridge.fullscreenChanged.emit(False)
                except Exception:
                    pass

    def restore_fullscreen_after_osk(self):
        """!Re-enter fullscreen if we left it only for an edit form / OSK."""
        if not getattr(self, "_osk_was_fullscreen", False):
            return
        self._osk_was_fullscreen = False
        if not self.isFullScreen():
            log.info("Restoring exclusive fullscreen after edit form")
            self.set_fullscreen_mode(True)
            if hasattr(self, "_bridge") and self._bridge is not None:
                try:
                    self._bridge.fullscreenChanged.emit(True)
                except Exception:
                    pass

    def _show_windowed_fullsize(self):
        """!Return to full-size windowed mode (never tiny normal window)."""
        screen = self.screen() or QApplication.primaryScreen()
        if screen:
            self.setGeometry(screen.availableGeometry())
        self.showNormal()
        self.showMaximized()

    def set_fullscreen_mode(self, enabled: bool):
        if enabled:
            if not self.isFullScreen():
                log.info("Entering exclusive fullscreen (OSK may be hidden behind the window)")
                self.showFullScreen()
        else:
            if self.isFullScreen():
                log.info("Exiting exclusive fullscreen")
            self._show_windowed_fullsize()

    def toggle_fullscreen_mode(self):
        self.set_fullscreen_mode(not self.isFullScreen())

    def _toggle_fullscreen(self):
        """!Toggle between fullscreen and maximized window mode."""
        self.toggle_fullscreen_mode()

    def _check_renderer(self):
        """!Watchdog: reload the web view if the renderer has gone blank."""
        title = self._view.title() if self._view else ""
        # The page sets its title once JS runs; an empty title after first connection
        # means the renderer crashed/stalled → reload to recover.
        if self._ws_ever_connected and not title:
            log.warning("WebEngine renderer appears blank (title='') — reloading page")
            self._view.reload()
        # Track whether rosbridge ever connected (set via JS log forwarding).
        # We use the page title as a proxy: JS sets it implicitly when running.

    def _inject_qwebchannel(self, page):
        """!Inject qwebchannel.js from Qt's built-in QRC before any page script runs."""
        f = QFile(":/qtwebchannel/qwebchannel.js")
        if not f.open(QFile.OpenModeFlag.ReadOnly):
            log.error("Could not open :/qtwebchannel/qwebchannel.js from QRC")
            return
        js = bytes(f.readAll()).decode()
        f.close()
        log.info("Injecting qwebchannel.js (%d bytes)", len(js))
        script = QWebEngineScript()
        script.setName("qwebchannel")
        script.setSourceCode(js)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        page.scripts().insert(script)
