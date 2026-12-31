# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Required files exist, scripts are executable, and every shell, Python, YAML and JSON file parses."""

import json
import os
import subprocess

import pytest
import yaml

from lib import repo

REQUIRED = {
    "va": [
        "Makefile",
        "README.md",
        ".env.example",
        ".gitignore",
        "10040_sihsim_quadx.post",
        "docker-compose-pymavlink.yml",
        "configs/cameras-pymavlink.yaml",
        "configs/config-pymavlink.json",
        "configs/config-pymavlink-realsense.json",
        "configs/nginx/nginx-pymavlink.conf",
        "configs/mavlink-router/main.conf",
        "configs/mosquitto/mosquitto.conf",
        "scripts/camera_config.py",
        "scripts/mavlink_pipeline_manager.py",
        "scripts/mavlink_listener.py",
        "scripts/convert_video.sh",
        "scripts/update_device_gids.sh",
        "gvapython/telemetry-overlay-pymavlink.py",
        "benchmark/calc_stream_density.sh",
        "resources/requirements.txt",
        "resources/videos/uav_sample_front.avi",
        "resources/videos/uav_sample_bottom.avi",
        "resources/videos/uav_sample_back.avi",
        "docs/user-guide/index.md",
    ],
    "gs": [
        "Makefile",
        "README.md",
        ".env.example",
        ".gitignore",
        "docker-compose.yml",
        "docker-compose-mediamtx.yml",
        "docker-compose-vss.yml",
        "configs/mediamtx.yml",
        "scripts/resolve-ports.sh",
        "backend/Dockerfile",
        "backend/requirements.txt",
        "backend/main.py",
        "backend/caption_log.py",
        "backend/uav_naming.py",
        "backend/vss_search.py",
        "backend/vss_live_sync.py",
        "backend/vss_summary.py",
        "backend/pdf_writer.py",
        "backend/static/index.html",
        "backend/static/js/app.js",
        "backend/static/css/styles.css",
    ],
}


def _bash_syntax_error(path):
    result = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    return result.stderr.strip() if result.returncode else None


def _python_syntax_error(path):
    try:
        compile(repo.text(path), str(path), "exec")
    except SyntaxError as exc:
        return f"line {exc.lineno}: {exc.msg}"
    return None


def _yaml_error(path):
    try:
        list(yaml.safe_load_all(repo.text(path)))
    except yaml.YAMLError as exc:
        return str(exc).splitlines()[0]
    return None


def _json_error(path):
    try:
        json.loads(repo.text(path))
    except ValueError as exc:
        return str(exc)
    return None


# kind -> (file name globs, function returning the parse error of a file or None)
PARSERS = {
    "shell": (("*.sh",), _bash_syntax_error),
    "python": (("*.py",), _python_syntax_error),
    "yaml": (("*.yml", "*.yaml"), _yaml_error),
    "json": (("*.json",), _json_error),
}


@pytest.mark.parametrize("component", REQUIRED)
def test_required_files_exist(component):
    base = repo.COMPONENTS[component]
    missing = [name for name in REQUIRED[component] if not (base / name).exists()]
    assert not missing, f"{component}: missing {missing}"


@pytest.mark.parametrize("component", REQUIRED)
def test_shell_scripts_are_executable(component):
    """The Makefiles call ./scripts/x.sh directly, so a lost executable bit breaks `make`."""
    not_exec = [str(p.relative_to(repo.ROOT)) for p in repo.files(repo.COMPONENTS[component], "*.sh") if not os.access(p, os.X_OK)]
    assert not not_exec, f"not executable: {not_exec}"


@pytest.mark.parametrize("kind", PARSERS)
@pytest.mark.parametrize("component", REQUIRED)
def test_source_files_parse(component, kind):
    patterns, error_of = PARSERS[kind]
    paths = [p for pattern in patterns for p in repo.files(repo.COMPONENTS[component], pattern)]
    bad = [f"{p.relative_to(repo.ROOT)}: {error}" for p in paths if (error := error_of(p))]
    assert not bad, "\n".join(bad)
