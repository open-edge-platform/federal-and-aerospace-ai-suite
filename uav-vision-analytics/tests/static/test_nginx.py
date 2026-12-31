# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Nginx, mavlink-router, mosquitto and the PX4 airframe hook state what the guides say."""

import re

import pytest

from lib import repo

NGINX = repo.VA / "configs/nginx"
CONFS = ["nginx-pymavlink.conf"]
ROUTES = {
    "/metrics/": "http://metrics_manager/metrics/",
    "/api/v1/metrics/": "http://metrics_manager/api/v1/metrics/",
    "/": "http://dlstreamer/",
}


def test_every_nginx_configuration_is_checked():
    assert {p.name for p in NGINX.glob("*.conf") if not repo.is_skipped(p)} == set(CONFS)


@pytest.mark.parametrize("conf", CONFS)
def test_http_redirects_to_https(conf):
    assert re.search(r"listen 80;\s*return 301 https://\$host\$request_uri;", repo.text(NGINX / conf))


@pytest.mark.parametrize("conf", CONFS)
def test_tls_is_modern_and_certificates_are_the_generated_ones(conf):
    text = repo.text(NGINX / conf)
    assert "listen 443 ssl;" in text
    assert re.search(r"ssl_protocols TLSv1\.2 TLSv1\.3;", text)
    assert "/etc/nginx/ssl/server.crt" in text and "/etc/nginx/ssl/server.key" in text
    assert "SSLv3" not in text and "TLSv1 " not in text and "TLSv1.1" not in text


@pytest.mark.parametrize("header", ["Strict-Transport-Security", "X-Content-Type-Options", "X-Frame-Options"])
@pytest.mark.parametrize("conf", CONFS)
def test_security_header_is_sent(conf, header):
    assert header in repo.text(NGINX / conf)


@pytest.mark.parametrize("location,upstream", ROUTES.items())
@pytest.mark.parametrize("conf", CONFS)
def test_the_location_the_guides_use_proxies_to_its_service(conf, location, upstream):
    assert re.search(rf"location {re.escape(location)} \{{[^}}]*proxy_pass\s+{re.escape(upstream)};", repo.text(NGINX / conf), re.S)


@pytest.mark.parametrize("conf", CONFS)
def test_the_metrics_stream_is_not_buffered(conf):
    assert re.search(r"proxy_buffering\s+off;", repo.text(NGINX / conf)), "the metrics SSE stream must not be buffered"


@pytest.mark.parametrize("port,upstream", [("8555", "dlstreamer-pipeline-server:8555"), ("1883", "broker:1883")], ids=["rtsp", "mqtt"])
@pytest.mark.parametrize("conf", CONFS)
def test_rtsp_and_mqtt_pass_through_as_raw_tcp(conf, port, upstream):
    text = repo.text(NGINX / conf)
    assert re.search(rf"listen {port};\s*proxy_pass {re.escape(upstream)};", text[text.index("stream {") :])


def test_mosquitto_allows_the_documented_anonymous_listener():
    text = repo.text(repo.VA / "configs/mosquitto/mosquitto.conf")
    assert "listener 1883" in text and "allow_anonymous true" in text


def test_mavlink_router_endpoints_are_the_ports_px4_and_the_pipeline_side_use():
    text = repo.text(repo.VA / "configs/mavlink-router/main.conf")
    assert re.search(r"\[UdpEndpoint px4\][^\[]*Port=14550", text, re.S), "PX4 side"
    assert re.search(r"\[UdpEndpoint broadcast\][^\[]*Port=14541", text, re.S), "pipeline manager side (MAVLINK_CONNECTION default)"
    manager = repo.text(repo.VA / "scripts/mavlink_pipeline_manager.py")
    assert 'os.getenv("MAVLINK_CONNECTION", "udpin:0.0.0.0:14541")' in manager
    overlay = repo.text(repo.VA / "gvapython/telemetry-overlay-pymavlink.py")
    assert '"udp:0.0.0.0:14541"' in overlay, "the overlay listens where the router broadcasts"


def test_px4_airframe_hook_points_at_the_router_port():
    assert "mavlink start -u 14541" in repo.text(repo.VA / "10040_sihsim_quadx.post")
