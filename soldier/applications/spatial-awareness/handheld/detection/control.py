# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Runtime enable/disable for the detection worker."""

from handheld.detection import overlay
from handheld.detection.config import load_detection_config, save_detection_config


def get_detection_enabled() -> bool:
    return bool(load_detection_config().get("enabled"))


def set_detection_enabled(enabled: bool) -> bool:
    cfg = load_detection_config()
    was = bool(cfg.get("enabled"))
    cfg["enabled"] = bool(enabled)
    if was and not enabled:
        from handheld.detection.worker import notify_objects_cleared

        notify_objects_cleared("detections disabled")
    save_detection_config(cfg)
    overlay.set_enabled_flag(bool(enabled))
    from handheld.detection.worker import notify_config_changed

    notify_config_changed()
    return bool(enabled)
