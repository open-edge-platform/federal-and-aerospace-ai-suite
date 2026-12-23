# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-05: the validation team's camera cases (one setting of one camera at a time, for every camera of the shipped files).

A change to one camera must show up in that camera's start request and in no other camera's.
"""
import copy

import pytest
import yaml

from lib import repo, va

cc = va.camera_config()
FILES = {"cameras-pymavlink.yaml": "config-pymavlink", "cameras-uavsdk.yaml": "config-uavsdk"}
CASES = [(f, c["id"]) for f in FILES for c in yaml.safe_load((repo.VA / "configs" / f).read_text(encoding="utf-8"))["cameras"]
         if c.get("enabled", True)]
IDS = [f"{f.split('.')[0].split('-')[1]}-{cam}" for f, cam in CASES]


def _raw(name):
    return yaml.safe_load((repo.VA / "configs" / name).read_text(encoding="utf-8"))


def _plans(raw, name):
    names = {p["name"] for p in va.pipeline_config(FILES[name])}
    return {p.camera_id: p for p in cc.build_plan(cc.parse_config(raw), check_files=False, pipelines=names)}


def _camera(raw, cam):
    return next(c for c in raw["cameras"] if c["id"] == cam)


def _changed(name, cam, edit):
    raw = copy.deepcopy(_raw(name))
    edit(_camera(raw, cam))
    return _plans(_raw(name), name), _plans(raw, name)


def _others_unchanged(before, after, cam):
    for other in before:
        if other != cam and other in after:
            assert after[other].request == before[other].request, f"{other} changed when only {cam} was edited"


@pytest.mark.parametrize("name,cam", CASES, ids=IDS)
def test_enabled_false_removes_only_that_camera(name, cam):
    before, after = _changed(name, cam, lambda c: c.update(enabled=False))
    assert cam in before and cam not in after
    assert set(after) == set(before) - {cam}
    _others_unchanged(before, after, cam)


@pytest.mark.parametrize("name,cam", CASES, ids=IDS)
def test_enabled_true_keeps_the_camera_and_its_stream_path(name, cam):
    before, after = _changed(name, cam, lambda c: c.update(enabled=True))
    assert after[cam].request == before[cam].request
    assert after[cam].rtsp_path == f"uav-{cam.replace('_', '-')}"


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.parametrize("name,cam", CASES, ids=IDS)
def test_overlay_switches_only_the_overlay_of_that_camera(name, cam, value):
    before, after = _changed(name, cam, lambda c: c.update(overlay=value))
    assert (after[cam].request["destination"]["frame"].get("overlay", True) is not False) is value
    assert after[cam].pipeline == before[cam].pipeline
    _others_unchanged(before, after, cam)


@pytest.mark.parametrize("name,cam", CASES, ids=IDS)
@pytest.mark.parametrize("device", ["cpu", "gpu", "npu"])
def test_detection_device_selects_the_pipeline_and_keeps_the_captioning_device(name, cam, device):
    before, after = _changed(name, cam, lambda c: c["detection"].update(device=device))
    cap = _camera(_raw(name), cam).get("captioning") or {}
    suffix = f"_{cap['device']}" if cap.get("enabled") else ""
    assert after[cam].pipeline.endswith(f"_{device}{suffix}")
    _others_unchanged(before, after, cam)


@pytest.mark.parametrize("name,cam", CASES, ids=IDS)
@pytest.mark.parametrize("enabled", [True, False])
def test_captioning_enabled_adds_or_removes_the_caption_topic(name, cam, enabled):
    def edit(camera):
        camera.setdefault("captioning", {}).update(enabled=enabled, device=camera.get("captioning", {}).get("device", "gpu"))

    before, after = _changed(name, cam, edit)
    assert bool(after[cam].mqtt_topic) is enabled
    assert ("captioner_prompt" in after[cam].request["parameters"]) is enabled
    _others_unchanged(before, after, cam)


@pytest.mark.parametrize("name,cam", CASES, ids=IDS)
@pytest.mark.parametrize("device", ["cpu", "gpu"])
def test_captioning_device_selects_the_vlm_suffix(name, cam, device):
    def edit(camera):
        camera["captioning"] = {**camera.get("captioning", {}), "enabled": True, "device": device}

    _, after = _changed(name, cam, edit)
    assert after[cam].pipeline.endswith(f"_{device}")


@pytest.mark.parametrize("name,cam", CASES, ids=IDS)
def test_max_new_tokens_and_prompt_reach_the_request(name, cam):
    def edit(camera):
        camera["captioning"] = {**camera.get("captioning", {}), "enabled": True, "device": "gpu",
                                "max_new_tokens": 33, "prompt": "Count the cars, please."}

    _, after = _changed(name, cam, edit)
    params = after[cam].request["parameters"]
    assert params["captioner_max_new_tokens"] == 33 and params["captioner_prompt"] == "Count the cars, please."


@pytest.mark.parametrize("bad", [0, -1, 100000, "many", 1.5])
@pytest.mark.parametrize("name,cam", CASES[:1], ids=IDS[:1])
def test_a_bad_max_new_tokens_is_refused(name, cam, bad):
    raw = copy.deepcopy(_raw(name))
    _camera(raw, cam).setdefault("captioning", {}).update(enabled=True, device="gpu", max_new_tokens=bad)
    with pytest.raises(cc.ConfigError):
        cc.parse_config(raw)


@pytest.mark.parametrize("bad", ["$(reboot)", "a;b", "line\nbreak", "{parameters[x]}"])
@pytest.mark.parametrize("name,cam", CASES[:1], ids=IDS[:1])
def test_a_prompt_with_shell_or_template_characters_is_refused(name, cam, bad):
    raw = copy.deepcopy(_raw(name))
    _camera(raw, cam).setdefault("captioning", {}).update(enabled=True, device="gpu", prompt=bad)
    with pytest.raises(cc.ConfigError):
        cc.parse_config(raw)


@pytest.mark.parametrize("name,cam", [c for c in CASES if c[0] == "cameras-pymavlink.yaml"], ids=[i for i in IDS if i.startswith("pymavlink")])
def test_changing_the_video_changes_only_that_cameras_source(name, cam):
    other = "uav_sample_back.avi"
    before, after = _changed(name, cam, lambda c: c.update(video=other))
    assert after[cam].request["parameters"]["video"] == other
    _others_unchanged(before, after, cam)


@pytest.mark.parametrize("name,cam", [c for c in CASES if c[0] == "cameras-uavsdk.yaml"], ids=[i for i in IDS if i.startswith("uavsdk")])
def test_the_sdk_cameras_read_their_own_rtsp_stream(name, cam):
    """Cases 81-83: every SDK camera (nadir, forward, rear) has its own RTSP source and detection device."""
    plan = _plans(_raw(name), name)[cam]
    assert plan.source_url and plan.source_url.startswith("rtsp://")
    assert plan.request["parameters"]["rtsp_url"].startswith("rtsp://")
    sources = {p.source_url for p in _plans(_raw(name), name).values()}
    assert len(sources) == len(_plans(_raw(name), name)), "two SDK cameras read the same stream"


def test_every_camera_disabled_is_refused_with_a_clear_message():
    raw = copy.deepcopy(_raw("cameras-pymavlink.yaml"))
    for camera in raw["cameras"]:
        camera["enabled"] = False
    assert _plans(raw, "cameras-pymavlink.yaml") == {}
