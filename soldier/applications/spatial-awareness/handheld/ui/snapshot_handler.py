# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Handle MQTT snapshot requests (getimage / getcalibrationimage) for handheld camera."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable

log = logging.getLogger(__name__)

# Command strings
CMD_GET_IMAGE = "getimage"
CMD_GET_CALIBRATION_IMAGE = "getcalibrationimage"

# MQTT topics
TOPIC_CMD_CAMERA = "scenescape/cmd/camera/{camera_id}"
TOPIC_IMAGE_CAMERA = "scenescape/image/camera/{camera_id}"
TOPIC_IMAGE_CALIBRATION = "scenescape/image/calibration/camera/{camera_id}"


def parse_snapshot_command(payload: str) -> str | None:
    """!Return getimage / getcalibrationimage, or None for other camera commands.

    The scene UI publishes the bare word ``getimage``. The frame REST API
    publishes ``getimage: {json}``. Both should return a JPEG.
    """
    text = str(payload or "").strip()
    if text in (CMD_GET_IMAGE, CMD_GET_CALIBRATION_IMAGE):
        return text
    if text.startswith("getimage"):
        return CMD_GET_IMAGE
    if text.startswith("getcalibrationimage"):
        return CMD_GET_CALIBRATION_IMAGE
    try:
        msg = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(msg, dict):
        return None
    command = str(msg.get("command") or msg.get("action") or "").strip()
    if command in (CMD_GET_IMAGE, CMD_GET_CALIBRATION_IMAGE):
        return command
    return None


class SnapshotHandler:
    """!Handle snapshot requests and render canvas to JPEG responses."""

    def __init__(
        self,
        camera_id: str = "handheld-01",
        on_canvas_snapshot: Callable[[bool], bytes | None] | None = None,
        on_publish: Callable[[str, str], None] | None = None,
    ):
        """!Initialize snapshot handler.

        @param camera_id            Camera identifier (e.g. "handheld-01").
        @param on_canvas_snapshot   Callback(decorated: bool) → JPEG bytes or None.
                                    Called to capture canvas to JPEG.
                                    If decorated=True, include detection overlays.
        @param on_publish           Callback(topic, message) to publish MQTT messages.
        """
        self._camera_id = camera_id
        self._on_canvas_snapshot = on_canvas_snapshot
        self._on_publish = on_publish

    def set_camera_id(self, camera_id: str) -> None:
        """!Use the device camera id the manager scene card is listening for."""
        cleaned = str(camera_id or "").strip()
        if cleaned:
            self._camera_id = cleaned

    def set_callbacks(
        self,
        on_canvas_snapshot: Callable[[bool], bytes | None] | None = None,
        on_publish: Callable[[str, str], None] | None = None,
    ) -> None:
        """!Update callbacks."""
        if on_canvas_snapshot is not None:
            self._on_canvas_snapshot = on_canvas_snapshot
        if on_publish is not None:
            self._on_publish = on_publish

    def handle_command(self, command: str) -> None:
        """!Process a snapshot command (getimage or getcalibrationimage).

        @param command  Command string: "getimage" or "getcalibrationimage".
        """
        kind = parse_snapshot_command(command)
        if kind == CMD_GET_IMAGE:
            self._handle_get_image(decorated=True)
        elif kind == CMD_GET_CALIBRATION_IMAGE:
            self._handle_get_image(decorated=False)
        elif command:
            log.debug("Ignored camera command: %s", command)

    def _handle_get_image(self, decorated: bool) -> None:
        """!Capture canvas and publish snapshot."""
        if not self._on_canvas_snapshot:
            log.warning("on_canvas_snapshot callback not set")
            return

        try:
            jpeg_bytes = self._on_canvas_snapshot(decorated)
            if jpeg_bytes is None:
                log.warning("Canvas snapshot returned None")
                return

            b64_image = base64.b64encode(jpeg_bytes).decode("utf-8")
            response = {
                "id": self._camera_id,
                "image": b64_image,
            }

            # Publish to appropriate topic based on decoration mode
            if decorated:
                topic = TOPIC_IMAGE_CAMERA.format(camera_id=self._camera_id)
            else:
                topic = TOPIC_IMAGE_CALIBRATION.format(camera_id=self._camera_id)

            if self._on_publish:
                self._on_publish(topic, json.dumps(response))
                log.debug("Published snapshot to %s (decorated=%s)", topic, decorated)
            else:
                log.warning("on_publish callback not set")

        except Exception as exc:
            log.exception("Failed to handle snapshot command: %s", exc)
