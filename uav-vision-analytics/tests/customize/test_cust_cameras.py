# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""CU-01..: customization of cameras (configure-cameras guide): every choice a user can make in cameras-pymavlink.yaml
produces a start request that the registered pipeline accepts. Needs no stack and no hardware.

Customization tests run with `make test-live`, against the running stack.
"""
import itertools
import json
import re

import pytest

from lib import repo, va

cc = va.camera_config()
RES = "/home/pipeline-server/resources"
VIDEO_PIPELINES = {p["name"]: p["parameters"]["properties"] for p in va.pipeline_config("config-pymavlink")}
LIVE_PIPELINES = {p["name"]: p["parameters"]["properties"] for p in va.pipeline_config("config-pymavlink-realsense")}
DEVICES = ("cpu", "gpu", "npu")
VLMS = (None, "cpu", "gpu")


def plan_of(camera, **kw):
    return cc.build_plan(cc.parse_config({"cameras": [camera]}), check_files=False, **kw)[0]


def schema_errors(parameters, schema):
    """What the pipeline server checks for a request: unknown properties are ignored, the others must match."""
    problems = []
    for key, value in parameters.items():
        spec = schema.get(key)
        if spec is None:
            continue
        kind = spec.get("type")
        if kind == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
            problems.append(f"{key}: {value!r} is not an integer")
        elif kind == "string" and not isinstance(value, str):
            problems.append(f"{key}: {value!r} is not a string")
        if "pattern" in spec and isinstance(value, str) and not re.search(spec["pattern"], value):
            problems.append(f"{key}: {value!r} does not match {spec['pattern']}")
        if "minimum" in spec and isinstance(value, int) and value < spec["minimum"]:
            problems.append(f"{key}: {value} < {spec['minimum']}")
        if "maximum" in spec and isinstance(value, int) and value > spec["maximum"]:
            problems.append(f"{key}: {value} > {spec['maximum']}")
        if "enum" in spec and value not in spec["enum"]:
            problems.append(f"{key}: {value!r} not in {spec['enum']}")
    return problems


def camera(det="cpu", vlm=None, **extra):
    base = {"id": "cam_a", "video": "uav_sample_front.avi", "detection": {"device": det}}
    if vlm:
        base["captioning"] = {"enabled": True, "device": vlm}
    return {**base, **extra}


@pytest.mark.parametrize("det,vlm", list(itertools.product(DEVICES, VLMS)))
def test_every_device_choice_gives_a_request_the_registered_pipeline_accepts(det, vlm):
    plan = plan_of(camera(det, vlm))
    assert plan.pipeline in VIDEO_PIPELINES, plan.pipeline
    assert schema_errors(plan.request["parameters"], VIDEO_PIPELINES[plan.pipeline]) == []


@pytest.mark.parametrize("det,vlm", list(itertools.product(DEVICES, VLMS)))
def test_every_device_choice_has_the_device_in_the_pipeline_it_selects(det, vlm):
    plan = plan_of(camera(det, vlm))
    gst = next(p["pipeline"] for p in va.pipeline_config("config-pymavlink") if p["name"] == plan.pipeline)
    assert f"gvadetect device={det.upper()}" in gst or re.search(rf"gvadetect[^!]*device={det.upper()}", gst)
    assert ("gvagenai" in gst) == bool(vlm)
    if vlm:
        assert re.search(rf"gvagenai[^!]*device={vlm.upper()}", gst)


@pytest.mark.parametrize("det,vlm", list(itertools.product(DEVICES, VLMS)))
def test_every_device_choice_for_a_live_camera_selects_a_realsense_pipeline_or_says_it_is_missing(det, vlm):
    plan = plan_of(camera(det, vlm, video=None, device="/dev/video0"), pipelines=None)
    if plan.pipeline in LIVE_PIPELINES:
        assert schema_errors(plan.request["parameters"], LIVE_PIPELINES[plan.pipeline]) == []
    else:
        with pytest.raises(cc.ConfigError, match="not in the pipeline server's config.json"):
            cc.build_plan(cc.parse_config({"cameras": [camera(det, vlm, video=None, device="/dev/video0")]}), check_files=False,
                          pipelines=set(VIDEO_PIPELINES))


@pytest.mark.parametrize("tokens", [1, 30, 70, 4096])
def test_caption_length_choices_are_within_what_the_pipeline_accepts(tokens):
    plan = plan_of(camera("cpu", "cpu", captioning={"enabled": True, "device": "cpu", "max_new_tokens": tokens}))
    assert plan.request["parameters"]["captioner_max_new_tokens"] == tokens
    assert schema_errors(plan.request["parameters"], VIDEO_PIPELINES[plan.pipeline]) == []


@pytest.mark.parametrize("prompt", ["Describe what you see.", "How many cars, trucks? It's busy - very.", "x", "A" * 400])
def test_prompts_the_guide_allows_are_accepted_by_the_pipeline(prompt):
    plan = plan_of(camera("cpu", None, captioning={"enabled": True, "device": "cpu", "prompt": prompt}))
    assert plan.request["parameters"]["captioner_prompt"] == prompt
    assert schema_errors(plan.request["parameters"], VIDEO_PIPELINES[plan.pipeline]) == []


@pytest.mark.parametrize("name", ["front_camera", "a", "cam_1", "x" * 32, "bottom_camera"])
def test_camera_names_give_stream_paths_and_topics_the_pipeline_accepts(name):
    plan = plan_of(camera("cpu", "cpu", id=name))
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,48}", plan.rtsp_path) and plan.rtsp_path == "uav-" + name.replace("_", "-")
    assert plan.mqtt_topic == f"uav/caption/{name}"
    assert schema_errors(plan.request["parameters"], VIDEO_PIPELINES[plan.pipeline]) == []


@pytest.mark.parametrize("path,topic", [("my-stream", "uav/caption/mine"), ("A_b-1", "uav/caption/X_y-2"), ("s" * 48, "uav/caption/" + "t" * 48)])
def test_own_stream_path_and_topic_are_used_as_given(path, topic):
    plan = plan_of(camera("cpu", "cpu", rtsp_path=path, mqtt_topic=topic))
    assert plan.rtsp_path == path and plan.mqtt_topic == topic
    assert plan.request["destination"]["frame"]["path"] == path
    assert plan.request["parameters"]["mqtt_topic"] == topic


@pytest.mark.parametrize("path", ["a b", "a/b", "../x", "", "s" * 49, "a;b"])
def test_a_stream_path_that_is_not_a_plain_name_is_refused(path):
    with pytest.raises(Exception):
        plan_of(camera("cpu", rtsp_path=path))


@pytest.mark.parametrize("topic", ["other/topic", "uav/caption/", "uav/caption/a b", "uav/caption/a/b", "#", "uav/#", "uav/caption/" + "t" * 49])
def test_a_caption_topic_outside_the_caption_namespace_is_refused(topic):
    with pytest.raises(Exception):
        plan_of(camera("cpu", "cpu", mqtt_topic=topic))


def test_the_overlay_switch_only_changes_the_frame_destination():
    on, off = plan_of(camera("cpu")), plan_of(camera("cpu", overlay=False))
    assert "overlay" not in on.request["destination"]["frame"] and off.request["destination"]["frame"]["overlay"] is False
    assert on.request["parameters"] == off.request["parameters"]


def test_a_disabled_camera_leaves_the_plan_and_its_settings_survive_in_the_file():
    config = cc.parse_config({"cameras": [camera("cpu"), camera("gpu", "gpu", id="cam_b", enabled=False)]})
    assert [p.camera_id for p in cc.build_plan(config, check_files=False)] == ["cam_a"]
    assert config.cameras[1].captioning.device == "gpu"


def test_cameras_that_share_a_model_share_one_loaded_instance_and_different_models_do_not():
    same = cc.build_plan(cc.parse_config({"cameras": [camera("gpu", id="a"), camera("gpu", id="b")]}), check_files=False)
    other = cc.build_plan(cc.parse_config({"cameras": [camera("gpu", id="a"), camera("gpu", id="b", detection={"device": "gpu", "model": "mine/m.xml"})]}), check_files=False)
    key = "detection_instance_id"
    assert same[0].request["parameters"][key] == same[1].request["parameters"][key]
    assert other[0].request["parameters"][key] != other[1].request["parameters"][key]
    for p in (*same, *other):
        assert schema_errors(p.request["parameters"], VIDEO_PIPELINES[p.pipeline]) == []


def test_the_same_model_file_name_in_two_folders_does_not_share_an_instance():
    plans = cc.build_plan(cc.parse_config({"cameras": [
        camera("cpu", id="a", detection={"device": "cpu", "model": "one/m.xml"}),
        camera("cpu", id="b", detection={"device": "cpu", "model": "two/m.xml"})]}), check_files=False)
    assert plans[0].request["parameters"]["detection_instance_id"] != plans[1].request["parameters"]["detection_instance_id"]


@pytest.mark.parametrize("model", ["yolo11s/yolo11s_openvino_model/yolo11s.xml", "my-model/v2/model.xml", "a.xml", "Folder_1/x.y.xml"])
def test_own_detection_models_inside_the_models_folder(model):
    plan = plan_of(camera("cpu", detection={"device": "cpu", "model": model}))
    assert plan.request["parameters"]["detection_model"] == f"{RES}/models/{model}"
    assert schema_errors(plan.request["parameters"], VIDEO_PIPELINES[plan.pipeline]) == []


@pytest.mark.parametrize("model", ["../x.xml", "/etc/x.xml", "a/../../x.xml", "m.bin", "m.onnx", "m.pt", "m", "a b.xml", "a;b.xml", "$(x).xml", ""])
def test_own_detection_models_outside_the_models_folder_or_not_openvino_are_refused(model):
    with pytest.raises(Exception):
        plan_of(camera("cpu", detection={"device": "cpu", "model": model}))


@pytest.mark.parametrize("video", ["a.avi", "my_clip-2.mp4", "x.mkv", "y.ts"])
def test_own_videos_of_the_supported_kinds_are_accepted(video):
    plan = plan_of(camera("cpu", video=video))
    assert plan.request["parameters"]["video"] == video
    assert schema_errors(plan.request["parameters"], VIDEO_PIPELINES[plan.pipeline]) == []


@pytest.mark.parametrize("video", ["../a.avi", "a b.avi", "a.mov", "a.avi;x", "/etc/a.avi", "a", ".avi", "x.AVI"])
def test_own_videos_the_pipeline_cannot_read_safely_are_refused(video):
    with pytest.raises(Exception):
        plan_of(camera("cpu", video=video))


@pytest.mark.parametrize("source", [{"video": "a.avi", "device": "/dev/video0"}, {"video": "a.avi", "rtsp": "rtsp://h/p"},
                                    {"device": "/dev/video0", "rtsp": "rtsp://h/p"}])
def test_a_camera_has_at_most_one_source(source):
    base = {"id": "a", "video": None, "detection": {"device": "cpu"}}
    with pytest.raises(Exception):
        cc.parse_config({"cameras": [{**base, **source}]})


def test_a_camera_without_a_source_gets_the_sample_video_and_live_settings_need_a_live_camera():
    assert cc.parse_config({"cameras": [{"id": "a"}]}).cameras[0].video == "uav_sample_front.avi"
    for extra in ({"width": 640}, {"height": 480}, {"fps": 15}):
        with pytest.raises(Exception):
            cc.parse_config({"cameras": [{"id": "a", **extra}]})
    live = cc.parse_config({"cameras": [{"id": "a", "device": "/dev/video0", "width": 640, "height": 480, "fps": 15}]})
    assert (live.cameras[0].width, live.cameras[0].height, live.cameras[0].fps) == (640, 480, 15)
    for extra in ({"width": 15}, {"height": 8000}, {"fps": 0}, {"fps": 121}):
        with pytest.raises(Exception):
            cc.parse_config({"cameras": [{"id": "a", "device": "/dev/video0", **extra}]})


@pytest.mark.parametrize("device,ok", [("/dev/video0", True), ("/dev/video12", True), ("/dev/v4l/by-id/usb-Intel_RealSense-video-index0", True),
                                       ("/dev/v4l/by-path/pci-0000:00:14.0-usb-0:2:1.0-video-index0", True), ("/dev/sda", False),
                                       ("/dev/video", False), ("video0", False), ("/dev/video0; rm", False), ("/dev/../etc/passwd", False)])
def test_live_camera_devices_are_video_nodes_only(device, ok):
    cam = {"id": "a", "device": device, "detection": {"device": "cpu"}}
    if ok:
        assert cc.parse_config({"cameras": [cam]})
    else:
        with pytest.raises(Exception):
            cc.parse_config({"cameras": [cam]})


@pytest.mark.parametrize("url,ok", [("rtsp://192.0.2.5:8554/stream", True), ("rtsp://cam.local/live/1", True), ("rtsp://host:8554/{uav_id}/nadir", True),
                                    ("http://x/y", False), ("rtsp://x", False), ("rtsp://x y/z", False), ("rtsp://x/;ls", False), ("ftp://x/y", False)])
def test_rtsp_sources_are_rtsp_urls_without_shell_characters(url, ok):
    cam = {"id": "a", "rtsp": url, "detection": {"device": "cpu"}}
    if ok:
        assert plan_of(cam)
    else:
        with pytest.raises(Exception):
            cc.parse_config({"cameras": [cam]})


def test_the_uav_id_goes_into_an_rtsp_source_and_must_be_a_plain_name(monkeypatch):
    cam = {"id": "a", "rtsp": "rtsp://host:8554/{uav_id}/nadir", "detection": {"device": "cpu"}}
    monkeypatch.setenv("UAV_ID", "uav-7")
    assert plan_of(cam).source_url == "rtsp://host:8554/uav-7/nadir"
    monkeypatch.setenv("UAV_ID", "bad id;")
    with pytest.raises(cc.ConfigError):
        plan_of(cam)


def test_a_missing_file_is_reported_by_name_for_every_kind(tmp_path):
    config = cc.parse_config({"cameras": [camera("cpu", "cpu", detection={"device": "cpu", "model": "m/x.xml"}, video="gone.avi")]})
    with pytest.raises(cc.ConfigError) as info:
        cc.build_plan(config, resources_dir=str(tmp_path))
    text = str(info.value)
    assert "gone.avi" in text and "m/x.xml" in text and "InternVL2-1B" in text


def test_the_shipped_realsense_file_and_the_standard_file_both_select_registered_pipelines():
    for file, registered in (("cameras-pymavlink.yaml", VIDEO_PIPELINES),):
        config = cc.load_config(str(repo.VA / "configs" / file))
        for p in cc.build_plan(config, check_files=False):
            assert p.pipeline in registered
            assert schema_errors(p.request["parameters"], registered[p.pipeline]) == []
