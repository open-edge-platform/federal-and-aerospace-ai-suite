# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The start requests built from the cameras file (the only thing the manager sends to DLSPS)."""

import itertools
import os
import re
import shutil

import pytest

from lib import va

cc = va.camera_config()
RES = "/home/pipeline-server/resources"
SOURCES = {"video": {}, "device": {"device": "/dev/video0"}, "rtsp": {"rtsp": "rtsp://h:8554/{uav_id}/nadir"}}
PIPELINE_PREFIX = {"video": "uav_object_detection", "device": "uav_camera", "rtsp": "uav_object_detection"}
SERVER_CONFIG = {"video": "config-pymavlink", "device": "config-pymavlink-realsense", "rtsp": "config-uavsdk"}
# every source with every detection device, without captions (None) or with the VLM on each device
EVERY_SOURCE_AND_DEVICE = pytest.mark.parametrize(
    "source,det,vlm",
    [pytest.param(*combo, id="-".join(c or "no-vlm" for c in combo)) for combo in itertools.product(SOURCES, ("cpu", "gpu", "npu"), (None, "cpu", "gpu"))],
)


def plan(*cameras, **kw):
    kw.setdefault("check_files", False)
    return cc.build_plan(cc.parse_config({"cameras": list(cameras)}), **kw)


def request_of(camera, **kw):
    return plan(camera, **kw)[0].request


def params_of(camera, **kw):
    return request_of(camera, **kw)["parameters"]


def caption(device="gpu", **kw):
    return {"enabled": True, "device": device, **kw}


def source_camera(source, det, vlm, camera_id="a", **captioning):
    return {"id": camera_id, **SOURCES[source], "detection": {"device": det}, **({"captioning": caption(vlm, **captioning)} if vlm else {})}


def instance_ids(*cameras, key="detection_instance_id"):
    return [p.request["parameters"][key] for p in plan(*cameras)]


# ── which pipeline ────────────────────────────────────────────────────────────


@EVERY_SOURCE_AND_DEVICE
def test_each_source_and_device_pair_selects_the_documented_pipeline(source, det, vlm):
    assert plan(source_camera(source, det, vlm))[0].pipeline == f"{PIPELINE_PREFIX[source]}_{det}" + (f"_{vlm}" if vlm else "")


def test_the_captioning_device_is_ignored_while_captions_are_off():
    assert plan({"id": "a", "detection": {"device": "cpu"}, "captioning": {"enabled": False, "device": "cpu"}})[0].pipeline == "uav_object_detection_cpu"


def test_disabled_cameras_are_left_out_and_order_is_kept():
    result = plan({"id": "c"}, {"id": "b", "enabled": False}, {"id": "a", "rtsp_path": "zzz"})
    assert [p.camera_id for p in result] == ["c", "a"]


def test_a_file_with_every_camera_disabled_plans_nothing():
    assert plan({"id": "a", "enabled": False}) == []


# ── parameters ────────────────────────────────────────────────────────────────


def test_a_video_camera_sends_the_video_and_the_absolute_model_path():
    params = params_of({"id": "a", "video": "uav_sample_back.avi", "detection": {"model": "other/o.xml"}})
    assert params["video"] == "uav_sample_back.avi"
    assert params["detection_model"] == f"{RES}/models/other/o.xml"
    assert not {"device", "rtsp_url"} & set(params)


def test_the_resources_folder_prefixes_every_model_path():
    params = params_of({"id": "a", "captioning": caption("cpu")}, resources_dir="/srv/res")
    assert params["detection_model"].startswith("/srv/res/models/") and params["captioner_model_path"] == "/srv/res/ov_models/cpu/InternVL2-1B"


@pytest.mark.parametrize("chosen,expected", [({}, (1280, 720, 30)), ({"width": 640, "height": 480, "fps": 15}, (640, 480, 15))], ids=["defaults", "chosen"])
def test_a_live_camera_sends_its_device_size_and_rate(chosen, expected):
    params = params_of({"id": "a", "device": "/dev/video4", **chosen})
    assert params["device"] == "/dev/video4"
    assert (params["camera_width"], params["camera_height"], params["camera_fps"]) == expected
    assert not {"video", "rtsp_url"} & set(params)


def test_an_rtsp_camera_sends_its_url_with_the_uav_id_filled_in(monkeypatch):
    monkeypatch.setenv("UAV_ID", "uav_7")
    result = plan({"id": "a", "rtsp": "rtsp://h:8554/{uav_id}/nadir/{uav_id}"})[0]
    assert result.request["parameters"]["rtsp_url"] == result.source_url == "rtsp://h:8554/uav_7/nadir/uav_7"
    assert not {"video", "device"} & set(result.request["parameters"])
    assert result.summary.startswith("rtsp://h:8554/uav_7/nadir/uav_7: ")


def test_only_rtsp_cameras_have_a_source_to_probe():
    assert [p.source_url for p in plan({"id": "a"}, {"id": "b", "device": "/dev/video0"})] == [None, None]


@pytest.mark.parametrize("value", ["uav-1", "UAV_2", "x" * 32])
def test_a_good_uav_id_is_used_as_set(monkeypatch, value):
    monkeypatch.setenv("UAV_ID", value)
    assert cc.uav_id() == value


def test_the_uav_id_defaults_to_uav_1(monkeypatch):
    monkeypatch.delenv("UAV_ID")
    assert cc.uav_id() == "uav-1"


@pytest.mark.parametrize("value", ["", "a b", "x" * 33, "a/b", "a:b"])
def test_a_bad_uav_id_is_refused_only_when_an_rtsp_camera_needs_it(monkeypatch, value):
    monkeypatch.setenv("UAV_ID", value)
    with pytest.raises(cc.ConfigError, match="UAV_ID"):
        plan({"id": "a", "rtsp": "rtsp://h/{uav_id}/x"})
    assert plan({"id": "a"}), "a file without RTSP cameras does not depend on UAV_ID"


@pytest.mark.parametrize(
    "camera,label",
    [
        ({"id": "front_camera", "detection": {"device": "npu"}}, "front-camera-NPU"),
        ({"id": "front_camera", "detection": {"device": "gpu"}, "captioning": caption("cpu")}, "front-camera-GPU-CPU-Caption"),
    ],
    ids=["detection", "captions"],
)
def test_the_overlay_label_names_the_camera_and_devices(camera, label):
    assert params_of(camera)["overlay_label"] == label


def test_the_longest_camera_id_still_gives_a_label_the_pipeline_accepts():
    label = params_of({"id": "x" * 32, "detection": {"device": "npu"}, "captioning": caption("gpu")})["overlay_label"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,48}", label), label


# ── shared model instances ────────────────────────────────────────────────────


@pytest.mark.parametrize("model", ["yolo11s/yolo11s_openvino_model/yolo11s.xml", "a/./m.xml", "a//m.xml"])
def test_cameras_with_the_same_device_and_model_file_share_one_loaded_model(model):
    a, b = instance_ids({"id": "a", "detection": {"model": model}}, {"id": "b", "detection": {"model": os.path.normpath(model)}})
    assert a == b


def test_a_different_device_or_model_gets_its_own_instance():
    ids = instance_ids(
        {"id": "a"},
        {"id": "b", "detection": {"device": "gpu"}},
        {"id": "c", "detection": {"model": "other/yolo11s.xml"}},
        {"id": "d", "detection": {"model": "else/yolo11s.xml"}},
    )
    assert len(set(ids)) == 4, "same file name in two folders must not share a model"


def test_instance_ids_satisfy_the_schema_pattern():
    ids = instance_ids(
        {"id": "a", "captioning": caption()}, {"id": "b", "detection": {"model": "Weird-Name.v2/Model.xml"}, "captioning": caption(model="My.VLM-2")}
    )
    ids += instance_ids({"id": "a", "captioning": caption()}, {"id": "b", "captioning": caption(model="My.VLM-2")}, key="captioner_instance_id")
    assert all(re.fullmatch(r"[a-z0-9_]+", i) for i in ids), ids


def test_cameras_with_the_same_vlm_share_it_unless_the_device_or_caption_length_differs():
    cameras = [("a", {}), ("b", {}), ("c", {"max_new_tokens": 70}), ("d", {"device": "cpu"})]
    ids = instance_ids(*({"id": i, "captioning": caption(**kw)} for i, kw in cameras), key="captioner_instance_id")
    assert ids[0] == ids[1] and len(set(ids)) == 3


@pytest.mark.parametrize("other", ["InternVL2_1B", "internvl2-1b", "InternVL2.1B"])
def test_different_vlm_folders_never_share_a_loaded_model(other):
    ids = instance_ids({"id": "a", "captioning": caption(model="InternVL2-1B")}, {"id": "b", "captioning": caption(model=other)}, key="captioner_instance_id")
    assert ids[0] != ids[1]


# ── captions ──────────────────────────────────────────────────────────────────


def test_captioning_settings_reach_the_captioner_parameters():
    result = plan({"id": "front_camera", "captioning": caption("gpu", model="gemma-4-E4B-it-int8-ov", prompt="Count the cars.", max_new_tokens=70)})[0]
    p = result.request["parameters"]
    assert p["captioner_model_path"] == f"{RES}/ov_models/gpu/gemma-4-E4B-it-int8-ov"
    assert p["captioner_prompt"] == "Count the cars." and p["captioner_max_new_tokens"] == 70
    assert p["mqtt_topic"] == "uav/caption/front_camera" == result.mqtt_topic


def test_the_caption_topic_can_be_chosen():
    result = plan({"id": "a", "mqtt_topic": "uav/caption/custom", "captioning": caption()})[0]
    assert result.request["parameters"]["mqtt_topic"] == result.mqtt_topic == "uav/caption/custom"


def test_without_captions_no_captioner_parameter_is_sent():
    result = plan({"id": "a", "mqtt_topic": "uav/caption/ignored"})[0]
    assert result.mqtt_topic is None
    assert not [k for k in result.request["parameters"] if k.startswith("captioner_") or k == "mqtt_topic"]


# ── destination ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kw,thickness", [({"thickness": "4"}, "4"), ({}, "6")], ids=["chosen-thickness", "default-thickness"])
def test_the_destination_is_an_h264_rtsp_stream_with_keyframes_and_thickness(kw, thickness):
    frame = request_of({"id": "front_camera"}, **kw)["destination"]["frame"]
    assert frame == {"type": "rtsp", "path": "uav-front-camera", "encoding": "h264", "encode-gop-size": 15, "overlay-properties": {"thickness": thickness}}
    assert cc.H264_GOP_SIZE == 15


def test_the_stream_path_can_be_chosen():
    result = plan({"id": "a", "rtsp_path": "my-stream"})[0]
    assert result.rtsp_path == result.request["destination"]["frame"]["path"] == "my-stream"


def test_the_overlay_flag_reaches_the_request_only_when_false():
    assert "overlay" not in request_of({"id": "a"})["destination"]["frame"]
    result = plan({"id": "a", "overlay": False})[0]
    assert result.request["destination"]["frame"]["overlay"] is False and result.overlay is False


@EVERY_SOURCE_AND_DEVICE
def test_the_request_body_has_only_destination_frame_and_parameters(source, det, vlm):
    """DLSPS validates destination.metadata.path against its own folder, so the application never sends one."""
    request = request_of(source_camera(source, det, vlm))
    assert set(request) == {"destination", "parameters"} and set(request["destination"]) == {"frame"}


def test_the_summary_line_mentions_source_and_devices():
    assert (
        plan({"id": "a", "detection": {"device": "npu"}, "captioning": caption("gpu")})[0].summary == "uav_sample_front.avi: NPU yolo11s.xml + GPU InternVL2-1B"
    )
    assert plan({"id": "a", "device": "/dev/video2"})[0].summary == "/dev/video2: NPU yolo11s.xml (no captions)"


# ── files and server pipelines ────────────────────────────────────────────────


@pytest.mark.parametrize("camera", [{"id": "a", "captioning": caption("gpu")}, {"id": "a", "rtsp": "rtsp://h/x"}], ids=["video-with-captions", "rtsp"])
def test_a_complete_resources_folder_is_accepted(resources, camera):
    """An RTSP camera needs no video file."""
    assert plan(camera, resources_dir=resources, check_files=True)


def test_missing_files_are_all_reported(tmp_path):
    with pytest.raises(cc.ConfigError) as info:
        plan({"id": "a", "captioning": caption("gpu")}, {"id": "b", "video": "b.avi"}, resources_dir=str(tmp_path), check_files=True)
    lines = str(info.value).splitlines()
    assert [line.split(":")[0] for line in lines] == ["cameras[a]"] * 3 + ["cameras[b]"] * 2
    assert "video not found" in lines[0] and "detection model not found" in lines[1] and "captioning model not found" in lines[2]


def test_only_the_vlm_of_the_chosen_device_must_be_there(resources):
    shutil.rmtree(resources / "ov_models/cpu")
    assert plan({"id": "a", "captioning": caption("gpu")}, resources_dir=resources, check_files=True)
    with pytest.raises(cc.ConfigError, match="captioning model not found"):
        plan({"id": "a", "captioning": caption("cpu")}, resources_dir=resources, check_files=True)


def test_a_missing_live_camera_is_a_warning_when_others_can_start(monkeypatch, resources):
    monkeypatch.setattr(cc, "_device_problem", lambda device: f"camera device {device} not found")
    cameras = ({"id": "a"}, {"id": "cam", "device": "/dev/video9"})
    left_out = []
    result = plan(*cameras, resources_dir=resources, check_files=True, unavailable=left_out)
    assert [p.camera_id for p in result] == ["a"]
    assert left_out == ["cameras[cam]: camera device /dev/video9 not found"]
    with pytest.raises(cc.ConfigError, match="not found"):
        plan(*cameras, resources_dir=resources, check_files=True)


def test_a_live_camera_that_is_there_is_planned(monkeypatch, resources):
    monkeypatch.setattr(cc, "_device_problem", lambda device: None)
    left_out = []
    assert [p.camera_id for p in plan({"id": "cam", "device": "/dev/video9"}, resources_dir=resources, check_files=True, unavailable=left_out)] == ["cam"]
    assert left_out == []


def test_device_nodes_are_checked_without_hardware(tmp_path):
    """/dev/null is a character device on every host, like a camera node; a folder or a missing path is not."""
    assert cc._device_problem("/dev/null") is None
    assert "not found" in cc._device_problem(str(tmp_path / "nope"))
    assert "not a camera device" in cc._device_problem(str(tmp_path))


@pytest.mark.parametrize(
    "source,server_has,missing,hints_realsense",
    [({"device": "/dev/video0"}, "uav_camera_npu", "uav_camera_cpu", True), ({}, "uav_object_detection_npu", "uav_object_detection_cpu", False)],
    ids=["live-camera", "video"],
)
def test_a_pipeline_the_server_does_not_have_is_an_error_and_a_live_camera_gets_a_hint(source, server_has, missing, hints_realsense):
    with pytest.raises(cc.ConfigError) as info:
        plan({"id": "a", **source, "detection": {"device": "cpu"}}, pipelines={server_has})
    assert f"{missing} is not in the pipeline server's config.json" in str(info.value)
    assert ("config-pymavlink-realsense.json" in str(info.value)) is hints_realsense


def test_a_disabled_camera_needs_no_pipeline():
    assert plan({"id": "a", "detection": {"device": "cpu"}}, {"id": "b", "enabled": False}, pipelines={"uav_object_detection_cpu"})


@pytest.mark.parametrize(
    "text,expected",
    [
        ('{"config": {"pipelines": [{"name": "x"}, {"name": "y"}]}}', {"x", "y"}),
        ('{"config": {"pipelines": []}}', set()),
        ("not json", None),
        ('{"config": {}}', None),
        ('{"config": {"pipelines": [{"nom": "x"}]}}', None),
        ("[]", None),
        (None, None),
    ],
    ids=["names", "empty", "not-json", "no-pipelines", "no-name", "not-a-mapping", "missing-file"],
)
def test_pipeline_names_are_read_from_the_server_config_or_the_check_is_disabled(tmp_path, text, expected):
    f = tmp_path / "config.json"
    if text is not None:
        f.write_text(text)
    assert cc.load_pipeline_names(str(f)) == expected


# ── what the server would say ─────────────────────────────────────────────────


@EVERY_SOURCE_AND_DEVICE
def test_every_request_is_accepted_by_the_pipeline_schema(source, det, vlm):
    """The parser's output satisfies the schema of the pipeline it selects (DLSPS answers 400 otherwise); the 32-character id is the longest allowed."""
    camera = source_camera(source, det, vlm, camera_id="c" + "x" * 31, prompt="What's in view? Yes - cars, people.", max_new_tokens=4096)
    result = plan(camera)[0]
    schemas = {p["name"]: p["parameters"] for p in va.pipeline_config(SERVER_CONFIG[source])}
    assert result.pipeline in schemas, f"{result.pipeline} is not in {SERVER_CONFIG[source]}.json"
    schema = schemas[result.pipeline]
    props, params = schema["properties"], result.request["parameters"]
    assert not set(params) - set(props), f"parameters the pipeline does not declare: {sorted(set(params) - set(props))}"
    assert not set(schema.get("required", ())) - set(params), "a required parameter is missing"
    for name, value in params.items():
        spec = props[name]
        assert isinstance(value, {"string": str, "integer": int}[spec["type"]]), f"{name}={value!r} is not {spec['type']}"
        if "pattern" in spec:
            assert re.search(spec["pattern"], value), f"{name}={value!r} vs {spec['pattern']}"
        if spec["type"] == "integer":
            assert spec.get("minimum", value) <= value <= spec.get("maximum", value), f"{name}={value}"
