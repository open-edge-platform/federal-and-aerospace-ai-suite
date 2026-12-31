# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Inference devices of the host under test, and a cameras file lowered to them.

A device is *present* when the host has its node (/dev/dri/renderD*, /dev/accel/accel*) and UAV_TEST_DEVICES does not
exclude it. A present device is expected to work: tests of it run and fail when it does not (a new pipeline-server image
that breaks GPU or NPU inference must fail the run, not skip it). To leave out a device on purpose, list the others in
UAV_TEST_DEVICES (for example UAV_TEST_DEVICES=cpu,gpu on a host whose NPU is out of order).

Only a host that lacks a device (a CPU-only CI runner) gets its cameras moved to the CPU by ``lowered()``.
"""

import copy
import glob
import os
from functools import lru_cache

from . import repo, stack, va

NODES = {"gpu": "/dev/dri/renderD*", "npu": "/dev/accel/accel*"}
MODEL = "/home/pipeline-server/resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml"
GST_LAUNCH = "/opt/intel/dlstreamer/gstreamer/bin/gst-launch-1.0"


def allowed(device: str) -> bool:
    """False when UAV_TEST_DEVICES is set and does not name the device."""
    chosen = os.environ.get("UAV_TEST_DEVICES", "").strip().lower()
    return not chosen or device in {d.strip() for d in chosen.split(",")}


def usable(device: str) -> bool:
    """True for the CPU, and for a GPU or NPU whose node the host has and UAV_TEST_DEVICES allows."""
    return _usable(device.strip().lower())


@lru_cache(maxsize=None)
def _usable(device: str) -> bool:
    if device == "cpu":
        return True
    return device in NODES and allowed(device) and bool(glob.glob(NODES[device]))


def probe(device: str):
    """(ok, output) of a three-frame detection on the device inside the running pipeline-server container.

    None when there is nothing to probe with (container not running, or the detection model not built).
    """
    running, _ = stack.container_state(stack.DLSPS_CONTAINER)
    if not running or stack.docker_exec(stack.DLSPS_CONTAINER, "test", "-f", MODEL).returncode != 0:
        return None
    caps = "video/x-raw,width=640,height=640,format=NV12"
    pipeline = ["videotestsrc", "num-buffers=3", "!", caps, "!", "gvadetect", f"device={device.upper()}", f"model={MODEL}", "!", "fakesink"]
    result = stack.docker_exec(stack.DLSPS_CONTAINER, "timeout", "60", GST_LAUNCH, "-q", *pipeline, timeout=90)
    return result.returncode == 0, (result.stdout + result.stderr)[-2000:]


def vlm_model_present(device: str, model: str) -> bool:
    return (repo.VA / "resources/ov_models" / device / model / "openvino_language_model.xml").is_file()


def vlm_exported(model: str = "InternVL2-1B") -> bool:
    return any(vlm_model_present(device, model) for device in ("cpu", "gpu"))


def _default(section: str, field: str) -> str:
    """The value camera_config.py uses when a cameras file leaves the field out."""
    model = {"detection": va.camera_config().Detection, "captioning": va.camera_config().Captioning}[section]
    return model.model_fields[field].default


def lowered(raw: dict) -> tuple[dict, list[str]]:
    """The cameras of a cameras file with every device the host lacks replaced by the CPU.

    Captions are switched off for a camera whose VLM is not exported for the device it would use. Returns the file and
    what was changed, so a test can say what it ran. On a host with every device the cameras are returned unchanged.
    """
    raw = copy.deepcopy(raw)
    notes = []
    for camera in raw.get("cameras", []):
        detection = camera.setdefault("detection", {})
        device = detection.get("device", _default("detection", "device"))
        if not usable(device):
            notes.append(f"{camera['id']}: detection {device} -> cpu")
            detection["device"] = "cpu"
        captioning = camera.get("captioning")
        if captioning and captioning.get("enabled"):
            device = captioning.get("device", _default("captioning", "device"))
            model = captioning.get("model", _default("captioning", "model"))
            if not usable(device):
                notes.append(f"{camera['id']}: captioning {device} -> cpu")
                device = captioning["device"] = "cpu"
            if not vlm_model_present(device, model):
                notes.append(f"{camera['id']}: captioning off (no {model} for {device})")
                captioning["enabled"] = False
    return raw, notes
