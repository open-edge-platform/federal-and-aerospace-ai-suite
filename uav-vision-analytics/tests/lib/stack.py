# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Helpers for tests against a running stack: REST (always without the corporate proxy), RTSP, MQTT, Docker."""

import json
import os
import re
import shutil
import subprocess
import time

import requests
import urllib3

from . import repo

urllib3.disable_warnings()

TEST_PATH_PREFIX = "uav-test-"
RESOURCES = "/home/pipeline-server/resources"
LOG_DIR = f"{RESOURCES}/logs"  # the one folder the pipeline server may write (created by make pymav-up / uavsdk-up)
DLSPS_CONTAINER = "uav-va-dlstreamer-pipeline-server"


def run(*cmd, timeout=60, check=False):
    return subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, check=check)


def have(tool: str) -> bool:
    return shutil.which(tool) is not None


def docker(*args, timeout=60):
    return run("docker", *args, timeout=timeout)


def container_state(name: str):
    """(running, health) of a container; (False, None) when it does not exist."""
    if not have("docker"):
        return False, None
    result = docker("inspect", "-f", "{{.State.Running}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}", name)
    if result.returncode != 0:
        return False, None
    running, _, health = result.stdout.strip().partition("|")
    return running == "true", health or None


def docker_exec(container: str, *cmd, timeout=60, env=None):
    args = ["exec"]
    for key, value in (env or {}).items():
        args += ["-e", f"{key}={value}"]
    return docker(*args, container, *cmd, timeout=timeout)


def detect_host_ip() -> str:
    """HOST_IP of the deployed VA stack: the environment, then its .env, then where nginx is published."""
    if os.environ.get("HOST_IP"):
        return os.environ["HOST_IP"]
    env_file = repo.VA / ".env"
    if env_file.is_file():
        value = repo.env_keys(env_file).get("HOST_IP")
        if value:
            return value
    if have("docker"):
        result = docker("port", "uav-va-nginx", "443")
        match = re.match(r"^([0-9.]+):443", result.stdout.strip()) if result.returncode == 0 else None
        if match and match.group(1) != "0.0.0.0":
            return match.group(1)
    return "127.0.0.1"


def wait_for(predicate, timeout: float, interval: float = 1.0):
    """Value of predicate() as soon as it is truthy, else None after timeout."""
    deadline = time.time() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.time() >= deadline:
            return None
        time.sleep(interval)


class Dlsps:
    """REST client of the DL Streamer Pipeline Server through nginx (HTTPS with a self-signed certificate)."""

    def __init__(self, host: str, port: int = 443):
        self.host = host
        self.base = f"https://{host}" + ("" if port == 443 else f":{port}")
        self.http = requests.Session()
        self.http.trust_env = False  # a proxy answers 504 for these addresses
        self.http.verify = False

    def get(self, path, timeout=30, **kw):
        return self.http.get(self.base + path, timeout=timeout, **kw)

    def post(self, path, body, timeout=300, **kw):
        return self.http.post(self.base + path, json=body, timeout=timeout, **kw)

    def delete(self, path, timeout=30):
        return self.http.delete(self.base + path, timeout=timeout)

    def healthy(self, timeout=10) -> bool:
        try:
            return self.get("/pipelines/status", timeout=timeout).status_code == 200
        except requests.RequestException:
            return False

    def pipelines(self) -> list:
        return self.get("/pipelines").json()

    def pipeline_names(self) -> set:
        return {p.get("version") or p.get("name") for p in self.pipelines()}

    def status(self) -> list:
        return self.get("/pipelines/status").json()

    def instance(self, instance_id: str) -> dict:
        return self.get(f"/pipelines/{instance_id}").json()

    def state(self, instance_id: str) -> dict:
        resp = self.get(f"/pipelines/{instance_id}/status")
        return resp.json() if resp.status_code == 200 else {}

    def start(self, pipeline: str, body: dict, timeout=300):
        return self.post(f"/pipelines/user_defined_pipelines/{pipeline}", body, timeout=timeout)

    def stop(self, instance_id: str):
        try:
            return self.delete(f"/pipelines/{instance_id}")
        except requests.RequestException:
            return None

    def wait_state(self, instance_id: str, states, timeout=180):
        def reached():
            state = self.state(instance_id)
            return state if state.get("state") in states else None

        return wait_for(reached, timeout)

    def wait_running(self, instance_id: str, timeout=180):
        """The status dict once RUNNING; None on timeout or when the pipeline ended."""
        end = time.time() + timeout
        while time.time() < end:
            state = self.state(instance_id)
            if state.get("state") == "RUNNING":
                return state
            if state.get("state") in ("ERROR", "ABORTED", "COMPLETED"):
                return None
            time.sleep(1)
        return None

    def stop_test_pipelines(self):
        """Delete every pipeline a test started (stream path starts with uav-test-)."""
        for inst in self.status():
            if inst.get("state") not in ("RUNNING", "QUEUED"):
                continue
            try:
                frame = (self.instance(inst["id"]).get("request") or {}).get("destination", {}).get("frame") or {}
            except (requests.RequestException, ValueError):
                continue
            frames = frame if isinstance(frame, list) else [frame]
            if any(str(f.get("path", "")).startswith(TEST_PATH_PREFIX) for f in frames):
                self.stop(inst["id"])


def pipeline_body(*, path: str, video="uav_sample_front.avi", extra=None, destination_extra=None, frame_extra=None) -> dict:
    """A start request for the file-source pipelines, in the shape the pipeline manager sends."""
    frame = {"type": "rtsp", "path": path, "encoding": "h264", **(frame_extra or {})}
    body = {"destination": {"frame": frame, **(destination_extra or {})}, "parameters": {"video": video, **(extra or {})}}
    return body


def _ffprobe_video(url: str, timeout: float) -> tuple[dict | None, str]:
    """({'codec_name', 'width', 'height'} of the first video stream or None, ffprobe's error text)."""
    if not have("ffprobe"):
        return None, "ffprobe is not installed"
    cmd = ["ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height", "-of", "json"]
    try:
        result = subprocess.run([*cmd, "-timeout", str(int(timeout * 1_000_000)), url], capture_output=True, text=True, timeout=timeout + 5, check=False)
    except subprocess.TimeoutExpired:
        return None, f"no answer within {timeout} s"
    if result.returncode != 0:
        return None, result.stderr.strip() or f"exit code {result.returncode}"
    streams = json.loads(result.stdout or "{}").get("streams") or []
    return (streams[0], "") if streams else (None, "no video stream")


def rtsp_probe(url: str, timeout=15) -> dict | None:
    """{'codec_name', 'width', 'height'} of the first video stream, or None."""
    return _ffprobe_video(url, timeout)[0]


def wait_for_stream(url: str, timeout: float = 40) -> dict:
    """The first video stream of `url` once it is served; fails with ffprobe's last error otherwise."""
    deadline, error = time.monotonic() + timeout, ""
    while time.monotonic() < deadline:
        video, error = _ffprobe_video(url, 8)
        if video:
            return video
        time.sleep(1)
    raise AssertionError(f"no video at {url} within {timeout} s; ffprobe: {error}")


def mqtt_first_message(host: str, topic: str, timeout=60, port=1883):
    """(topic, payload bytes) of the first message on topic, or None."""
    import paho.mqtt.client as mqtt

    box = {}
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = lambda c, u, f, rc, p=None: c.subscribe(topic)
    client.on_message = lambda c, u, msg: box.setdefault("msg", (msg.topic, msg.payload))
    try:
        client.connect(host, port, keepalive=30)
    except OSError:
        return None
    client.loop_start()
    try:
        return wait_for(lambda: box.get("msg"), timeout, 0.5)
    finally:
        client.loop_stop()
        client.disconnect()


def tcp_open(host: str, port: int, timeout=3) -> bool:
    import socket

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
