# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Shared fixtures, the tier markers (from the folder a test is in), the automatic skips and the run report."""
import glob
import os
import sys
from functools import lru_cache
from pathlib import Path

import pytest
import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from lib import repo, report, stack  # noqa: E402

TIERS = ("static", "docs", "skills", "unit", "package", "live", "customize", "e2e")
COMPONENT_DIRS = ("va", "gs")


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


@lru_cache(maxsize=1)
def _docker_ok() -> bool:
    return stack.have("docker") and stack.docker("info", timeout=20).returncode == 0


@lru_cache(maxsize=1)
def _network_ok() -> bool:
    import requests
    try:
        return requests.head("https://github.com", timeout=6).status_code < 500
    except requests.RequestException:
        return False


def _camera_device():
    explicit = os.environ.get("UAV_TEST_CAMERA_DEVICE")
    if explicit:
        return explicit if os.path.exists(explicit) else None
    found = sorted(glob.glob("/dev/v4l/by-id/*"))
    return found[0] if found else None


CAPABILITIES = {
    "needs_gpu": (lambda: bool(glob.glob("/dev/dri/renderD*")), "no Intel GPU render node"),
    "needs_npu": (lambda: bool(glob.glob("/dev/accel/accel*")), "no Intel NPU"),
    "needs_camera": (lambda: _camera_device() is not None, "no live camera (set UAV_TEST_CAMERA_DEVICE)"),
    "needs_docker": (_docker_ok, "Docker is not available"),
    "needs_network": (_network_ok, "no Internet access"),
}


def pytest_addoption(parser):
    parser.addoption("--report-dir", default=None, help="folder for report.html / report.json / report.md (default: reports/<tier>-<time>)")
    parser.addoption("--no-report", action="store_true", help="do not write the run report")


def pytest_configure(config):
    if config.getoption("--no-report"):
        return
    chosen = config.getoption("--report-dir")
    tiers = "-".join(sorted({Path(a).parts[0] for a in config.args if Path(a).parts and Path(a).parts[0] in TIERS})) or "run"
    if tiers == "docs-skills-static-unit":
        tiers = "offline"
    if chosen:
        directory = Path(chosen)
    else:
        directory = report.default_directory(HERE / "reports", tiers if len(tiers) < 40 else "all")
    info = {"capabilities": ", ".join(f"{n[6:]}={'yes' if c() else 'no'}" for n, (c, _) in CAPABILITIES.items() if n != "needs_network"),
            "dlsps_image": _env_value("DLSTREAMER_PIPELINE_SERVER_IMAGE")}
    plugin = report.ReportPlugin(directory, repo.ROOT, info)
    plugin.args = ["pytest", *config.invocation_params.args]
    config.pluginmanager.register(plugin, "uav-report")
    if not config.option.xmlpath:
        config.option.xmlpath = str(directory / "junit.xml")


def _env_value(key: str) -> str:
    try:
        return repo.env_keys(repo.VA / ".env.example").get(key, "")
    except OSError:
        return ""


def pytest_report_header(config):
    caps = ", ".join(f"{name[6:]}={'yes' if check() else 'no'}" for name, (check, _) in CAPABILITIES.items() if name != "needs_network")
    return [f"uav-tests: tree under test {repo.ROOT}", f"uav-tests: capabilities {caps}"]


def pytest_collection_modifyitems(config, items):
    for item in items:
        parts = Path(str(item.fspath)).resolve().relative_to(HERE).parts
        if parts[0] in TIERS:
            item.add_marker(getattr(pytest.mark, parts[0]))
        if len(parts) > 2 and parts[0] == "unit" and parts[1] in COMPONENT_DIRS:
            item.add_marker(getattr(pytest.mark, parts[1]))


def pytest_runtest_setup(item):
    for name, (check, reason) in CAPABILITIES.items():
        if item.get_closest_marker(name) and not check():
            pytest.skip(reason)
    if item.get_closest_marker("heavy") and not _flag("UAV_TESTS_HEAVY"):
        pytest.skip("heavy test: set UAV_TESTS_HEAVY=1")
    if item.get_closest_marker("disruptive") and not _flag("UAV_TESTS_DISRUPTIVE"):
        pytest.skip("disruptive test (stops cameras or restarts containers): set UAV_TESTS_DISRUPTIVE=1")


@pytest.fixture(scope="session")
def va_dir() -> Path:
    return repo.VA


@pytest.fixture(scope="session")
def gs_dir() -> Path:
    return repo.GS


@pytest.fixture(scope="session")
def host_ip() -> str:
    return stack.detect_host_ip()


# ── fixtures of tests that use the running stack (live, customize, e2e) ──────────

@pytest.fixture(scope="session")
def dlsps(host_ip):
    client = stack.Dlsps(host_ip)
    if not client.healthy(timeout=15):
        pytest.skip(f"the Vision Analytics stack is not running at https://{host_ip} (make pymav-up, or set HOST_IP)")
    return client


@pytest.fixture(scope="session")
def gs_url(host_ip):
    explicit = os.environ.get("UAV_GS_URL")
    if explicit:
        base = explicit.rstrip("/")
    else:
        env = repo.env_keys(repo.GS / ".env") if (repo.GS / ".env").is_file() else {}
        gs_host = env.get("VIZ_HOST_IP") or host_ip
        base = f"http://{gs_host}:{env.get('VIZ_PORT') or 8080}"
    try:
        if requests.get(base + "/", timeout=8, proxies={"http": None, "https": None}).status_code != 200:
            pytest.skip(f"the ground station at {base} does not answer (make up, or set UAV_GS_URL)")
    except requests.RequestException:
        pytest.skip(f"the ground station is not running at {base} (make up, or set UAV_GS_URL)")
    return base


@pytest.fixture(scope="session")
def gs():
    """requests session that never uses the corporate proxy."""
    session = requests.Session()
    session.trust_env = False
    return session


@pytest.fixture
def cleanup_pipelines(dlsps):
    """Every pipeline a test starts on a uav-test-* stream path is deleted afterwards, whatever the result."""
    yield dlsps
    dlsps.stop_test_pipelines()
