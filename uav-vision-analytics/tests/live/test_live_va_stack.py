# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The deployed Vision Analytics stack: containers, nginx, exposed ports, registered pipelines, MQTT."""

import re
import socket
import ssl
import uuid

import pytest
import requests

from lib import repo, stack, va

pytestmark = pytest.mark.needs_docker
CONTAINERS = [f"uav-va-{n}" for n in ("broker", "px4", "mavlink-router", "dlstreamer-pipeline-server", "metrics-manager", "nginx")]


@pytest.mark.parametrize("name", CONTAINERS)
def test_container_is_running(name):
    running, health = stack.container_state(name)
    assert running, f"{name} is not running (make pymav-up)"
    assert health in (None, "healthy"), f"{name} is {health}"


def test_no_container_restarted_in_a_loop():
    for name in CONTAINERS:
        result = stack.docker("inspect", "-f", "{{.RestartCount}}", name)
        if result.returncode == 0:
            assert int(result.stdout.strip() or 0) < 5, f"{name} restarted {result.stdout.strip()} times"


def test_http_is_redirected_to_https(host_ip):
    reply = requests.get(f"http://{host_ip}/pipelines/status", allow_redirects=False, timeout=10, proxies={"http": None, "https": None})
    assert reply.status_code == 301
    assert reply.headers["Location"] == f"https://{host_ip}/pipelines/status"


def test_https_answers_with_the_security_headers(dlsps):
    headers = dlsps.get("/pipelines/status").headers
    assert headers["Strict-Transport-Security"].startswith("max-age=")
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "SAMEORIGIN"


def _handshake(host, version):
    """The TLS version nginx agrees to when the client offers only `version`."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    context.set_ciphers("ALL:@SECLEVEL=0")  # let the client offer old protocols, so a refusal is the server's
    context.minimum_version = context.maximum_version = version
    with socket.create_connection((host, 443), timeout=8) as raw, context.wrap_socket(raw) as tls:
        return tls.version()


@pytest.mark.parametrize("version,name", [(ssl.TLSVersion.TLSv1_2, "TLSv1.2"), (ssl.TLSVersion.TLSv1_3, "TLSv1.3")])
def test_tls_1_2_and_1_3_are_served(host_ip, version, name):
    assert _handshake(host_ip, version) == name


@pytest.mark.filterwarnings("ignore:ssl.TLSVersion.TLSv1:DeprecationWarning")  # offering the old versions is the point of the test
@pytest.mark.parametrize("version", [ssl.TLSVersion.TLSv1, ssl.TLSVersion.TLSv1_1])
def test_tls_before_1_2_is_refused_by_the_server(host_ip, version):
    try:
        agreed = _handshake(host_ip, version)
    except ssl.SSLError as exc:
        if exc.reason == "NO_PROTOCOLS_AVAILABLE":
            pytest.skip(f"this client's OpenSSL cannot offer {version.name}, so the server's answer cannot be tested")
        return
    except OSError:
        return  # the server closed the connection
    pytest.fail(f"nginx accepted {agreed}")


@pytest.mark.parametrize("port,what", [(80, "HTTP redirect"), (443, "REST"), (8555, "RTSP"), (1883, "MQTT")])
def test_the_ports_nginx_publishes_are_open(host_ip, port, what):
    assert stack.tcp_open(host_ip, port), f"{what} port {port} is closed on {host_ip}"


@pytest.mark.parametrize("name", ["uav-va-dlstreamer-pipeline-server", "uav-va-broker", "uav-va-px4", "uav-va-metrics-manager"])
def test_the_container_publishes_no_port_to_the_host(name):
    result = stack.docker("port", name)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "", f"{name} publishes {result.stdout.strip()}"


def test_only_the_expected_ports_are_published_by_the_stack():
    published = {}
    for name in CONTAINERS:
        out = stack.docker("port", name).stdout
        published[name] = sorted(set(re.findall(r"^(\d+/(?:tcp|udp))", out, re.M)))
    assert published["uav-va-nginx"] == ["1883/tcp", "443/tcp", "80/tcp", "8555/tcp"]
    assert published["uav-va-mavlink-router"] == ["14551/udp"]
    assert all(not v for k, v in published.items() if k not in ("uav-va-nginx", "uav-va-mavlink-router"))


@pytest.mark.parametrize("port", [80, 443, 8555, 1883])
def test_nginx_publishes_on_the_configured_host_address_only(host_ip, port):
    bindings = stack.docker("port", "uav-va-nginx", str(port)).stdout.split()
    assert bindings, f"port {port} is not published"
    assert all(b == f"{host_ip}:{port}" for b in bindings), f"port {port} is published on {bindings}, expected only {host_ip}"


def test_registered_pipelines_are_the_ones_of_the_config_file(dlsps):
    expected = va.pipeline_names("config-pymavlink")
    registered = dlsps.pipeline_names()
    assert registered == expected, {"missing": sorted(expected - registered), "unexpected": sorted(registered - expected)}


def test_registered_pipeline_parameters_are_the_ones_of_the_config_file(dlsps):
    expected = va.pipeline_properties("config-pymavlink")
    got = {(p.get("version") or p["name"]): p.get("parameters", {}).get("properties") for p in dlsps.pipelines()}
    differing = sorted(n for n in expected if got.get(n) != expected[n])
    assert not differing, differing


def test_the_pipeline_listing_is_json_and_nginx_does_not_cache_it(dlsps):
    reply = dlsps.get("/pipelines")
    assert reply.headers["Content-Type"].startswith("application/json")
    assert "max-age" not in reply.headers.get("Cache-Control", "")


def test_an_unknown_url_is_not_a_5xx(dlsps):
    assert dlsps.get("/no-such-page").status_code in (404, 405)


def test_the_pipeline_server_port_is_reachable_only_through_nginx(host_ip):
    """manage-pipelines guide: port 8081 is not published to the host."""
    assert not stack.tcp_open(host_ip, 8081)


def test_the_models_and_videos_the_config_needs_are_in_the_container(dlsps):
    result = stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", "ls /home/pipeline-server/resources/videos /home/pipeline-server/resources/models")
    assert result.returncode == 0, result.stderr
    assert "uav_sample_front.avi" in result.stdout and "yolo11s" in result.stdout


def test_the_cameras_file_is_mounted_as_a_folder_so_edits_are_seen(dlsps):
    result = stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", "ls /home/pipeline-server/configs/cameras-pymavlink.yaml")
    assert result.returncode == 0, result.stderr


# ── MQTT through nginx ────────────────────────────────────────────────────────


def test_mqtt_round_trip_through_nginx(host_ip):
    import paho.mqtt.client as mqtt

    topic = f"uav/test/{uuid.uuid4().hex[:8]}"
    got = {}

    def on_connect(client, userdata, flags, rc, props=None):
        client.subscribe(topic)

    def on_subscribe(client, userdata, mid, rcs, props=None):
        client.publish(topic, "ping")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect, client.on_subscribe = on_connect, on_subscribe
    client.on_message = lambda c, u, m: got.setdefault("payload", m.payload)
    client.connect(host_ip, 1883, 30)
    client.loop_start()
    try:
        assert stack.wait_for(lambda: got.get("payload"), 15, 0.2) == b"ping"
    finally:
        client.loop_stop()
        client.disconnect()


def test_an_unknown_rtsp_path_is_not_served(host_ip):
    if not stack.have("ffprobe"):
        pytest.skip("ffprobe is not installed")
    assert stack.rtsp_probe(f"rtsp://{host_ip}:8555/uav-test-does-not-exist", timeout=6) is None


def _running_image(container: str) -> str:
    return stack.docker("inspect", "-f", "{{.Config.Image}}", container).stdout.strip()


def test_the_pipeline_server_runs_the_image_of_the_checkout():
    """The stack runs the DLSPS tag of .env.example: a .env written before a tag change would test the old image."""
    shipped = repo.env_example(repo.VA)["DLSTREAMER_PIPELINE_SERVER_IMAGE"]
    running = _running_image(stack.DLSPS_CONTAINER)
    assert running == f"{shipped}-pymavlink", f"runs {running}, the checkout ships {shipped}: set DLSTREAMER_PIPELINE_SERVER_IMAGE in .env and make pymav-up"
