# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Configuration and request examples in the guides are accepted by the code that reads them."""

import json
import re

import pytest
import yaml

from lib import docs, va

DOCS = docs.md_files()
RES = "/home/pipeline-server/resources"
START_URL = re.compile(r"/pipelines/user_defined_pipelines/([A-Za-z0-9_]+)\b")
BODY = re.compile(r"(?:-d|--data(?:-raw|-binary)?)\s+'")
CAMERA_KEYS = {"enabled", "video", "rtsp", "device", "width", "height", "fps", "overlay", "detection", "captioning", "rtsp_path", "mqtt_topic"}


# YAML blocks of the guides that look like a camera file, a camera list or one camera entry.
YAML = [
    pytest.param(fence, id=f"{docs.relative(md)}:{fence.line}")
    for md in DOCS
    for fence in docs.file_fences(md)
    if fence.lang in ("yaml", "yml") and any(key in fence.body for key in ("cameras:", "captioning:", "detection:"))
]


@pytest.mark.parametrize("fence", YAML)
def test_camera_yaml_in_guides_is_accepted_by_the_camera_parser(fence):
    cc = va.camera_config()
    try:
        data = yaml.safe_load(fence.body)
    except yaml.YAMLError as exc:
        pytest.fail(f"not valid YAML: {exc}")
    if isinstance(data, list) and data and all(isinstance(i, dict) and "id" in i for i in data):
        data = {"cameras": data}
    if isinstance(data, dict) and "cameras" in data:
        cc.build_plan(cc.parse_config(data), check_files=False)
    elif isinstance(data, dict) and data and set(data) <= CAMERA_KEYS:
        cc.Camera(id="doc_example", **data)
    else:
        pytest.skip("not a camera configuration")


def _body(chunk, start):
    """The JSON body that follows `start` in a curl command, or None when it does not parse."""
    try:
        return json.JSONDecoder().raw_decode(chunk[start:])[0]
    except ValueError:
        return None


# Every POST /pipelines/user_defined_pipelines/<name> -d '{...}' of the guides, as (pipeline name, body or None).
REQUESTS = [
    pytest.param(match.group(1), _body(chunk, at.end()), id=f"{docs.relative(md)}:{fence.line}")
    for md in DOCS
    for fence in docs.file_fences(md)
    for chunk in re.split(r"(?=\bcurl\b)", fence.body)
    if (match := START_URL.search(chunk)) and (at := BODY.search(chunk))
]


def _parameter_schemas(name):
    """The parameter schemas (property -> spec) of every pipeline called `name` in the configuration files."""
    return [p["parameters"]["properties"] for config in va.CONFIG_FILES.values() for p in va.pipeline_config(config) if p["name"] == name]


@pytest.mark.parametrize("name,body", REQUESTS)
def test_pipeline_start_requests_in_guides_are_valid(name, body):
    assert body is not None, "the -d '...' body is not valid JSON"
    parameters = body.get("parameters") or {}
    candidates = _parameter_schemas(name)
    assert candidates, f"no pipeline named {name} in any configs/config-*.json"
    fitting = [props for props in candidates if set(parameters) <= set(props)]
    assert fitting, f"{name} has no parameter set that includes {sorted(parameters)}; it accepts {sorted(candidates[0])}"
    props = fitting[0]
    for param, value in parameters.items():
        spec = props[param]
        if "pattern" in spec:
            assert re.match(spec["pattern"], str(value)), f"parameters.{param}={value!r} does not match {spec['pattern']}"
        if spec.get("type") in ("integer", "number"):
            assert spec["minimum"] <= value <= spec.get("maximum", value), f"parameters.{param}={value}"
    destination = body.get("destination") or {}
    frames = destination.get("frame")
    frames = frames if isinstance(frames, list) else [frames]
    assert any(frames), "a request needs destination.frame (the RTSP output) or the pipeline has nowhere to publish"
    for frame in frames:
        assert frame.get("type") == "rtsp" and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", frame.get("path", "")), frame
    metadata = destination.get("metadata")
    if metadata:
        assert metadata.get("path", "").startswith(RES + "/"), (
            f"destination.metadata.path {metadata.get('path')!r} must be below {RES}/ (the pipeline server refuses others)"
        )


def test_the_guides_show_start_requests_and_camera_files():
    assert REQUESTS and YAML, "no pipeline start request or camera YAML found in the guides: the extraction broke"
