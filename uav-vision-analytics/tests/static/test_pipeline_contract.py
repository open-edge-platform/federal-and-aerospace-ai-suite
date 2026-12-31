# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The DLSPS pipeline definitions are well formed, agree with the camera parser, and keep to the pipeline server's metadata contract."""

import itertools
import re

import pytest

from lib import repo, va

RES = "/home/pipeline-server/resources"
CONFIGS = list(va.CONFIG_FILES)
NAME = re.compile(r"^uav_(object_detection|camera)_(cpu|gpu|npu)(?:_(cpu|gpu))?$")
PLACEHOLDER = re.compile(r"\{parameters\[([A-Za-z_]+)\]\}")
METADATA_PATH = re.compile(r'"metadata"\s*:\s*\{[^{}]*?"path"\s*:\s*"([^"]+)"', re.S)


# config key -> pipeline name -> pipeline entry
PIPELINES = {key: {p["name"]: p for p in va.pipeline_config(file)} for key, file in va.CONFIG_FILES.items()}
CASES = [pytest.param(key, name, id=f"{key}:{name}") for key in CONFIGS for name in PIPELINES[key]]
CAPTION_CASES = [case for case in CASES if NAME.match(case.values[1]).group(3)]


def test_every_configuration_file_is_checked():
    shipped = {p.stem for p in (repo.VA / "configs").glob("config-*.json") if not repo.is_skipped(p)}
    assert shipped == set(va.CONFIG_FILES.values()), "add the new configs/config-*.json to lib.va.CONFIG_FILES"


@pytest.mark.parametrize("key", CONFIGS)
def test_pipeline_names_are_unique_and_follow_the_naming_scheme(key):
    names = [p["name"] for p in va.pipeline_config(va.CONFIG_FILES[key])]  # the list, as PIPELINES would hide a duplicate
    assert len(names) == len(set(names)), "duplicate pipeline names"
    bad = [n for n in names if not NAME.match(n)]
    assert not bad, f"names outside uav_<object_detection|camera>_<det>[_<vlm>]: {bad}"


@pytest.mark.parametrize("key,name", CASES)
def test_pipeline_is_a_gstreamer_entry_the_manager_starts(key, name):
    p = PIPELINES[key][name]
    assert p["source"] == "gstreamer"
    assert p["auto_start"] is False, "pipelines must be started by the manager, not at DLSPS startup"
    assert p["parameters"]["type"] == "object" and p["parameters"]["properties"]
    assert isinstance(p["queue_maxsize"], int) and p["queue_maxsize"] > 0


@pytest.mark.parametrize("key,name", CASES)
def test_every_placeholder_is_a_declared_parameter_and_every_parameter_is_used(key, name):
    p = PIPELINES[key][name]
    used = set(PLACEHOLDER.findall(p["pipeline"]))
    declared = set(p["parameters"]["properties"])
    assert used <= declared, f"used but not declared (DLSPS would reject the pipeline): {sorted(used - declared)}"
    assert declared <= used, f"declared but never used: {sorted(declared - used)}"


@pytest.mark.parametrize("key,name", CASES)
def test_every_parameter_is_bounded_and_has_a_default(key, name):
    """Every string parameter has a pattern and every number a bound: the values end up in a GStreamer string."""
    weak = []
    for prop, spec in PIPELINES[key][name]["parameters"]["properties"].items():
        if spec.get("type") == "string" and "pattern" not in spec and "enum" not in spec:
            weak.append(f"{prop}: string without pattern")
        if spec.get("type") in ("integer", "number") and "minimum" not in spec:
            weak.append(f"{prop}: number without minimum")
        if "default" not in spec:
            weak.append(f"{prop}: no default")
    assert not weak, weak


@pytest.mark.parametrize("key,name", CASES)
def test_devices_in_the_name_are_the_devices_in_the_pipeline(key, name):
    _kind, det, vlm = NAME.match(name).groups()
    gst = PIPELINES[key][name]["pipeline"]
    assert re.findall(r"gvadetect[^!]*?device=(\w+)", gst) == [det.upper()]
    captioners = re.findall(r"gvagenai[^!]*?device=(\w+)", gst)
    assert captioners == ([vlm.upper()] if vlm else [])


@pytest.mark.parametrize("key,name", CASES)
def test_live_camera_pipelines_read_v4l2_and_the_others_a_video_file(key, name):
    gst = PIPELINES[key][name]["pipeline"]
    if NAME.match(name).group(1) == "camera":
        assert gst.startswith("v4l2src ") and "{parameters[device]}" in gst
    else:
        assert gst.startswith("multifilesrc ") and f"{RES}/videos/{{parameters[video]}}" in gst


@pytest.mark.parametrize("key,name", CASES)
def test_the_pipeline_draws_the_pymavlink_overlay_and_its_scripts_ship_with_the_application(key, name):
    """mqtt_publisher/ ships inside the DLSPS image; every other gvapython module must be in this repository."""
    modules = re.findall(r"module=(/home/pipeline-server/gvapython/\S+\.py)", PIPELINES[key][name]["pipeline"])
    assert "/home/pipeline-server/gvapython/telemetry-overlay-pymavlink.py" in modules
    missing = [m for m in modules if "/mqtt_publisher/" not in m and not (repo.VA / "gvapython" / m.rsplit("/", 1)[1]).is_file()]
    assert not missing, f"not in uav-vision-analytics/gvapython: {missing}"


@pytest.mark.parametrize("key,name", CASES)
def test_metadata_is_published_to_dev_null_not_to_a_parameter_path(key, name):
    """The pipeline server only accepts destination.metadata paths below the resources folder, so the pipelines publish
    their metadata to /dev/null and the application never sends a destination.metadata block."""
    gst = PIPELINES[key][name]["pipeline"]
    assert re.search(r"gvametapublish name=destination method=file file-path=/dev/null", gst)
    assert "{parameters[" not in re.search(r"gvametapublish[^!]*", gst).group(0), "metadata path must not be a parameter"


@pytest.mark.parametrize("key,name", CAPTION_CASES)
def test_captioning_pipelines_publish_to_mqtt_with_the_documented_parameters(key, name):
    p = PIPELINES[key][name]
    gst = p["pipeline"]
    for needed in (
        "gvagenai name=captioner",
        "class=MQTTPublisher",
        "{parameters[mqtt_topic]}",
        "max_new_tokens={parameters[captioner_max_new_tokens]}",
        "model-path={parameters[captioner_model_path]}",
        "model-instance-id={parameters[captioner_instance_id]}",
    ):
        assert needed in gst, f"missing {needed}"
    props = p["parameters"]["properties"]
    assert props["mqtt_topic"]["pattern"] == r"^uav/caption/[A-Za-z0-9_-]+$"
    assert props["captioner_model_path"]["pattern"].startswith(f"^{RES}/ov_models/")


@pytest.mark.parametrize("key,name", CAPTION_CASES)
def test_the_caption_branch_is_throttled_so_the_vlm_keeps_up(key, name):
    """uav-manage-pipelines skill: the videorate throttle (framerate=1/5) stays unless a different cadence is wanted."""
    gst = PIPELINES[key][name]["pipeline"]
    assert "tee name=split" in gst and "videorate drop-only=true ! video/x-raw,framerate=1/5" in gst
    assert re.search(r"queue leaky=downstream max-size-buffers=2", gst), "the caption branch must drop frames, not block detection"


@pytest.mark.parametrize("key,name", CASES)
def test_detection_model_schema_requires_an_xml_below_the_models_folder(key, name):
    props = PIPELINES[key][name]["parameters"]["properties"]
    assert props["detection_model"]["pattern"].startswith(f"^{RES}/models/")
    assert props["detection_model"]["pattern"].endswith(r"\.xml$")
    assert re.match(props["detection_model"]["pattern"], props["detection_model"]["default"])


def test_no_start_request_in_the_repository_sends_a_metadata_path_outside_resources():
    """For the whole repository: JSON bodies in code, scripts and guides keep destination.metadata below resources."""
    bad = []
    for component in repo.COMPONENTS.values():
        for path, text in repo.text_files(component):
            if path.suffix not in (".md", ".py", ".sh", ".json", ".yaml", ".yml"):
                continue
            for match in METADATA_PATH.finditer(text):
                if not match.group(1).startswith(RES + "/"):
                    line = text[: match.start()].count("\n") + 1
                    bad.append(f"{path.relative_to(repo.ROOT)}:{line}: metadata path {match.group(1)}")
    assert not bad, "The pipeline server rejects these:\n  " + "\n  ".join(bad)


# ── the camera parser and the schemas must accept and reject the same values ─────────────────────────────


def _specs(prop):
    """The distinct schemas of `prop` over every pipeline of every configuration file."""
    found = {}
    for pipelines in PIPELINES.values():
        for p in pipelines.values():
            spec = p["parameters"]["properties"].get(prop)
            if spec is not None:
                found.setdefault(repr(sorted((k, v) for k, v in spec.items() if k != "default")), spec)
    assert found, f"no pipeline declares {prop}"
    return list(found.values())


def _agree(*samples):
    """(value, parser accepts, schema accepts) for samples the parser and the schemas judge alike."""
    return [(value, ok, ok) for value, ok in samples]


# prop -> (parser regex of camera_config, schema value of a parser value, (value, parser accepts, schema accepts) samples)
AGREEMENT = {
    "overlay_label": (
        "_PATH",
        ("{}",),
        _agree(*((v, True) for v in ("front-CPU", "a", "A_1-b", "x" * 48)), *((v, False) for v in ("", "has space", "semi;colon", "x" * 49, 'quo"te', "a/b"))),
    ),
    "video": (
        "_VIDEO",
        ("{}",),
        _agree(
            ("uav_sample_front.avi", True),
            ("a.mp4", True),
            ("b-c_d.mkv", True),
            ("clip.ts", True),
            ("a.mov", False),
            ("dir/a.avi", False),
            ("a b.avi", False),
            ("a.avi;rm", False),
            (".avi", False),
        ),
    ),
    "mqtt_topic": (
        "_TOPIC",
        ("{}",),
        [
            *_agree(
                ("uav/caption/front", True),
                ("uav/caption/a_b-1", True),
                ("uav/caption/", False),
                ("uav/other/x", False),
                ("uav/caption/a b", False),
                ("uav/caption/a/b", False),
            ),
            # The server may be looser than the parser: it has no length limit on the topic (the parser and the GS stop at 48).
            ("uav/caption/" + "x" * 49, False, True),
        ],
    ),
    "captioner_prompt": (
        "_PROMPT",
        ("{}",),
        _agree(
            ("Describe what you see in the scene.", True),
            ("What's there? Yes, here - ok.", True),
            ('bad "quote"', False),
            ("semi;colon", False),
            ("$(rm)", False),
            ("new\nline", False),
            ("", False),
        ),
    ),
    "device": (
        "_DEVICE",
        ("{}",),
        _agree(
            ("/dev/video0", True),
            ("/dev/video12", True),
            ("/dev/v4l/by-id/usb-Intel_RealSense-video-index0", True),
            ("/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1:1.0-video-index0", True),
            ("/dev/null", False),
            ("/dev/video", False),
            ("/dev/video1234", False),
            ("/dev/v4l/by-id/a b", False),
            ("/etc/passwd", False),
        ),
    ),
    "detection_model": (
        "_REL_MODEL",
        (f"{RES}/models/{{}}",),
        _agree(
            ("yolo11s/yolo11s_openvino_model/yolo11s.xml", True),
            ("m.xml", True),
            ("a/b.bin", False),
            ("a b.xml", False),
            ("a;b.xml", False),
            ("a/b.xml.bak", False),
        ),
    ),
    "captioner_model_path": (
        "_VLM_MODEL",
        (f"{RES}/ov_models/cpu/{{}}", f"{RES}/ov_models/gpu/{{}}"),
        _agree(("InternVL2-1B", True), ("gemma-4-E4B-it-int8-ov", True), ("a.b_c", True), ("a b", False), ("a;b", False), ("a$b", False)),
    ),
}


@pytest.mark.parametrize("prop", AGREEMENT)
def test_the_parser_never_produces_a_value_the_pipeline_schema_rejects(prop):
    """Each sample is judged by the camera parser's regex and by every schema of the property, after the parser maps the
    value to the one it sends (a model file below the models folder, a VLM folder below ov_models/<device>)."""
    parser, templates, samples = AGREEMENT[prop]
    parser_re = getattr(va.camera_config(), parser)
    wrong = []
    for value, parser_ok, schema_ok in samples:
        if (parser_re.match(value) is not None) != parser_ok:
            wrong.append(f"parser {parser}: {value!r} should be {'accepted' if parser_ok else 'refused'}")
        for spec in _specs(prop):
            for template in templates:
                sent = template.format(value)
                if (re.match(spec["pattern"], sent) is not None) != schema_ok:
                    wrong.append(f"schema {spec['pattern']}: {sent!r} should be {'accepted' if schema_ok else 'refused'}")
    assert not wrong, "\n".join(wrong)


def _bounds(model, field):
    info = model.model_fields[field]
    found = {}
    for meta in info.metadata:
        for key in ("ge", "le"):
            if hasattr(meta, key):
                found[key] = getattr(meta, key)
    return found


@pytest.mark.parametrize(
    "prop,model,field",
    [
        ("camera_width", "Camera", "width"),
        ("camera_height", "Camera", "height"),
        ("camera_fps", "Camera", "fps"),
        ("captioner_max_new_tokens", "Captioning", "max_new_tokens"),
    ],
)
def test_numeric_schema_bounds_are_the_parser_bounds(prop, model, field):
    bounds = _bounds(getattr(va.camera_config(), model), field)
    for spec in _specs(prop):
        assert (spec["minimum"], spec.get("maximum")) == (bounds["ge"], bounds.get("le")), f"{prop}: schema and parser bounds differ"


# ── every pipeline the parser can ask for exists ─────────────────────────────────────────────────────────

DETECTION_DEVICES = ("cpu", "gpu", "npu")
VLM_DEVICES = (None, "cpu", "gpu")


def _expected(prefix):
    """Every pipeline name the camera parser can select for a detection device and an optional captioning device."""
    return {f"{prefix}_{d}" + (f"_{v}" if v else "") for d, v in itertools.product(DETECTION_DEVICES, VLM_DEVICES)}


@pytest.mark.parametrize("key,prefix", [("pymavlink", "uav_object_detection"), ("realsense", "uav_camera")])
def test_every_device_combination_has_a_pipeline(key, prefix):
    have = set(PIPELINES[key])
    missing = _expected(prefix) - have
    extra = {n for n in have if n.startswith(prefix)} - _expected(prefix)
    assert not missing, f"{key}: the parser can ask for {sorted(missing)}"
    assert not extra, f"{key}: pipelines the parser never selects {sorted(extra)}"


def test_standalone_config_has_the_live_camera_pipelines_the_guides_name():
    assert {n for n in PIPELINES["pymavlink"] if n.startswith("uav_camera")} == {"uav_camera_npu", "uav_camera_npu_gpu"}


def test_realsense_config_defines_the_standalone_live_camera_pipelines_identically():
    realsense = PIPELINES["realsense"]
    for name, p in PIPELINES["pymavlink"].items():
        if name.startswith("uav_camera"):
            assert realsense[name]["pipeline"] == p["pipeline"], f"{name} differs between the two files"
            assert realsense[name]["parameters"] == p["parameters"], f"{name} parameters differ"


TRAVERSALS = {
    "detection_model": [f"{RES}/models/../../../etc/x.xml", f"{RES}/models/a/../../x.xml", f"{RES}/models/a/..%2F/x.xml/../x.xml"],
    "captioner_model_path": [f"{RES}/ov_models/../../../etc", f"{RES}/ov_models/cpu/../../x", f"{RES}/ov_models/cpu/m/.."],
}


@pytest.mark.parametrize("prop", TRAVERSALS)
def test_model_path_patterns_do_not_let_a_request_climb_out_of_the_models_folder(prop):
    """The camera file refuses `..`; the pipeline schema must too, as REST callers do not go through the camera file."""
    accepted = [(spec["pattern"], path) for spec in _specs(prop) for path in TRAVERSALS[prop] if re.match(spec["pattern"], path)]
    assert not accepted, f"these patterns accept '..' in a model path: {accepted}"
