# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-01: every rule of the camera configuration, so a typo in the cameras file is caught with a clear message."""
import json

import pytest

from lib import va

cc = va.camera_config()


def cam(**kw):
    kw.setdefault("id", "front_camera")
    return cc.Camera(**kw)


def errors(data):
    with pytest.raises(cc.ConfigError) as info:
        cc.parse_config(data)
    return str(info.value)


def one(**kw):
    kw.setdefault("id", "a")
    return {"cameras": [kw]}


# ── ids and sources ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("value", ["a", "front_camera", "a1_b2", "x" * 32, "cam_1"])
def test_valid_camera_ids(value):
    assert cam(id=value).id == value


@pytest.mark.parametrize("value", ["", "Front", "1a", "a-b", "a b", "x" * 33, "_a", "a.b", "é"])
def test_invalid_camera_ids(value):
    assert "cameras.0.id" in errors(one(id=value))


@pytest.mark.parametrize("value", ["uav_sample_front.avi", "a.mp4", "b-c_d.mkv", "clip.ts", "A.AVI".lower()])
def test_valid_video_names(value):
    assert cam(video=value).video == value


@pytest.mark.parametrize("value", ["a.mov", "dir/a.avi", "a b.avi", ".avi", "a.avi;rm", "../a.avi", "a"])
def test_invalid_video_names(value):
    assert "cameras.0.video" in errors(one(video=value))


def test_a_camera_without_a_source_uses_the_sample_video():
    assert cam().video == "uav_sample_front.avi"


@pytest.mark.parametrize("extra", [
    {"video": "a.avi", "device": "/dev/video0"},
])
def test_exactly_one_source(extra):
    assert "set only one of" in errors(one(**extra))


@pytest.mark.parametrize("field,value", [("width", 1280), ("height", 720), ("fps", 30)])
def test_camera_size_and_rate_need_a_live_camera(field, value):
    assert "apply to a live camera" in errors(one(**{field: value}))


@pytest.mark.parametrize("device", ["/dev/video0", "/dev/video12", "/dev/v4l/by-id/usb-Intel_RealSense-video-index0",
                                    "/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1:1.0-video-index0"])
def test_valid_devices(device):
    assert cam(device=device).device == device


@pytest.mark.parametrize("device", ["/dev/null", "/dev/video", "/dev/video1234", "/etc/passwd", "video0", "/dev/v4l/by-id/a b",
                                    "/dev/v4l/by-id/../x"])
def test_invalid_devices(device):
    assert "cameras.0.device" in errors(one(device=device))


@pytest.mark.parametrize("field,low,high", [("width", 16, 7680), ("height", 16, 4320), ("fps", 1, 120)])
def test_live_camera_limits(field, low, high):
    assert getattr(cam(device="/dev/video0", **{field: low}), field) == low
    assert getattr(cam(device="/dev/video0", **{field: high}), field) == high
    for bad in (low - 1, high + 1):
        assert f"cameras.0.{field}" in errors(one(device="/dev/video0", **{field: bad}))


# ── detection and captioning ──────────────────────────────────────────────────

@pytest.mark.parametrize("device", ["cpu", "gpu", "npu"])
def test_detection_devices(device):
    assert cc.Detection(device=device).device == device


@pytest.mark.parametrize("device", ["tpu", "CPU", "", "gpu0"])
def test_invalid_detection_devices(device):
    assert "detection.device" in errors(one(detection={"device": device}))


@pytest.mark.parametrize("model", ["yolo11s/yolo11s_openvino_model/yolo11s.xml", "m.xml", "a/b/c.xml", "my_model-1.xml"])
def test_valid_detection_models(model):
    assert cc.Detection(model=model).model == model


@pytest.mark.parametrize("model", ["/abs/m.xml", "../m.xml", "a/../b.xml", "m.bin", "a b.xml", "a;b.xml", "m.xml.bak", ""])
def test_invalid_detection_models(model):
    assert "detection.model" in errors(one(detection={"model": model}))


def test_the_vlm_runs_on_cpu_or_gpu_only():
    assert cc.Captioning(device="cpu").device == "cpu"
    assert "captioning.device" in errors(one(captioning={"device": "npu"}))


@pytest.mark.parametrize("tokens,ok", [(1, True), (50, True), (4096, True), (0, False), (4097, False), (-1, False)])
def test_caption_length_limits(tokens, ok):
    if ok:
        assert cc.Captioning(max_new_tokens=tokens).max_new_tokens == tokens
    else:
        assert "captioning.max_new_tokens" in errors(one(captioning={"max_new_tokens": tokens}))


@pytest.mark.parametrize("name,ok", [("InternVL2-1B", True), ("gemma-4-E4B-it-int8-ov", True), ("a.b_c", True),
                                     ("..", False), (".", False), ("a b", False), ("a/b", False), ("a;b", False), ("", False)])
def test_vlm_folder_names(name, ok):
    if ok:
        assert cc.Captioning(model=name).model == name
    else:
        assert "captioning.model" in errors(one(captioning={"model": name}))


@pytest.mark.parametrize("prompt,ok", [
    ("Describe what you see in the scene.", True), ("What's there? Yes, here - ok.", True), ("Count 3 cars", True),
    ('say "hi"', False), ("a;b", False), ("$(id)", False), ("line\nbreak", False), ("back`tick", False), ("", False),
])
def test_prompt_characters(prompt, ok):
    if ok:
        assert cc.Captioning(prompt=prompt).prompt == prompt
    else:
        assert "captioning.prompt" in errors(one(captioning={"prompt": prompt}))


@pytest.mark.parametrize("path,ok", [("uav-front", True), ("a_b-1", True), ("x" * 48, True), ("x" * 49, False), ("", False),
                                     ("a b", False), ("a/b", False), ("a.b", False)])
def test_rtsp_path_rule(path, ok):
    if ok:
        assert cam(rtsp_path=path).rtsp_path == path
    else:
        assert "cameras.0.rtsp_path" in errors(one(rtsp_path=path))


@pytest.mark.parametrize("topic,ok", [("uav/caption/front", True), ("uav/caption/a_b-1", True), ("uav/caption/" + "x" * 48, True),
                                      ("uav/caption/" + "x" * 49, False), ("uav/caption/", False), ("uav/other/x", False),
                                      ("uav/caption/a/b", False), ("caption/x", False), ("#", False)])
def test_mqtt_topic_rule(topic, ok):
    if ok:
        assert cam(mqtt_topic=topic).mqtt_topic == topic
    else:
        assert "cameras.0.mqtt_topic" in errors(one(mqtt_topic=topic))


# ── whole file ────────────────────────────────────────────────────────────────

def test_defaults():
    c = cam()
    assert (c.enabled, c.overlay) == (True, True)
    assert c.detection.device == "npu" and c.detection.model.endswith("yolo11s.xml")
    assert c.captioning.enabled is False and c.captioning.device == "gpu" and c.captioning.model == "InternVL2-1B"
    assert c.captioning.max_new_tokens == 50


def test_a_misspelled_key_is_an_error_not_ignored():
    assert "captionning" in errors(one(captionning={"enabled": True}))
    assert "Extra inputs are not permitted" in errors(one(captioning={"enabld": True}))
    assert "Extra inputs are not permitted" in errors({"cameras": [{"id": "a"}], "extra": 1})


def test_version_must_be_the_supported_one():
    assert cc.parse_config({"version": cc.SCHEMA_VERSION, "cameras": [{"id": "a"}]})
    assert "unsupported version 2" in errors({"version": 2, "cameras": [{"id": "a"}]})


@pytest.mark.parametrize("data", [{}, {"cameras": []}, {"cameras": None}])
def test_at_least_one_camera(data):
    assert "cameras" in errors(data)


@pytest.mark.parametrize("data", [[], "text", 3, None])
def test_the_document_must_be_a_mapping(data):
    with pytest.raises(cc.ConfigError, match="mapping"):
        cc.parse_config(data)


def test_duplicate_camera_ids():
    assert "duplicate camera id 'a'" in errors({"cameras": [{"id": "a"}, {"id": "a"}]})


def test_duplicate_stream_paths_even_with_different_ids():
    message = errors({"cameras": [{"id": "a_b"}, {"id": "c", "rtsp_path": "uav-a-b"}]})
    assert "duplicate RTSP path 'uav-a-b'" in message


def test_duplicate_live_camera_devices():
    message = errors({"cameras": [{"id": "a", "device": "/dev/video0"}, {"id": "b", "device": "/dev/video0"}]})
    assert "duplicate camera device '/dev/video0'" in message


def test_every_problem_is_listed_not_only_the_first():
    message = errors({"cameras": [{"id": "A", "video": "x.mov", "detection": {"device": "tpu"}}]})
    assert len(message.splitlines()) >= 3, message


def test_error_lines_say_where_the_problem_is():
    for line in errors({"cameras": [{"id": "a", "overlay": "maybe"}]}).splitlines():
        assert line.startswith("cameras.0.")


# ── loading ───────────────────────────────────────────────────────────────────

def test_load_a_yaml_file(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("version: 1\ncameras:\n  - id: a\n    overlay: false\n")
    config = cc.load_config(str(f))
    assert config.cameras[0].overlay is False


def test_a_json_file_loads_too(tmp_path):
    f = tmp_path / "c.json"
    f.write_text(json.dumps({"cameras": [{"id": "a"}]}))
    assert cc.load_config(str(f)).cameras[0].id == "a"


def test_a_missing_file(tmp_path):
    with pytest.raises(cc.ConfigError, match="cannot read"):
        cc.load_config(str(tmp_path / "nope.yaml"))


def test_broken_yaml(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("cameras: [unclosed\n")
    with pytest.raises(cc.ConfigError, match="not valid YAML"):
        cc.load_config(str(f))


def test_an_empty_file(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("")
    with pytest.raises(cc.ConfigError, match="mapping"):
        cc.load_config(str(f))


def test_json_schema_describes_a_camera_for_forms():
    schema = cc.json_schema()
    assert schema["additionalProperties"] is False
    camera = schema["$defs"]["Camera"]["properties"]
    assert {"id", "video", "rtsp", "device", "detection", "captioning", "overlay", "rtsp_path", "mqtt_topic"} <= set(camera)
    json.dumps(schema)
