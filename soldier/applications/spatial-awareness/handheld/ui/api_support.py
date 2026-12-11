# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""ROS-free bridge and camera input for the headless API server."""

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QApplication

from handheld.ui.window import JsBridge


class HeadlessBridge(JsBridge):
    """Use persistent scene and SceneScape APIs without starting ROS services."""

    def __init__(self, map_manager=None):
        from types import SimpleNamespace

        super().__init__(
            SimpleNamespace(running=False),
            map_manager,
            lambda: None,
            request_shutdown=lambda: QApplication.instance().quit(),
        )

    def _unavailable(self, action):
        message = f"{action} requires the full ROS/camera application."
        self.logMessage.emit("WARNING", message)
        self.exportDone.emit(False, message)

    @Slot(bool)
    def startSlam(self, _enable_mapping=False):
        self._unavailable("SLAM")

    @Slot()
    def stopSlam(self):
        self.slamStateChanged.emit("idle")

    @Slot()
    def stopMapping(self):
        self._unavailable("Mapping")

    @Slot()
    def restartSlam(self):
        self._unavailable("SLAM")

    @Slot(result=bool)
    def getDetectionEnabled(self):
        return False

    @Slot(bool)
    def setDetectionEnabled(self, _enabled):
        self._unavailable("Object detection")
        self.detectionStateChanged.emit(False)

    @Slot(bool)
    def setVoiceEnabled(self, _enabled):
        self._unavailable("Voice control")
        self.voiceStateChanged.emit("idle")
