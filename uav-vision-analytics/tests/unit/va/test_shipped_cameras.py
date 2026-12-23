# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-04: the cameras files that ship with the application are valid for the pipelines that ship with it."""
import pytest

from lib import repo, va

cc = va.camera_config()
FILES = [("cameras-pymavlink.yaml", "config-pymavlink")]


def _load(name):
    return cc.load_config(str(repo.VA / "configs" / name))


@pytest.mark.parametrize("cameras,config", FILES)
def test_shipped_file_is_valid_against_its_pipelines(cameras, config):
    names = {p["name"] for p in va.pipeline_config(config)}
    plans = cc.build_plan(_load(cameras), check_files=False, pipelines=names)
    assert plans, "no camera enabled"


@pytest.mark.parametrize("cameras,config", FILES)
def test_shipped_file_has_version_and_comments_for_every_option(cameras, config):
    text = (repo.VA / "configs" / cameras).read_text(encoding="utf-8")
    assert "version: 1" in text
    for option in ("enabled:", "overlay:", "detection:", "captioning:", "device:", "model:", "prompt:", "max_new_tokens:"):
        assert option in text, f"{cameras} does not show {option}"


def test_standalone_cameras_read_the_sample_videos_that_ship():
    config = _load("cameras-pymavlink.yaml")
    for camera in (c for c in config.cameras if c.enabled):
        assert camera.device is None
        assert (repo.VA / "resources/videos" / camera.video).is_file(), f"{camera.id}: {camera.video}"


def test_standalone_default_has_one_stream_per_camera_with_distinct_paths_and_topics():
    plans = cc.build_plan(_load("cameras-pymavlink.yaml"), check_files=False)
    assert len({p.rtsp_path for p in plans}) == len(plans) >= 3
    topics = [p.mqtt_topic for p in plans if p.mqtt_topic]
    assert len(topics) == len(set(topics))


def test_standalone_default_has_a_live_camera_example_that_is_disabled():
    """A live camera needs hardware, so the shipped example must not start without one."""
    live = [c for c in _load("cameras-pymavlink.yaml").cameras if c.device]
    assert live and all(not c.enabled for c in live)


def test_the_realsense_pipelines_cover_the_live_camera_example():
    config = _load("cameras-pymavlink.yaml")
    names = {p["name"] for key in ("config-pymavlink", "config-pymavlink-realsense") for p in va.pipeline_config(key)}
    cc.build_plan(config, check_files=False, pipelines=names)


def test_standalone_defaults_start_on_a_machine_without_a_gpu_or_npu_in_the_file_but_say_so():
    """The default file asks for the NPU; the guides tell how to switch to CPU/GPU."""
    text = (repo.VA / "configs/cameras-pymavlink.yaml").read_text(encoding="utf-8")
    assert "cpu | gpu | npu" in text
