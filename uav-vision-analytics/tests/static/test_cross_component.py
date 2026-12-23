# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""ST-13: the three components agree on names, topics, stream paths and the arm trigger."""
import re

import pytest

from lib import repo, va

GS_MAIN = (repo.GS / "backend/main.py").read_text(encoding="utf-8")


def _gs_regex(name):
    match = re.search(rf'^{name}\s*=\s*(?:re\.compile\()?r"([^"]+)"', GS_MAIN, re.M)
    assert match, f"{name} not found in backend/main.py"
    return re.compile(match.group(1))


def _all_pipeline_names():
    return sorted({p["name"] for key in va.CONFIG_FILES.values() for p in va.pipeline_config(key)})


@pytest.mark.parametrize("name", _all_pipeline_names())
def test_ground_station_recognises_every_pipeline(name):
    """Otherwise the camera card shows no detection device or captions for it."""
    match = _gs_regex("_PIPELINE_NAME").match(name)
    assert match, f"GS _PIPELINE_NAME does not match {name}"
    kind, det, vlm = re.match(r"^uav_(object_detection|camera)_(cpu|gpu|npu)(?:_(cpu|gpu))?$", name).groups()
    assert match.group(1) == det and match.group(2) == vlm


@pytest.mark.parametrize("file", ["cameras-pymavlink.yaml"])
def test_default_cameras_produce_names_the_ground_station_accepts(file):
    cc = va.camera_config()
    config = cc.load_config(str(repo.VA / "configs" / file))
    camera_re, topic_re = _gs_regex("CAMERA_PATTERN"), _gs_regex("TOPIC_PATTERN")
    for camera in config.cameras:
        path = cc.stream_path(camera)
        assert path.startswith("uav-"), f"{camera.id}: stream path {path} loses the uav- prefix the GS strips for titles"
        assert camera_re.match(path), f"{camera.id}: GS CAMERA_PATTERN rejects {path}"
        assert topic_re.match(f"uav/caption/{camera.id}"), f"{camera.id}: GS TOPIC_PATTERN rejects its caption topic"


def test_default_camera_order_of_the_ground_station_matches_the_default_cameras():
    cc = va.camera_config()
    env = repo.env_keys(repo.GS / ".env.example")["VIZ_CAMERA_ORDER"].split(",")
    compose = (repo.GS / "docker-compose.yml").read_text(encoding="utf-8")
    assert f"${{VIZ_CAMERA_ORDER:-{','.join(env)}}}" in compose, "compose default differs from .env.example"
    ids = [c.id for c in cc.load_config(str(repo.VA / "configs/cameras-pymavlink.yaml")).cameras if c.enabled and not c.device]
    ranks = []
    for camera_id in ids:
        words = [w for w in env if w in camera_id]
        assert words, f"camera {camera_id} contains none of the ground station's order words {env}"
        ranks.append(env.index(words[0]))
    assert ranks == sorted(ranks), f"cameras {ids} are not listed in the GS display order {env}"


def test_caption_topic_length_limits_agree():
    cc = va.camera_config()
    gs = _gs_regex("TOPIC_PATTERN").pattern
    assert "{1,48}" in gs and "{1,48}" in cc._TOPIC.pattern


def test_standalone_arms_from_mavlink_and_listens_where_the_router_broadcasts():
    compose = repo.load_yaml(repo.VA / "docker-compose-pymavlink.yml")["services"]["dlstreamer-pipeline-server"]
    assert not any(str(e).startswith("ARM_SOURCE=") for e in compose["environment"]), "standalone arms from MAVLink"
    manager = (repo.VA / "scripts/mavlink_pipeline_manager.py").read_text(encoding="utf-8")
    assert 'os.getenv("MAVLINK_CONNECTION", "udpin:0.0.0.0:14541")' in manager
