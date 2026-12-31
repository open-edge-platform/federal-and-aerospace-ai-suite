# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Every setting of every camera in the shipped cameras files, changed one at a time.

A change to one camera must show up in that camera's start request and in no other camera's.
"""

import copy
from functools import lru_cache

import pytest
import yaml

from lib import repo, va

cc = va.camera_config()


@lru_cache(maxsize=None)
def _shipped(name: str) -> dict:
    return yaml.safe_load((repo.VA / "configs" / name).read_text(encoding="utf-8"))


def _cameras(enabled: bool, files=tuple(va.SHIPPED_CAMERAS)):
    """pytest parameters (cameras file, camera id) of the shipped cameras that are enabled or disabled."""
    return pytest.mark.parametrize(
        "name,cam",
        [
            pytest.param(f, c["id"], id=f"{f.removesuffix('.yaml').removeprefix('cameras-')}-{c['id']}")
            for f in files
            for c in _shipped(f)["cameras"]
            if c.get("enabled", True) is enabled
        ],
    )


ENABLED = _cameras(True)
DISABLED = _cameras(False)
ENABLED_PYMAVLINK = _cameras(True, files=("cameras-pymavlink.yaml",))


def _plans(raw: dict, name: str) -> dict:
    return {p.camera_id: p for p in cc.build_plan(cc.parse_config(raw), check_files=False, pipelines=va.pipeline_names(va.SHIPPED_CAMERAS[name]))}


@lru_cache(maxsize=None)
def _before(name: str) -> dict:
    return _plans(_shipped(name), name)


def _camera(raw, cam):
    return next(c for c in raw["cameras"] if c["id"] == cam)


def edit_one(name, cam, edit):
    """The plans of the shipped file and of a copy with `edit` applied to camera `cam`; asserts no other camera's request changed."""
    raw = copy.deepcopy(_shipped(name))
    edit(_camera(raw, cam))
    before, after = _before(name), _plans(raw, name)
    for other in before.keys() - {cam}:
        assert after[other].request == before[other].request, f"{other} changed when only {cam} was edited"
    return before, after


@ENABLED
def test_disabling_a_camera_removes_only_that_camera(name, cam):
    before, after = edit_one(name, cam, lambda c: c.update(enabled=False))
    assert set(after) == set(before) - {cam}


@DISABLED
def test_enabling_a_disabled_camera_adds_only_that_camera(name, cam):
    before, after = edit_one(name, cam, lambda c: c.update(enabled=True))
    assert set(after) == set(before) | {cam}
    assert after[cam].rtsp_path == f"uav-{cam.replace('_', '-')}"


@pytest.mark.parametrize("value", [True, False])
@ENABLED
def test_overlay_switches_only_the_overlay_of_that_camera(name, cam, value):
    before, after = edit_one(name, cam, lambda c: c.update(overlay=value))
    assert (after[cam].request["destination"]["frame"].get("overlay", True) is not False) is value
    assert after[cam].pipeline == before[cam].pipeline
    assert after[cam].request["parameters"] == before[cam].request["parameters"]


@ENABLED
@pytest.mark.parametrize("device", ["cpu", "gpu", "npu"])
def test_detection_device_selects_the_pipeline_and_keeps_the_captioning_device(name, cam, device):
    _, after = edit_one(name, cam, lambda c: c["detection"].update(device=device))
    cap = _camera(_shipped(name), cam).get("captioning") or {}
    suffix = f"_{cap['device']}" if cap.get("enabled") else ""
    assert after[cam].pipeline == f"uav_object_detection_{device}{suffix}"


@ENABLED
@pytest.mark.parametrize("enabled", [True, False])
def test_captioning_enabled_adds_or_removes_the_caption_topic(name, cam, enabled):
    _, after = edit_one(name, cam, lambda c: c.setdefault("captioning", {}).update(enabled=enabled))
    assert after[cam].mqtt_topic == (f"uav/caption/{cam}" if enabled else None)
    assert ("captioner_prompt" in after[cam].request["parameters"]) is enabled


@ENABLED
@pytest.mark.parametrize("device", ["cpu", "gpu"])
def test_captioning_device_selects_the_vlm_suffix_and_model_folder(name, cam, device):
    _, after = edit_one(name, cam, lambda c: c.update(captioning={**c.get("captioning", {}), "enabled": True, "device": device}))
    assert after[cam].pipeline.endswith(f"_{device}")
    assert f"/ov_models/{device}/" in after[cam].request["parameters"]["captioner_model_path"]


@ENABLED
def test_max_new_tokens_and_prompt_reach_the_request(name, cam):
    def edit(camera):
        camera["captioning"] = {**camera.get("captioning", {}), "enabled": True, "device": "gpu", "max_new_tokens": 33, "prompt": "Count the cars, please."}

    _, after = edit_one(name, cam, edit)
    params = after[cam].request["parameters"]
    assert params["captioner_max_new_tokens"] == 33 and params["captioner_prompt"] == "Count the cars, please."


@ENABLED_PYMAVLINK
def test_changing_the_video_changes_only_that_cameras_source(name, cam):
    _, after = edit_one(name, cam, lambda c: c.update(video="my_clip.mp4"))
    assert after[cam].request["parameters"]["video"] == "my_clip.mp4"


def test_the_sdk_cameras_each_read_their_own_rtsp_stream_of_this_uav():
    plans = _before("cameras-uavsdk.yaml")
    sources = [p.source_url for p in plans.values()]
    assert all(s and s.startswith("rtsp://") and "/uav-1/" in s and "{" not in s for s in sources), sources
    assert [p.request["parameters"]["rtsp_url"] for p in plans.values()] == sources
    assert len(set(sources)) == len(sources), "two SDK cameras read the same stream"
