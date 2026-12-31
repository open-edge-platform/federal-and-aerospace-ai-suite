# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Fixtures of every UAV Vision Analytics unit test."""

import pytest

from lib import va

cc = va.camera_config()
BUILD_PLAN = cc.build_plan
RESOURCE_FILES = (
    "videos/uav_sample_front.avi",
    "videos/uav_sample_bottom.avi",
    "videos/uav_sample_back.avi",
    "models/yolo11s/yolo11s_openvino_model/yolo11s.xml",
    "models/other/o.xml",
    "ov_models/gpu/InternVL2-1B/openvino_language_model.xml",
    "ov_models/cpu/InternVL2-1B/openvino_language_model.xml",
)


@pytest.fixture(autouse=True)
def _pin_uav_id(monkeypatch):
    """RTSP camera sources and the SDK overlay read UAV_ID; pin it so the host environment does not leak in."""
    monkeypatch.setenv("UAV_ID", "uav-1")


@pytest.fixture
def resources(tmp_path):
    """A resources folder with the sample videos, the default detection model, another model and the default VLM for both devices."""
    folder = tmp_path / "resources"
    for rel in RESOURCE_FILES:
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text("x")
    return folder


@pytest.fixture
def build_plan_overrides(monkeypatch):
    """Calling it with keyword arguments makes every camera_config.build_plan() call use them, whatever the caller passes."""

    def override(**forced):
        monkeypatch.setattr(cc, "build_plan", lambda config, **kw: BUILD_PLAN(config, **{**kw, **forced}))

    return override


@pytest.fixture
def standalone_pipelines(monkeypatch):
    """camera_config sees the pipelines of the standalone configs/config-pymavlink.json, as in the container."""
    monkeypatch.setattr(cc, "load_pipeline_names", lambda: va.pipeline_names("config-pymavlink"))
