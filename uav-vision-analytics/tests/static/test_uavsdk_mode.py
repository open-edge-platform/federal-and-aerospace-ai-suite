# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The UAV Mission Compute SDK (MAVSDK) mode: its pipelines read an RTSP stream on CPU, GPU or NPU.

The CPU pipelines must differ from the GPU and NPU ones only by the device (and its tuning), so a CPU-only fault
cannot hide in the file.
"""

import re

import pytest

from lib import repo, va

PIPELINES = {p["name"]: p for p in va.pipeline_config("config-uavsdk")}
DEVICES = ("cpu", "gpu", "npu")
VLMS = ("", "_cpu", "_gpu")
NAMES = [f"uav_object_detection_{d}{v}" for d in DEVICES for v in VLMS]
COMPOSE = repo.VA / "docker-compose-uavsdk.yml"
RTSP_URLS = {
    "rtsp://host.docker.internal:8554/uav-1/nadir": True,
    "rtsp://10.1.2.3/uav-2/rear": True,
    "rtsp://sdk.local:8554/a/b_c-d": True,
    "http://host/x": False,
    "rtsp://host/x y": False,
    "rtsp://host/x;rm": False,
    "rtsp://host:8554/": False,
    "rtsp://$(id)/x": False,
    "rtsp://host/x!y": False,
    "file:///etc/passwd": False,
    "": False,
}


def _normalised(name):
    """The pipeline text with the detection device, its tuning and the captioning device blanked."""
    text = PIPELINES[name]["pipeline"]
    text = re.sub(r"gvadetect device=\w+", "gvadetect device=X", text)
    text = re.sub(r" nireq=\d+| ie-config=\"[A-Z_]+=\d+\"", "", text)
    return re.sub(r"gvagenai device=\w+", "gvagenai device=Y", text)


def test_every_device_and_caption_combination_exists():
    assert set(NAMES) == set(PIPELINES)


@pytest.mark.parametrize("name", NAMES)
def test_the_pipeline_reads_rtsp_and_draws_the_sdk_overlay(name):
    text = PIPELINES[name]["pipeline"]
    assert text.startswith("rtspsrc location={parameters[rtsp_url]}")
    assert "multifilesrc" not in text and "v4l2src" not in text
    assert "telemetry-overlay-uavsdk.py" in text and "telemetry-overlay-pymavlink.py" not in text


@pytest.mark.parametrize("name", NAMES)
def test_the_detection_device_in_the_name_is_the_one_in_the_pipeline(name):
    device = name.split("_")[3]
    assert f"gvadetect device={device.upper()} " in PIPELINES[name]["pipeline"]


@pytest.mark.parametrize("vlm", VLMS)
def test_cpu_gpu_and_npu_pipelines_differ_only_by_device_and_tuning(vlm):
    cpu, gpu, npu = (_normalised(f"uav_object_detection_{d}{vlm}") for d in DEVICES)
    assert cpu == gpu == npu


@pytest.mark.parametrize("name", NAMES)
def test_rtsp_url_accepts_the_stream_the_sdk_publishes_and_refuses_injection(name):
    pattern = re.compile(PIPELINES[name]["parameters"]["properties"]["rtsp_url"]["pattern"])
    wrong = [url for url, ok in RTSP_URLS.items() if bool(pattern.fullmatch(url)) != ok]
    assert not wrong, f"judged wrongly: {wrong}"


@pytest.mark.parametrize("name", NAMES)
def test_every_parameter_the_pipeline_text_uses_is_declared(name):
    used = set(re.findall(r"\{parameters\[(\w+)\]\}", PIPELINES[name]["pipeline"]))
    declared = set(PIPELINES[name]["parameters"]["properties"])
    assert used <= declared, used - declared


@pytest.mark.parametrize("name", NAMES)
def test_the_default_rtsp_url_matches_its_own_pattern_and_the_overlay_label_names_the_mode(name):
    props = PIPELINES[name]["parameters"]["properties"]
    assert re.fullmatch(props["rtsp_url"]["pattern"], props["rtsp_url"]["default"])
    assert props["overlay_label"]["default"].startswith("UAVSDK")


def test_the_compose_arms_the_manager_from_mqtt_and_reads_the_sdk_cameras_file():
    env = repo.service_environment(COMPOSE, "dlstreamer-pipeline-server")
    assert env["ARM_SOURCE"] == "mqtt"
    assert env["CAMERAS_CONFIG"].endswith("configs/cameras-uavsdk.yaml")
    assert env["MQTT_HOST"] == "host.docker.internal"


@pytest.mark.parametrize("key", ["no_proxy", "NO_PROXY"])
def test_the_compose_keeps_the_sdk_hosts_out_of_the_proxy(key):
    """A pipeline with an RTSP source crashes the pipeline server when its host is sent through a proxy."""
    value = repo.service_environment(COMPOSE, "dlstreamer-pipeline-server")[key]
    assert "host.docker.internal" in value and "${HOST_IP" in value


def test_the_compose_mounts_the_sdk_config_and_overlay_and_resolves_the_sdk_host():
    service = repo.compose_services(COMPOSE)["dlstreamer-pipeline-server"]
    volumes = " ".join(service["volumes"])
    assert "config-uavsdk.json:/home/pipeline-server/config.json" in volumes
    assert "telemetry-overlay-uavsdk.py:/home/pipeline-server/gvapython/telemetry-overlay-uavsdk.py" in volumes
    assert "host.docker.internal:host-gateway" in service["extra_hosts"]


def test_the_sdk_cameras_file_covers_the_three_documented_cameras_with_one_stream_each():
    cameras = repo.load_yaml(repo.VA / "configs/cameras-uavsdk.yaml")["cameras"]
    assert [c["id"] for c in cameras] == ["nadir_camera", "forward_camera", "rear_camera"]
    assert [c["rtsp"].rsplit("/", 1)[1] for c in cameras] == ["nadir", "forward", "rear"]
    assert all("{uav_id}" in c["rtsp"] for c in cameras)
