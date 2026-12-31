# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Generated and secret files stay out of the repository; every source file has its license header; dependencies are pinned."""

import re
import shutil
import subprocess

import pytest

from lib import repo

SECRET = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "AWS key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "GitHub token": re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"),
    "Hugging Face token": re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"),
}
IN_GIT = bool(shutil.which("git")) and subprocess.run(["git", "-C", str(repo.ROOT), "rev-parse"], capture_output=True).returncode == 0
needs_git = pytest.mark.skipif(not IN_GIT, reason="not a git checkout")
GENERATED = {
    "va": [
        ".env",
        "configs/nginx/ssl/server.key",
        "configs/nginx/ssl/server.crt",
        "resources/models/yolo11s/x.xml",
        "resources/ov_models/gpu/x/model.xml",
        "resources/venv/bin/python",
        ".cache/download_models.sh",
        "benchmark/results/run/x.csv",
    ],
    "gs": [".env"],
}
SPDX_SUFFIXES = (".py", ".sh", ".yml", ".yaml", ".conf", ".js", ".css", ".html")
SPDX_NAMES = ("Makefile", "Dockerfile")
REQUIREMENT_FILES = [
    "uav-vision-analytics/resources/requirements.txt",
    "uav-ground-station/backend/requirements.txt",
    "uav-vision-analytics/tests/requirements.txt",
    "uav-vision-analytics/tests/requirements-e2e.txt",
]
PIN = re.compile(r"(?P<name>[A-Za-z0-9_.\-]+)(\[[a-z,]+\])?==(?P<version>[0-9][A-Za-z0-9.+!_-]*)")


@needs_git
@pytest.mark.parametrize("component,path", [(c, p) for c, paths in GENERATED.items() for p in paths])
def test_generated_files_are_ignored_by_git(component, path):
    result = subprocess.run(["git", "-C", str(repo.ROOT), "check-ignore", "-q", str(repo.COMPONENTS[component] / path)], capture_output=True)
    assert result.returncode == 0, f"{component}/{path} would be committed; add it to .gitignore"


@needs_git
def test_no_env_file_key_or_certificate_is_tracked():
    tracked = subprocess.run(["git", "-C", str(repo.ROOT), "ls-files", "uav-vision-analytics", "uav-ground-station"], capture_output=True, text=True).stdout
    bad = [t for t in tracked.splitlines() if re.search(r"(^|/)(\.env|server\.key|server\.crt|.*\.pem)$", t)]
    assert not bad, bad


def test_no_secrets_in_the_sources():
    found = [
        f"{path.relative_to(repo.ROOT)}: {label}"
        for component in repo.COMPONENTS.values()
        for path, content in repo.text_files(component)
        for label, regex in SECRET.items()
        if regex.search(content)
    ]
    assert not found, found


@pytest.mark.parametrize("key", ["VSS_MINIO_USER", "VSS_MINIO_PASSWORD", "VSS_POSTGRES_USER", "VSS_POSTGRES_PASSWORD"])
def test_ground_station_env_example_leaves_credentials_empty(key):
    """Passwords and users are chosen by the operator."""
    assert repo.env_example(repo.GS)[key] == ""


def test_ground_station_env_example_binds_to_loopback():
    """The GS is loopback-only until the operator sets an address; VA documents its LAN default."""
    env = repo.env_example(repo.GS)
    assert env["VIZ_HOST_IP"] == "127.0.0.1" and env["VIZ_PUBLIC_HOST"] == "127.0.0.1"


def test_sources_carry_an_spdx_license_header():
    checked, missing = 0, []
    for component in repo.COMPONENTS.values():
        for path, content in repo.text_files(component):
            if path.suffix in SPDX_SUFFIXES or path.name in SPDX_NAMES:
                checked += 1
                if "SPDX-License-Identifier" not in "\n".join(content.splitlines()[:12]):
                    missing.append(str(path.relative_to(repo.ROOT)))
    assert checked > 20, f"only {checked} source files found: the file walk is broken"
    assert not missing, "no SPDX-License-Identifier in the first lines of:\n  " + "\n  ".join(missing)


def _requirement_lines(rel):
    lines = [row.strip() for row in repo.text(repo.ROOT / rel).splitlines()]
    return [row for row in lines if row and not row.startswith(("#", "-"))]


def _pins(rel):
    """Normalised package name -> pinned version."""
    return {m["name"].lower().replace("_", "-"): m["version"] for m in map(PIN.fullmatch, _requirement_lines(rel)) if m}


@pytest.mark.parametrize("rel", REQUIREMENT_FILES)
def test_every_python_requirement_is_pinned_to_one_version(rel):
    """A range moves under a fresh install and breaks it; the suite fails instead when a pin is loosened."""
    unpinned = [row for row in _requirement_lines(rel) if not PIN.fullmatch(row)]
    assert not unpinned, unpinned


@pytest.mark.parametrize("rel", REQUIREMENT_FILES)
def test_a_local_version_names_the_index_that_serves_it(rel):
    local = [n for n, v in _pins(rel).items() if "+" in v]
    assert not local or re.search(r"^--(extra-)?index-url\s+https://", repo.text(repo.ROOT / rel), re.M), f"{local} are not on PyPI; name their index"


def test_the_test_environment_uses_the_versions_the_ground_station_ships_with():
    tests, app = _pins("uav-vision-analytics/tests/requirements.txt"), _pins("uav-ground-station/backend/requirements.txt")
    shared = tests.keys() & app.keys()
    assert shared, "the tests share no package with the ground station"
    assert {n: (tests[n], app[n]) for n in shared if tests[n] != app[n]} == {}


def test_packages_installed_inside_images_are_pinned():
    compose = repo.text(repo.VA / "docker-compose-pymavlink.yml")
    unpinned = [row.strip() for row in compose.splitlines() if "pip install" in row and "==" not in row]
    assert not unpinned, unpinned


def test_mavlink_router_builds_from_a_pinned_commit():
    dockerfile = repo.text(repo.VA / "configs/mavlink-router/Dockerfile")
    assert re.search(r"^ARG MAVLINK_ROUTER_COMMIT=[0-9a-f]{40}$", dockerfile, re.M), "the router must build from one commit"
    assert "--depth 1 https://github.com/mavlink-router/mavlink-router.git /src" not in dockerfile, "do not clone a moving HEAD"
