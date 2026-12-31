# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Every rule of the camera configuration, so a typo in the cameras file is caught with a clear message."""

import json

import pytest

from lib import va

cc = va.camera_config()

# field path (a camera field, or section.field) -> (accepted values, refused values)
FIELD_RULES = {
    "id": (["a", "front_camera", "a1_b2", "x" * 32, "cam_1"], ["", "Front", "1a", "a-b", "a b", "x" * 33, "_a", "a.b", "é"]),
    "video": (
        ["uav_sample_front.avi", "a.mp4", "b-c_d.mkv", "clip.ts", "x.y.avi"],
        ["a.mov", "dir/a.avi", "a b.avi", ".avi", "a.avi;rm", "../a.avi", "a", "clip.AVI"],
    ),
    "device": (
        ["/dev/video0", "/dev/video12", "/dev/v4l/by-id/usb-Intel_RealSense-video-index0", "/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1:1.0-video-index0"],
        ["/dev/null", "/dev/video", "/dev/video1234", "/etc/passwd", "video0", "/dev/v4l/by-id/a b", "/dev/v4l/by-id/../x"],
    ),
    "rtsp": (
        ["rtsp://host.docker.internal:8554/{uav_id}/nadir", "rtsp://10.0.0.5/live", "rtsp://cam-1.local:554/a/b_c.d-e", "rtsp://h/{uav_id}/{uav_id}"],
        [
            "http://h/x",
            "rtsp://user:pw@h/x",
            "rtsp://h",
            "rtsp://h/",
            "rtsp://h:123456/x",
            "rtsp://h/x y",
            "rtsp://h/{other}",
            "rtsp://h/{uav_id",
            "rtsp://h/uav_id}",
            "rtsp://h/{}",
            "rtsp://{uav_id}/x",
            "rtsp://h/x?token=1",
        ],
    ),
    "rtsp_path": (["uav-front", "a_b-1", "x" * 48], ["x" * 49, "", "a b", "a/b", "a.b"]),
    "mqtt_topic": (
        ["uav/caption/front", "uav/caption/a_b-1", "uav/caption/" + "x" * 48],
        ["uav/caption/" + "x" * 49, "uav/caption/", "uav/other/x", "uav/caption/a/b", "uav/caption/+", "caption/x", "#"],
    ),
    "detection.device": (["cpu", "gpu", "npu"], ["tpu", "CPU", "", "gpu0"]),
    "detection.model": (
        ["yolo11s/yolo11s_openvino_model/yolo11s.xml", "m.xml", "a/b/c.xml", "my_model-1.xml"],
        # yolo..v2: the pipeline schema refuses it at arming, so `make check-cameras` refuses it too
        ["/abs/m.xml", "../m.xml", "a/../b.xml", "a/..", "m.bin", "a b.xml", "a;b.xml", "m.xml.bak", "", "yolo..v2/m.xml"],
    ),
    "captioning.device": (["cpu", "gpu"], ["npu", "GPU"]),
    "captioning.max_new_tokens": ([1, 50, 4096], [0, 4097, -1, "many", 1.5]),
    "captioning.model": (["InternVL2-1B", "gemma-4-E4B-it-int8-ov", "a.b_c"], ["..", ".", "...", "a b", "a/b", "a;b", ""]),
    "captioning.prompt": (
        ["Describe what you see in the scene.", "What's there? Yes, here - ok.", "Count 3 cars"],
        ['say "hi"', "a;b", "$(id)", "line\nbreak", "back`tick", "{parameters[x]}", ""],
    ),
}
# a YAML block scalar (`prompt: >`) ends with a newline; it must not reach a pipeline parameter
TRAILING_NEWLINE = {"id": "a\n", "video": "a.avi\n", "rtsp": "rtsp://h/x\n", "rtsp_path": "uav-a\n", "captioning.prompt": "Describe the scene.\n"}


def _cases(index):
    rules = [(path, value) for path, values in FIELD_RULES.items() for value in values[index]]
    if index == 1:
        rules += [pytest.param(path, value, id=f"{path}-trailing-newline") for path, value in TRAILING_NEWLINE.items()]
    return rules


def cam(**kw):
    kw.setdefault("id", "front_camera")
    return cc.Camera(**kw)


def one(**kw):
    """A document with one camera (id `a` unless given)."""
    kw.setdefault("id", "a")
    return {"cameras": [kw]}


def one_with(path, value):
    """A one-camera document with the camera field or section.field at `path` set to `value`."""
    section, _, field = path.rpartition(".")
    return one(**({section: {field: value}} if section else {field: value}))


def errors(data):
    with pytest.raises(cc.ConfigError) as info:
        cc.parse_config(data)
    return str(info.value)


# ── field rules ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("path,value", _cases(0))
def test_an_accepted_value_reaches_the_camera_unchanged(path, value):
    section, _, field = path.rpartition(".")
    camera = cc.parse_config(one_with(path, value)).cameras[0]
    assert getattr(getattr(camera, section) if section else camera, field) == value


@pytest.mark.parametrize("path,value", _cases(1))
def test_a_refused_value_is_reported_at_its_field_path(path, value):
    assert f"cameras.0.{path}" in errors(one_with(path, value))


@pytest.mark.parametrize("field,low,high", [("width", 16, 7680), ("height", 16, 4320), ("fps", 1, 120)])
def test_live_camera_size_and_rate_are_kept_within_their_limits(field, low, high):
    assert getattr(cam(device="/dev/video0", **{field: low}), field) == low
    assert getattr(cam(device="/dev/video0", **{field: high}), field) == high
    for bad in (low - 1, high + 1):
        assert f"cameras.0.{field}" in errors(one(device="/dev/video0", **{field: bad}))


# ── sources ───────────────────────────────────────────────────────────────────


def test_a_camera_without_a_source_uses_the_sample_video():
    assert cam().video == "uav_sample_front.avi"
    assert cam(video=None).video == "uav_sample_front.avi"


@pytest.mark.parametrize(
    "sources",
    [
        {"video": "a.avi", "device": "/dev/video0"},
        {"video": "a.avi", "rtsp": "rtsp://h/x"},
        {"device": "/dev/video0", "rtsp": "rtsp://h/x"},
        {"video": "a.avi", "device": "/dev/video0", "rtsp": "rtsp://h/x"},
    ],
    ids=["video+device", "video+rtsp", "device+rtsp", "all"],
)
def test_a_camera_may_have_only_one_source(sources):
    assert "set only one of" in errors(one(**sources))


@pytest.mark.parametrize("source", [{}, {"video": "a.avi"}, {"rtsp": "rtsp://h/x"}], ids=["default", "video", "rtsp"])
@pytest.mark.parametrize("field,value", [("width", 1280), ("height", 720), ("fps", 30)])
def test_camera_size_and_rate_need_a_live_camera(source, field, value):
    assert "apply to a live camera" in errors(one(**source, **{field: value}))


# ── whole file ────────────────────────────────────────────────────────────────


def test_unset_fields_take_the_documented_defaults():
    c = cam()
    assert (c.enabled, c.overlay) == (True, True)
    assert (c.rtsp, c.device, c.width, c.height, c.fps, c.rtsp_path, c.mqtt_topic) == (None,) * 7
    assert c.detection.device == "npu" and c.detection.model == "yolo11s/yolo11s_openvino_model/yolo11s.xml"
    assert c.captioning.enabled is False and c.captioning.device == "gpu" and c.captioning.model == "InternVL2-1B"
    assert c.captioning.max_new_tokens == 50 and c.captioning.prompt == "Describe what you see in the scene."
    assert cc.parse_config(one()).version == cc.SCHEMA_VERSION


@pytest.mark.parametrize(
    "data,key",
    [
        (one(captionning={"enabled": True}), "captionning"),
        (one(captioning={"enabld": True}), "enabld"),
        (one(detection={"modle": "m.xml"}), "modle"),
        ({**one(), "extra": 1}, "extra"),
    ],
)
def test_a_misspelled_key_is_an_error_not_ignored(data, key):
    message = errors(data)
    assert key in message and "Extra inputs are not permitted" in message


def test_only_the_supported_version_is_accepted():
    assert cc.parse_config({"version": cc.SCHEMA_VERSION, **one()})
    assert "unsupported version 2" in errors({"version": 2, **one()})


@pytest.mark.parametrize("data", [{}, {"cameras": []}, {"cameras": None}])
def test_a_file_without_cameras_is_refused(data):
    assert "cameras" in errors(data)


@pytest.mark.parametrize("data", [[], "text", 3, None])
def test_the_document_must_be_a_mapping(data):
    with pytest.raises(cc.ConfigError, match="mapping"):
        cc.parse_config(data)


@pytest.mark.parametrize(
    "cameras,message",
    [
        ([{"id": "a"}, {"id": "a"}], "duplicate camera id 'a'"),
        ([{"id": "a_b"}, {"id": "c", "rtsp_path": "uav-a-b"}], "duplicate RTSP path 'uav-a-b'"),
        ([{"id": "a", "rtsp_path": "s"}, {"id": "b", "rtsp_path": "s"}], "duplicate RTSP path 's'"),
        ([{"id": "a", "device": "/dev/video0"}, {"id": "b", "device": "/dev/video0"}], "duplicate camera device '/dev/video0'"),
        ([{"id": "a", "enabled": False}, {"id": "a"}], "duplicate camera id 'a'"),
    ],
    ids=["id", "default-vs-chosen-path", "chosen-paths", "device", "disabled-counts-too"],
)
def test_duplicates_are_refused_and_name_both_cameras(cameras, message):
    text = errors({"cameras": cameras})
    assert message in text and f"'{cameras[0]['id']}' and '{cameras[1]['id']}'" in text


def test_cameras_with_different_sources_do_not_clash():
    config = cc.parse_config({"cameras": [{"id": "a", "device": "/dev/video0"}, {"id": "b", "device": "/dev/video1"}, {"id": "c"}, {"id": "d"}]})
    assert [c.id for c in config.cameras] == ["a", "b", "c", "d"]


def test_every_problem_is_listed_not_only_the_first():
    message = errors(one(id="A", video="x.mov", detection={"device": "tpu"}))
    assert {line.split(":")[0] for line in message.splitlines()} == {"cameras.0.id", "cameras.0.video", "cameras.0.detection.device"}


def test_error_lines_say_where_the_problem_is_without_pydantic_noise():
    assert errors(one(overlay="maybe")).startswith("cameras.0.overlay: ")
    assert "Value error" not in errors(one(id="A"))


# ── loading ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "name,text", [("c.yaml", "version: 1\ncameras:\n  - id: a\n    overlay: false\n"), ("c.json", json.dumps(one(overlay=False)))], ids=["yaml", "json"]
)
def test_a_yaml_or_json_file_loads(tmp_path, name, text):
    f = tmp_path / name
    f.write_text(text)
    camera = cc.load_config(str(f)).cameras[0]
    assert (camera.id, camera.overlay) == ("a", False)


@pytest.mark.parametrize(
    "name,content,message",
    [
        ("nope.yaml", None, "cannot read"),
        (".", None, "cannot read"),
        ("c.yaml", "cameras: [unclosed\n", "not valid YAML"),
        ("c.yaml", "", "mapping"),
        ("c.yaml", "- a\n- b\n", "mapping"),
        # saved as Latin-1: a ConfigError the manager reports, not a traceback
        ("c.yaml", b"cameras:\n  - id: a\n    captioning: {prompt: caf\xe9}\n", "not UTF-8 text"),
    ],
    ids=["missing", "directory", "broken-yaml", "empty", "list", "not-utf8"],
)
def test_a_file_that_cannot_be_read_or_parsed_is_a_config_error(tmp_path, name, content, message):
    f = tmp_path / name
    if isinstance(content, bytes):
        f.write_bytes(content)
    elif content is not None:
        f.write_text(content)
    with pytest.raises(cc.ConfigError, match=message):
        cc.load_config(str(f))


def test_the_json_schema_describes_a_camera_for_forms():
    schema = cc.json_schema()
    assert schema["additionalProperties"] is False
    camera = schema["$defs"]["Camera"]["properties"]
    assert set(camera) == {
        "id",
        "enabled",
        "video",
        "rtsp",
        "device",
        "width",
        "height",
        "fps",
        "detection",
        "captioning",
        "overlay",
        "rtsp_path",
        "mqtt_topic",
    }
    assert {"Detection", "Captioning"} <= set(schema["$defs"])
    json.dumps(schema)
