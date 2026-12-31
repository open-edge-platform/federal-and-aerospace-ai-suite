# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Image tags and ports are the same in every file that states them."""

import re
from functools import lru_cache

import pytest

from lib import docs, repo

TAG = r"(\d{4}\.\d+\.\d+(?:-[A-Za-z0-9][\w.-]*)?)(?![\w.*-])"
DLSPS_TAG = re.compile(r"dlstreamer-pipeline-server:" + TAG)
METRICS_TAG = re.compile(r"intel/metrics-manager:" + TAG)
VSS_IMAGE_TAG = re.compile(r"(?:pipeline-manager|video-search|multimodal-dataprep|multimodal-embedding-serving|vector-retriever-vdms):" + TAG)
TEXT_SUFFIXES = {".md", ".py", ".sh", ".yml", ".yaml", ".json", ".conf", ".mk", ".txt", ".env", ".example", ""}


@lru_cache(maxsize=1)
def _corpus():
    """(path, line number, line) of every text line of the UAV application and the ground station (no models, caches or binaries)."""
    return [
        (path, n, line)
        for component in repo.COMPONENTS.values()
        for path, content in repo.text_files(component)
        if path.suffix.lower() in TEXT_SUFFIXES
        for n, line in enumerate(content.splitlines(), 1)
    ]


def _found(regex):
    return [(path, n, m.group(1), line) for path, n, line in _corpus() for m in regex.finditer(line)]


def _where(items):
    return "\n".join(f"  {docs.relative(p)}:{n}: {value}" for p, n, value, _ in items)


# ── image tags ────────────────────────────────────────────────────────────────


def _dlsps_tag():
    return repo.env_example(repo.VA)["DLSTREAMER_PIPELINE_SERVER_IMAGE"].rsplit(":", 1)[1]


def _vss_tag():
    return repo.env_example(repo.GS)["VSS_TAG"]


def test_dlsps_tag_is_the_same_everywhere():
    """Compose, .env.example, scripts and guides all name the DLSPS tag of .env.example (or its -pymavlink variant)."""
    tag = _dlsps_tag()
    seen = _found(DLSPS_TAG)
    assert any(p.name == ".env.example" for p, *_ in seen), "the DLSPS tag search no longer finds .env.example"
    wrong = [item for item in seen if item[2].removesuffix("-pymavlink") != tag]
    assert not wrong, f".env.example says {tag}, but:\n{_where(wrong)}"


DLSPS_TAG_FORMAT = re.compile(r"\d{4}\.\d+\.\d+(?P<weekly>-\d{8}-weekly)?-ubuntu24(?P<rc>-rc\d+)?")


def test_dlsps_tag_is_an_ubuntu24_release_release_candidate_or_weekly_build():
    """Any DLSPS build may be tested: the suite runs against the tag of .env.example, whatever its release line."""
    tag = _dlsps_tag()
    assert DLSPS_TAG_FORMAT.fullmatch(tag), f"unexpected DLSPS tag format {tag}"


def test_metrics_manager_tag_is_the_same_everywhere():
    seen = _found(METRICS_TAG)
    tags = {v for _, _, v, _ in seen}
    assert len(tags) == 1, f"several metrics-manager tags:\n{_where(seen)}"


def test_vss_tag_default_of_the_compose_file_matches_env_example():
    defaults = set(re.findall(r"\$\{VSS_TAG:-([^}]+)\}", repo.text(repo.GS / "docker-compose-vss.yml")))
    assert defaults == {_vss_tag()}, f"compose default {defaults} != .env.example {_vss_tag()}"


def test_vss_image_tags_everywhere_match_env_example():
    tag = _vss_tag()
    seen = _found(VSS_IMAGE_TAG)
    wrong = [item for item in seen if item[2] != tag]
    assert not wrong, f"VSS_TAG is {tag}, but:\n{_where(wrong)}"


RELEASE_TAG = re.compile(r"\d{4}\.\d+\.\d+(?:-rc\d+)?")


def _other_intel_tags() -> dict:
    return {"vss": {_vss_tag()}, "metrics-manager": {v for _, _, v, _ in _found(METRICS_TAG)}}


@pytest.mark.parametrize("image", ["vss", "metrics-manager"])
def test_the_other_intel_images_are_pinned_to_a_release_or_release_candidate(image):
    """DLSPS follows its weekly builds between quarterly releases; VSS and metrics-manager use a release or its rc.

    Each is updated on its own: VSS may move to a new release while metrics-manager stays on the old one.
    """
    tags = _other_intel_tags()[image]
    assert tags and all(RELEASE_TAG.fullmatch(t) for t in tags), f"{image}: {sorted(tags)} (expected YYYY.N.N or YYYY.N.N-rcN)"


# ── ports ─────────────────────────────────────────────────────────────────────

VA_COMPOSE = repo.VA / "docker-compose-pymavlink.yml"
# The ground station's address variables -> (port nginx publishes on the UAV host, name the backend reads).
GS_REMOTE_PORTS = {
    "VIZ_REMOTE_HTTPS_PORT": ("443", "REMOTE_HTTPS_PORT"),
    "VIZ_REMOTE_MQTT_PORT": ("1883", "REMOTE_MQTT_PORT"),
    "VIZ_REMOTE_RTSP_PORT": ("8555", "REMOTE_RTSP_PORT"),
}


def _va_published():
    """service -> {(host port, container port, protocol)} the VA stack publishes with the settings of .env.example."""
    published = {}
    for svc, _ip, host_port, container_port, proto in repo.published_ports(VA_COMPOSE, repo.env_example(repo.VA)):
        published.setdefault(svc, set()).add((host_port, container_port, proto))
    return published


def test_only_nginx_and_the_mavlink_router_publish_ports_of_the_va_stack():
    assert _va_published() == {
        "nginx": {("80", "80", "tcp"), ("443", "443", "tcp"), ("8555", "8555", "tcp"), ("1883", "1883", "tcp")},
        "mavlink-router": {("14551", "14551", "udp")},
    }


def test_mavlink_router_has_the_qgroundcontrol_endpoint_it_publishes():
    router = repo.text(repo.VA / "configs/mavlink-router/main.conf")
    assert re.search(r"\[UdpEndpoint qgc\][^\[]*Port=14551", router, re.S), "mavlink-router has no qgc endpoint on 14551"


@pytest.mark.parametrize("var", GS_REMOTE_PORTS)
def test_ground_station_defaults_point_at_the_ports_nginx_publishes(var):
    """The GS reaches the UAV host on 443 (REST), 1883 (MQTT) and 8555 (RTSP) in .env.example, compose and code."""
    port, code_name = GS_REMOTE_PORTS[var]
    assert port in {host for host, _container, _proto in _va_published()["nginx"]}
    assert repo.env_example(repo.GS)[var] == port, ".env.example"
    assert f"${{{var}:-{port}}}" in repo.text(repo.GS / "docker-compose.yml"), "docker-compose.yml default"
    assert re.search(rf'os\.environ\.get\("{code_name}", "{port}"\)', repo.text(repo.GS / "backend/main.py")), f"backend default of {code_name}"


def test_nginx_upstreams_match_the_pipeline_server_ports():
    env = repo.service_environment(VA_COMPOSE, "dlstreamer-pipeline-server")
    nginx = repo.text(repo.VA / "configs/nginx/nginx-pymavlink.conf")
    assert f"server dlstreamer-pipeline-server:{env['REST_SERVER_PORT']};" in nginx, "REST upstream"
    assert f"proxy_pass dlstreamer-pipeline-server:{env['RTSP_PORT']};" in nginx, "RTSP passthrough"


def test_mqtt_broker_the_pipelines_publish_to_is_the_one_nginx_forwards():
    env = repo.service_environment(VA_COMPOSE, "dlstreamer-pipeline-server")
    nginx = repo.text(repo.VA / "configs/nginx/nginx-pymavlink.conf")
    assert env["MQTT_HOST"] in repo.compose_services(VA_COMPOSE) and f"proxy_pass {env['MQTT_HOST']}:{env['MQTT_PORT']};" in nginx
    assert "listener " + env["MQTT_PORT"] in repo.text(repo.VA / "configs/mosquitto/mosquitto.conf")
