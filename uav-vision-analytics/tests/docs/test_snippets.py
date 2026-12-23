# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""DC-03, DC-04: configuration and request examples in the guides are accepted by the code that reads them (P1, P2)."""
import json
import re

import pytest
import yaml

from lib import docs, repo, va

DOCS = docs.md_files(repo.VA, repo.GS)
RES = "/home/pipeline-server/resources"
CAMERA_KEYS = {"enabled", "video", "rtsp", "device", "width", "height", "fps", "overlay", "detection", "captioning",
               "rtsp_path", "mqtt_topic"}


def _yaml_blocks():
    found = []
    for md in DOCS:
        for fence in docs.fences(md.read_text(encoding="utf-8")):
            if fence.lang in ("yaml", "yml") and ("cameras:" in fence.body or "captioning:" in fence.body
                                                  or "detection:" in fence.body):
                found.append((md, fence))
    return found


YAML = _yaml_blocks()
YAML_IDS = [f"{docs.relative(m)}:{f.line}" for m, f in YAML]


@pytest.mark.parametrize("md,fence", YAML, ids=YAML_IDS)
def test_camera_yaml_in_guides_is_accepted_by_the_camera_parser(md, fence):
    cc = va.camera_config()
    try:
        data = yaml.safe_load(fence.body)
    except yaml.YAMLError as exc:
        pytest.fail(f"not valid YAML: {exc}")
    if isinstance(data, dict) and "cameras" in data:
        config = cc.parse_config(data)
        cc.build_plan(config, check_files=False)
    elif isinstance(data, list) and data and all(isinstance(i, dict) and "id" in i for i in data):
        config = cc.parse_config({"cameras": data})
        cc.build_plan(config, check_files=False)
    elif isinstance(data, dict) and data and set(data) <= CAMERA_KEYS:
        cc.Camera(id="doc_example", **data)
    else:
        pytest.skip("not a camera configuration")


def _requests():
    """(md, fence line, pipeline name, body) for every POST /pipelines/user_defined_pipelines/<name> -d '{...}'."""
    found = []
    decoder = json.JSONDecoder()
    for md in DOCS:
        text = md.read_text(encoding="utf-8")
        for fence in docs.fences(text):
            for chunk in re.split(r"(?=\bcurl\b)", fence.body):
                match = re.search(r"/pipelines/user_defined_pipelines/([A-Za-z0-9_]+)\b", chunk)
                if not match:
                    continue
                at = re.search(r"-d\s+'", chunk)
                if not at:
                    continue
                try:
                    body, _ = decoder.raw_decode(chunk[at.end():])
                except ValueError:
                    found.append((md, fence.line, match.group(1), None))
                    continue
                found.append((md, fence.line, match.group(1), body))
    return found


REQUESTS = _requests()
REQUEST_IDS = [f"{docs.relative(m)}:{n}" for m, n, _, _ in REQUESTS]


def _schemas_for(name, parameters):
    """The parameter schema of the config that defines `name` and every parameter the request sets."""
    candidates = []
    for key, config in va.CONFIG_FILES.items():
        for p in va.pipeline_config(config):
            if p["name"] == name:
                candidates.append((key, p["parameters"]["properties"]))
    fitting = [(k, props) for k, props in candidates if set(parameters) <= set(props)]
    return candidates, fitting


@pytest.mark.parametrize("md,line,name,body", REQUESTS, ids=REQUEST_IDS)
def test_pipeline_start_requests_in_guides_are_valid(md, line, name, body):
    assert body is not None, "the -d '...' body is not valid JSON"
    candidates, fitting = _schemas_for(name, body.get("parameters") or {})
    assert candidates, f"no pipeline named {name} in any configs/config-*.json"
    assert fitting, (f"{name} has no parameter set that includes {sorted(body.get('parameters') or {})}; it accepts "
                     f"{sorted(candidates[0][1])}")
    props = fitting[0][1]
    for param, value in (body.get("parameters") or {}).items():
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
    if metadata:                                                  # P1: rc3 validates this path
        assert metadata.get("path", "").startswith(RES + "/"), \
            f"destination.metadata.path {metadata.get('path')!r} must be below {RES}/ (DLSPS rc3)"


def test_the_guides_show_at_least_one_start_request():
    assert REQUESTS, "no pipeline start request found in the guides; the extraction broke"
