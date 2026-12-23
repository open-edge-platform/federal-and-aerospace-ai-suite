# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""ST-09..12: the DLSPS pipeline definitions are well formed, agree with the camera parser, and keep to the rc3 contract (P1, P5)."""
import itertools
import re

import pytest

from lib import repo, va

RES = "/home/pipeline-server/resources"
CONFIGS = list(va.CONFIG_FILES)
NAME = re.compile(r"^uav_(object_detection|camera)_(cpu|gpu|npu)(?:_(cpu|gpu))?$")
PLACEHOLDER = re.compile(r"\{parameters\[([A-Za-z_]+)\]\}")


def _pipelines(key):
    return va.pipeline_config(va.CONFIG_FILES[key])


def _cases():
    return [(key, p["name"]) for key in CONFIGS for p in _pipelines(key)]


CASES = _cases()
IDS = [f"{k}:{n}" for k, n in CASES]


def _get(key, name):
    return next(p for p in _pipelines(key) if p["name"] == name)


@pytest.mark.parametrize("key", CONFIGS)
def test_pipeline_names_are_unique_and_follow_the_naming_scheme(key):
    names = [p["name"] for p in _pipelines(key)]
    assert len(names) == len(set(names)), "duplicate pipeline names"
    bad = [n for n in names if not NAME.match(n)]
    assert not bad, f"names outside uav_<object_detection|camera>_<det>[_<vlm>]: {bad}"


@pytest.mark.parametrize("key,name", CASES, ids=IDS)
def test_pipeline_entry_shape(key, name):
    p = _get(key, name)
    assert p["source"] == "gstreamer"
    assert p["auto_start"] is False, "pipelines must be started by the manager, not at DLSPS startup"
    assert p["parameters"]["type"] == "object" and p["parameters"]["properties"]
    assert isinstance(p["queue_maxsize"], int) and p["queue_maxsize"] > 0


@pytest.mark.parametrize("key,name", CASES, ids=IDS)
def test_placeholders_and_parameters_agree(key, name):
    p = _get(key, name)
    used = set(PLACEHOLDER.findall(p["pipeline"]))
    declared = set(p["parameters"]["properties"])
    assert used <= declared, f"used but not declared (DLSPS would reject the pipeline): {sorted(used - declared)}"
    assert declared <= used, f"declared but never used: {sorted(declared - used)}"


@pytest.mark.parametrize("key,name", CASES, ids=IDS)
def test_every_parameter_is_validated(key, name):
    """Every string parameter has a pattern and every number a bound: the values end up in a GStreamer string."""
    weak = []
    for prop, spec in _get(key, name)["parameters"]["properties"].items():
        if spec.get("type") == "string" and "pattern" not in spec and "enum" not in spec:
            weak.append(f"{prop}: string without pattern")
        if spec.get("type") in ("integer", "number") and "minimum" not in spec:
            weak.append(f"{prop}: number without minimum")
        if "default" not in spec:
            weak.append(f"{prop}: no default")
    assert not weak, weak


@pytest.mark.parametrize("key,name", CASES, ids=IDS)
def test_devices_in_the_name_are_the_devices_in_the_pipeline(key, name):
    p = _get(key, name)
    kind, det, vlm = NAME.match(name).groups()
    gst = p["pipeline"]
    assert re.findall(r"gvadetect[^!]*?device=(\w+)", gst) == [det.upper()]
    captioners = re.findall(r"gvagenai[^!]*?device=(\w+)", gst)
    assert captioners == ([vlm.upper()] if vlm else [])


@pytest.mark.parametrize("key,name", CASES, ids=IDS)
def test_source_element_matches_the_deployment(key, name):
    gst = _get(key, name)["pipeline"]
    kind = NAME.match(name).group(1)
    if kind == "camera":
        assert gst.startswith("v4l2src ") and "{parameters[device]}" in gst
    else:
        assert gst.startswith("multifilesrc ") and f"{RES}/videos/{{parameters[video]}}" in gst


@pytest.mark.parametrize("key,name", CASES, ids=IDS)
def test_overlay_script_exists_and_matches_the_deployment(key, name):
    gst = _get(key, name)["pipeline"]
    modules = re.findall(r"module=(/home/pipeline-server/gvapython/\S+\.py)", gst)
    expected = "telemetry-overlay-pymavlink.py"
    assert f"/home/pipeline-server/gvapython/{expected}" in modules
    for module in modules:
        local = repo.VA / "gvapython" / module.rsplit("/", 1)[1]
        # mqtt_publisher/ ships inside the DLSPS image; everything else must be in this repository
        assert "/mqtt_publisher/" in module or local.is_file(), f"{module} not in uav-vision-analytics/gvapython"


@pytest.mark.parametrize("key,name", CASES, ids=IDS)
def test_metadata_is_not_written_to_a_user_path(key, name):
    """P1: DLSPS rc3 only accepts destination.metadata paths below the resources folder, so the pipelines publish
    their metadata to /dev/null and the application never sends a destination.metadata block."""
    gst = _get(key, name)["pipeline"]
    assert re.search(r"gvametapublish name=destination method=file file-path=/dev/null", gst)
    assert "{parameters[" not in re.search(r"gvametapublish[^!]*", gst).group(0), "metadata path must not be a parameter"


@pytest.mark.parametrize("key,name", [c for c in CASES if NAME.match(c[1]).group(3)], ids=[i for c, i in zip(CASES, IDS) if NAME.match(c[1]).group(3)])
def test_captioning_pipelines_publish_to_mqtt_with_the_documented_parameters(key, name):
    p = _get(key, name)
    gst = p["pipeline"]
    for needed in ("gvagenai name=captioner", "class=MQTTPublisher", "{parameters[mqtt_topic]}",
                   "max_new_tokens={parameters[captioner_max_new_tokens]}", "model-path={parameters[captioner_model_path]}",
                   "model-instance-id={parameters[captioner_instance_id]}"):
        assert needed in gst, f"missing {needed}"
    props = p["parameters"]["properties"]
    assert props["mqtt_topic"]["pattern"] == r"^uav/caption/[A-Za-z0-9_-]+$"
    assert props["captioner_model_path"]["pattern"].startswith(f"^{RES}/ov_models/")


@pytest.mark.parametrize("key,name", [c for c in CASES if NAME.match(c[1]).group(3)], ids=[i for c, i in zip(CASES, IDS) if NAME.match(c[1]).group(3)])
def test_the_caption_branch_is_throttled_so_the_vlm_keeps_up(key, name):
    """uav-manage-pipelines skill: the videorate throttle (framerate=1/5) stays unless a different cadence is wanted."""
    gst = _get(key, name)["pipeline"]
    assert "tee name=split" in gst and "videorate drop-only=true ! video/x-raw,framerate=1/5" in gst
    assert re.search(r"queue leaky=downstream max-size-buffers=2", gst), "the caption branch must drop frames, not block detection"


@pytest.mark.parametrize("key,name", CASES, ids=IDS)
def test_detection_model_must_live_below_the_models_folder(key, name):
    props = _get(key, name)["parameters"]["properties"]
    assert props["detection_model"]["pattern"].startswith(f"^{RES}/models/")
    assert props["detection_model"]["pattern"].endswith(r"\.xml$")
    assert re.match(props["detection_model"]["pattern"], props["detection_model"]["default"])


def test_no_start_request_in_the_repository_sends_a_metadata_path_outside_resources():
    """P1 for the whole repository: JSON bodies in code, scripts and guides keep destination.metadata below resources."""
    pattern = re.compile(r'"metadata"\s*:\s*\{[^{}]*?"path"\s*:\s*"([^"]+)"', re.S)
    bad = []
    for component in repo.COMPONENTS.values():
        for path in repo.files(component, "*"):
            if path.suffix not in (".md", ".py", ".sh", ".json", ".yaml", ".yml"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for match in pattern.finditer(text):
                if not match.group(1).startswith(RES + "/"):
                    line = text[:match.start()].count("\n") + 1
                    bad.append(f"{path.relative_to(repo.ROOT)}:{line}: metadata path {match.group(1)}")
    assert not bad, "DLSPS rc3 rejects these:\n  " + "\n  ".join(bad)


# ── the camera parser and the schemas must accept and reject the same values (P5) ─────────────────────────────

def _schema(key, prop, pipeline=None):
    pipelines = _pipelines(key)
    spec = next(p for p in pipelines if prop in p["parameters"]["properties"] and (pipeline is None or p["name"] == pipeline))
    return spec["parameters"]["properties"][prop]


def _accepts(pattern, value):
    return re.match(pattern, value) is not None


VALID_LABELS = ["front-CPU", "a", "A_1-b", "x" * 48]
INVALID_LABELS = ["", "has space", "semi;colon", "x" * 49, "quo\"te", "a/b"]
VIDEOS = [("uav_sample_front.avi", True), ("a.mp4", True), ("b-c_d.mkv", True), ("clip.ts", True),
          ("a.mov", False), ("dir/a.avi", False), ("a b.avi", False), ("a.avi;rm", False), (".avi", False)]
TOPICS = [("uav/caption/front", True), ("uav/caption/a_b-1", True), ("uav/caption/", False), ("uav/other/x", False),
          ("uav/caption/a b", False), ("uav/caption/" + "x" * 49, False), ("uav/caption/a/b", False)]
PROMPTS = [("Describe what you see in the scene.", True), ("What's there? Yes, here - ok.", True),
           ("bad \"quote\"", False), ("semi;colon", False), ("$(rm)", False), ("new\nline", False), ("", False)]
DEVICES = [("/dev/video0", True), ("/dev/video12", True), ("/dev/v4l/by-id/usb-Intel_RealSense-video-index0", True),
           ("/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1:1.0-video-index0", True), ("/dev/null", False),
           ("/dev/video", False), ("/dev/video1234", False), ("/dev/v4l/by-id/a b", False), ("/etc/passwd", False)]
REL_MODELS = [("yolo11s/yolo11s_openvino_model/yolo11s.xml", True), ("m.xml", True), ("a/b.bin", False),
              ("a b.xml", False), ("a;b.xml", False), ("a/b.xml.bak", False)]
VLM_FOLDERS = [("InternVL2-1B", True), ("gemma-4-E4B-it-int8-ov", True), ("a.b_c", True), ("a b", False),
               ("a;b", False), ("a$b", False)]


@pytest.mark.parametrize("prop,parser,samples", [
    ("overlay_label", "_PATH", [(v, True) for v in VALID_LABELS] + [(v, False) for v in INVALID_LABELS]),
    ("video", "_VIDEO", VIDEOS),
    ("mqtt_topic", "_TOPIC", TOPICS),
    ("captioner_prompt", "_PROMPT", PROMPTS),
    ("device", "_DEVICE", DEVICES),
], ids=["overlay_label", "video", "mqtt_topic", "captioner_prompt", "device"])
def test_schema_pattern_and_parser_pattern_agree(prop, parser, samples):
    cc = va.camera_config()
    schemas = [("pymavlink", _schema("pymavlink", prop) if prop != "device" else _schema("realsense", prop))]
    for key, spec in schemas:
        for value, expected in samples:
            schema_ok = _accepts(spec["pattern"], value)
            parser_ok = getattr(cc, parser).match(value) is not None
            assert parser_ok == expected, f"parser {parser}: {value!r} should be {expected}"
            # The parser must never produce a value the server rejects. The server may be looser than the parser:
            # it has no length limit on the MQTT topic name (the parser and the ground station stop at 48).
            if (prop, expected, len(value)) == ("mqtt_topic", False, len("uav/caption/") + 49):
                assert schema_ok and not parser_ok
                continue
            assert schema_ok == expected, f"{key} schema {prop}: {value!r} should be {expected}"


@pytest.mark.parametrize("key", CONFIGS)
def test_detection_model_rule_agrees_with_the_parser(key):
    cc = va.camera_config()
    pattern = _schema(key, "detection_model")["pattern"]
    for value, expected in REL_MODELS:
        assert _accepts(pattern, f"{RES}/models/{value}") == expected, value
        assert (cc._REL_MODEL.match(value) is not None) == expected, value


@pytest.mark.parametrize("key", CONFIGS)
def test_vlm_folder_rule_agrees_with_the_parser(key):
    cc = va.camera_config()
    pattern = _schema(key, "captioner_model_path")["pattern"]
    for value, expected in VLM_FOLDERS:
        for device in ("cpu", "gpu"):
            assert _accepts(pattern, f"{RES}/ov_models/{device}/{value}") == expected, value
        assert (cc._VLM_MODEL.match(value) is not None) == expected, value


def _bounds(model, field):
    info = model.model_fields[field]
    found = {}
    for meta in info.metadata:
        for key in ("ge", "le"):
            if hasattr(meta, key):
                found[key] = getattr(meta, key)
    return found


@pytest.mark.parametrize("prop,model,field", [
    ("camera_width", "Camera", "width"), ("camera_height", "Camera", "height"), ("camera_fps", "Camera", "fps"),
    ("captioner_max_new_tokens", "Captioning", "max_new_tokens"),
])
def test_numeric_limits_agree_with_the_parser(prop, model, field):
    cc = va.camera_config()
    bounds = _bounds(getattr(cc, model), field)
    schema = _schema("realsense" if prop.startswith("camera_") else "pymavlink", prop)
    assert schema["minimum"] == bounds["ge"]
    assert schema.get("maximum") == bounds.get("le")


# ── every pipeline the parser can ask for exists (P5) ─────────────────────────────────────────────────────────

DEVICES3 = ("cpu", "gpu", "npu")
VLMS = (None, "cpu", "gpu")


def _expected(prefix):
    return {f"{prefix}_{d}" + (f"_{v}" if v else "") for d, v in itertools.product(DEVICES3, VLMS)}


@pytest.mark.parametrize("key,prefix", [("pymavlink", "uav_object_detection"), ("realsense", "uav_camera")])
def test_every_device_combination_has_a_pipeline(key, prefix):
    have = {p["name"] for p in _pipelines(key)}
    missing = _expected(prefix) - have
    extra = {n for n in have if n.startswith(prefix)} - _expected(prefix)
    assert not missing, f"{key}: the parser can ask for {sorted(missing)}"
    assert not extra, f"{key}: pipelines the parser never selects {sorted(extra)}"


def test_standalone_config_has_the_live_camera_pipelines_the_guides_name():
    have = {p["name"] for p in _pipelines("pymavlink") if p["name"].startswith("uav_camera")}
    assert have == {"uav_camera_npu", "uav_camera_npu_gpu"}


def test_realsense_config_is_a_superset_of_the_live_camera_pipelines_of_the_standalone_config():
    standalone = {p["name"]: p for p in _pipelines("pymavlink") if p["name"].startswith("uav_camera")}
    realsense = {p["name"]: p for p in _pipelines("realsense")}
    for name, p in standalone.items():
        assert realsense[name]["pipeline"] == p["pipeline"], f"{name} differs between the two files"
        assert realsense[name]["parameters"] == p["parameters"], f"{name} parameters differ"


PATH_PROPS = ("detection_model", "captioner_model_path")


def test_model_path_patterns_do_not_let_a_request_climb_out_of_the_models_folder():
    """The camera file refuses `..`; the pipeline schema must too, as REST callers do not go through the camera file."""
    accepted = []
    for key, name in CASES:
        props = _get(key, name)["parameters"]["properties"]
        for prop in PATH_PROPS:
            if prop in props:
                pattern = props[prop]["pattern"]
                base = re.sub(r"^\^|\[A-Za-z0-9_./-\]\+.*$", "", pattern).replace("\\", "")
                if re.search(pattern, f"{base}../../../etc/x.xml"):
                    accepted.append(f"{name}.{prop}")
    assert not accepted, f"these patterns accept '..' in a model path: {accepted}"
