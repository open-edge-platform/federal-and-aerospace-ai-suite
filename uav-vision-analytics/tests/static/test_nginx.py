# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""ST-14, ST-15: nginx, mavlink-router and mosquitto files state what the guides say."""
import re

import pytest

from lib import repo

CONFS = ["nginx-pymavlink.conf"]


def _text(name):
    return (repo.VA / "configs/nginx" / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("conf", CONFS)
def test_http_redirects_to_https(conf):
    text = _text(conf)
    assert re.search(r"listen 80;\s*return 301 https://\$host\$request_uri;", text)


@pytest.mark.parametrize("conf", CONFS)
def test_tls_is_modern_and_certificates_are_the_generated_ones(conf):
    text = _text(conf)
    assert "listen 443 ssl;" in text
    assert re.search(r"ssl_protocols TLSv1\.2 TLSv1\.3;", text)
    assert "/etc/nginx/ssl/server.crt" in text and "/etc/nginx/ssl/server.key" in text
    assert "SSLv3" not in text and "TLSv1 " not in text and "TLSv1.1" not in text


@pytest.mark.parametrize("conf", CONFS)
def test_security_headers_are_sent(conf):
    text = _text(conf)
    for header in ("Strict-Transport-Security", "X-Content-Type-Options", "X-Frame-Options"):
        assert header in text, f"{conf}: {header}"


@pytest.mark.parametrize("conf", CONFS)
def test_routes_the_guides_use_exist(conf):
    text = _text(conf)
    assert re.search(r"location /metrics/ \{[^}]*proxy_pass\s+http://metrics_manager/metrics/;", text, re.S)
    assert re.search(r"location /api/v1/metrics/ \{[^}]*proxy_pass\s+http://metrics_manager/api/v1/metrics/;", text, re.S)
    assert re.search(r"location / \{[^}]*proxy_pass\s+http://dlstreamer/;", text, re.S)
    assert "proxy_buffering      off;" in text or "proxy_buffering off;" in text, "the metrics SSE stream must not be buffered"


@pytest.mark.parametrize("conf", CONFS)
def test_rtsp_passes_through_as_raw_tcp(conf):
    text = _text(conf)
    stream = text[text.index("stream {"):]
    assert re.search(r"listen 8555;\s*proxy_pass dlstreamer-pipeline-server:8555;", stream)


def test_nginx_forwards_mqtt_to_the_broker():
    assert re.search(r"listen 1883;\s*proxy_pass broker:1883;", _text("nginx-pymavlink.conf"))


def test_mosquitto_allows_the_documented_anonymous_listener():
    text = (repo.VA / "configs/mosquitto/mosquitto.conf").read_text(encoding="utf-8")
    assert "listener 1883" in text and "allow_anonymous true" in text


def test_mavlink_router_endpoints():
    text = (repo.VA / "configs/mavlink-router/main.conf").read_text(encoding="utf-8")
    assert re.search(r"\[UdpEndpoint px4\][^\[]*Port=14550", text, re.S), "PX4 side"
    assert re.search(r"\[UdpEndpoint broadcast\][^\[]*Port=14541", text, re.S), "pipeline manager side (MAVLINK_CONNECTION default)"
    manager = (repo.VA / "scripts/mavlink_pipeline_manager.py").read_text(encoding="utf-8")
    assert 'os.getenv("MAVLINK_CONNECTION", "udpin:0.0.0.0:14541")' in manager
    overlay = (repo.VA / "gvapython/telemetry-overlay-pymavlink.py").read_text(encoding="utf-8")
    assert '"udp:0.0.0.0:14541"' in overlay, "the overlay listens where the router broadcasts"


def test_px4_airframe_hook_points_at_the_router_port():
    text = (repo.VA / "10040_sihsim_quadx.post").read_text(encoding="utf-8")
    assert "mavlink start -u 14541" in text
