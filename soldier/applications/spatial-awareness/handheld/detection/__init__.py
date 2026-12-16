# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Open-vocabulary object detection for Scenescape handheld ingest.

DetectionWorker is imported lazily so ``handheld.detection.config`` can be
used (and tested) without pulling in ROS (``rclpy``) and the model stack.
"""

from __future__ import annotations

from handheld.detection.config import load_detection_config

__all__ = ["DetectionWorker", "load_detection_config"]


def __getattr__(name: str):
    if name == "DetectionWorker":
        from handheld.detection.worker import DetectionWorker

        return DetectionWorker
    raise AttributeError(name)
