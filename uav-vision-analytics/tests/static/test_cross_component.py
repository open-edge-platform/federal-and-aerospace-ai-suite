# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The three components agree on names, topics, stream paths and the arm trigger."""

import re
from functools import lru_cache

import pytest

from lib import repo, va

PIPELINE_NAME = re.compile(r"^uav_(object_detection|camera)_(cpu|gpu|npu)(?:_(cpu|gpu))?$")
DEFAULT_CAMERAS = repo.VA / "configs/cameras-pymavlink.yaml"


@lru_cache(maxsize=None)
def _gs_regex(name):
    """A regular expression the ground-station backend defines as a module constant."""
    match = re.search(rf'^{name}\s*=\s*(?:re\.compile\()?r"([^"]+)"', repo.text(repo.GS / "backend/main.py"), re.M)
    assert match, f"{name} not found in backend/main.py"
    return re.compile(match.group(1))


@pytest.mark.parametrize("name", sorted(va.pipeline_names(*va.CONFIG_FILES.values())))
def test_ground_station_reads_the_devices_of_every_pipeline_from_its_name(name):
    """Otherwise the camera card shows no detection device or captions for it."""
    match = _gs_regex("_PIPELINE_NAME").match(name)
    assert match, f"GS _PIPELINE_NAME does not match {name}"
    _kind, det, vlm = PIPELINE_NAME.match(name).groups()
    assert (match.group(1), match.group(2)) == (det, vlm), "the GS reads other devices from the name than the pipeline uses"


def test_default_cameras_produce_stream_paths_and_topics_the_ground_station_accepts():
    cc = va.camera_config()
    camera_re, topic_re = _gs_regex("CAMERA_PATTERN"), _gs_regex("TOPIC_PATTERN")
    for camera in cc.load_config(str(DEFAULT_CAMERAS)).cameras:
        path = cc.stream_path(camera)
        assert path.startswith("uav-"), f"{camera.id}: stream path {path} loses the uav- prefix the GS strips for titles"
        assert camera_re.match(path), f"{camera.id}: GS CAMERA_PATTERN rejects {path}"
        assert topic_re.match(f"uav/caption/{camera.id}"), f"{camera.id}: GS TOPIC_PATTERN rejects its caption topic"


def test_ground_station_display_order_matches_the_order_of_the_default_cameras():
    order = repo.env_example(repo.GS)["VIZ_CAMERA_ORDER"].split(",")
    assert f"${{VIZ_CAMERA_ORDER:-{','.join(order)}}}" in repo.text(repo.GS / "docker-compose.yml"), "compose default differs from .env.example"
    ids = [c.id for c in va.camera_config().load_config(str(DEFAULT_CAMERAS)).cameras if c.enabled and not c.device]
    ranks = []
    for camera_id in ids:
        words = [w for w in order if w in camera_id]
        assert words, f"camera {camera_id} contains none of the ground station's order words {order}"
        ranks.append(order.index(words[0]))
    assert ranks == sorted(ranks), f"cameras {ids} are not listed in the GS display order {order}"


def test_caption_topic_length_limit_is_the_same_in_the_parser_and_the_ground_station():
    assert "{1,48}" in _gs_regex("TOPIC_PATTERN").pattern and "{1,48}" in va.camera_config()._TOPIC.pattern


def test_standalone_stack_arms_from_mavlink():
    """The SDK mode arms from MQTT (ARM_SOURCE=mqtt); the standalone stack must keep the MAVLink default."""
    assert "ARM_SOURCE" not in repo.service_environment(repo.VA / "docker-compose-pymavlink.yml", "dlstreamer-pipeline-server")
