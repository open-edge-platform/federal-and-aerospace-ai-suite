# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""ST-01..03: required files, executable scripts, every script, YAML and JSON file parses."""
import json
import os
import subprocess

import pytest
import yaml

from lib import repo

REQUIRED = {
    "va": [
        "Makefile", "README.md", ".env.example", ".gitignore", "10040_sihsim_quadx.post",
        "docker-compose-pymavlink.yml",
        "configs/cameras-pymavlink.yaml",
        "configs/config-pymavlink.json", "configs/config-pymavlink-realsense.json",
        "configs/nginx/nginx-pymavlink.conf",
        "configs/mavlink-router/main.conf", "configs/mosquitto/mosquitto.conf",
        "scripts/camera_config.py", "scripts/mavlink_pipeline_manager.py", "scripts/mavlink_listener.py",
        "scripts/convert_video.sh", "scripts/update_device_gids.sh",
        "gvapython/telemetry-overlay-pymavlink.py",
        "benchmark/calc_stream_density.sh", "resources/requirements.txt",
        "resources/videos/uav_sample_front.avi", "resources/videos/uav_sample_bottom.avi",
        "resources/videos/uav_sample_back.avi",
        "docs/user-guide/index.md",
    ],
    "gs": [
        "Makefile", "README.md", ".env.example", ".gitignore",
        "docker-compose.yml", "docker-compose-mediamtx.yml", "docker-compose-vss.yml",
        "configs/mediamtx.yml", "scripts/resolve-ports.sh",
        "backend/Dockerfile", "backend/requirements.txt", "backend/main.py", "backend/caption_log.py",
        "backend/uav_naming.py", "backend/vss_search.py", "backend/vss_live_sync.py", "backend/vss_summary.py",
        "backend/pdf_writer.py", "backend/static/index.html", "backend/static/js/app.js",
        "backend/static/css/styles.css",
    ],
}


def _all(component, pattern):
    return repo.files(repo.COMPONENTS[component], pattern)


@pytest.mark.parametrize("component", REQUIRED)
def test_required_files_exist(component):
    base = repo.COMPONENTS[component]
    missing = [name for name in REQUIRED[component] if not (base / name).exists()]
    assert not missing, f"{component}: missing {missing}"


@pytest.mark.parametrize("component", REQUIRED)
def test_scripts_are_executable(component):
    """The Makefiles call ./scripts/x.sh directly, so a lost executable bit breaks `make`."""
    not_exec = [str(p.relative_to(repo.ROOT)) for p in _all(component, "*.sh") if not os.access(p, os.X_OK)]
    assert not not_exec, f"not executable: {not_exec}"


@pytest.mark.parametrize("component", REQUIRED)
def test_shell_scripts_parse(component):
    bad = []
    for path in _all(component, "*.sh"):
        result = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
        if result.returncode:
            bad.append(f"{path.relative_to(repo.ROOT)}: {result.stderr.strip()}")
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("component", REQUIRED)
def test_python_files_compile(component):
    bad = []
    for path in _all(component, "*.py"):
        try:
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        except SyntaxError as exc:
            bad.append(f"{path.relative_to(repo.ROOT)}:{exc.lineno}: {exc.msg}")
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("component", REQUIRED)
def test_yaml_files_parse(component):
    bad = []
    for path in _all(component, "*.y*ml"):
        if path.suffix not in (".yml", ".yaml"):
            continue
        try:
            list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
        except yaml.YAMLError as exc:
            bad.append(f"{path.relative_to(repo.ROOT)}: {str(exc).splitlines()[0]}")
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("component", REQUIRED)
def test_json_files_parse(component):
    bad = []
    for path in _all(component, "*.json"):
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            bad.append(f"{path.relative_to(repo.ROOT)}: {exc}")
    assert not bad, "\n".join(bad)


def test_components_have_docs_index():
    for component in ("va", "gs"):
        base = repo.COMPONENTS[component]
        assert (base / "README.md").is_file(), f"{component}: README.md"
