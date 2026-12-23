# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-10: `make init` in a scratch copy of the application folder (the first command of every guide)."""
import os
import re
import shutil
import stat
import subprocess

import pytest

from lib import repo

pytestmark = pytest.mark.skipif(not shutil.which("make"), reason="make not installed")


@pytest.fixture
def app(tmp_path):
    folder = tmp_path / "uav-vision-analytics"
    (folder / "scripts").mkdir(parents=True)
    shutil.copy(repo.VA / "Makefile", folder / "Makefile")
    shutil.copy(repo.VA / ".env.example", folder / ".env.example")
    shutil.copy(repo.VA / "scripts/update_device_gids.sh", folder / "scripts/update_device_gids.sh")
    return folder


def init(folder, path=None):
    env = {**os.environ}
    if path:
        env["PATH"] = path
    return subprocess.run(["make", "-C", str(folder), "init"], capture_output=True, text=True, env=env, timeout=60)


def stub_dir(tmp_path, **outputs):
    """A folder of fake commands; each prints the given text, so `ip`/`hostname` can be made to find nothing."""
    folder = tmp_path / "stubs"
    folder.mkdir()
    for name, text in outputs.items():
        script = folder / name
        script.write_text(f"#!/bin/sh\n{('echo ' + repr(text)) if text else 'exit 1'}\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return f"{folder}:/usr/bin:/bin"


def test_init_creates_env_from_the_template_and_fills_the_host_and_devices(app):
    result = init(app)
    assert result.returncode == 0, result.stderr
    values = repo.env_keys(app / ".env")
    template = repo.env_keys(app / ".env.example")
    assert set(template) <= set(values), "init must keep every setting of the template"
    assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", values["HOST_IP"]), values["HOST_IP"]
    for key in ("GPU_DEVICE", "GPU_RENDER_DEVICE", "NPU_DEVICE", "CAMERA_DEVICE_1"):
        assert values[key], f"{key} must not stay empty (compose would mount '/dev/null' or a default)"
    assert values["DLSTREAMER_PIPELINE_SERVER_IMAGE"] == template["DLSTREAMER_PIPELINE_SERVER_IMAGE"]


def test_init_writes_the_group_ids_compose_needs(app):
    init(app)
    values = repo.env_keys(app / ".env")
    gids = [values[k] for k in ("GPU_CARD_GID", "GPU_RENDER_GID", "NPU_GID", "CAMERA_GID")]
    assert all(g.isdigit() for g in gids) and len(set(gids)) == 4, gids


def test_init_does_not_touch_an_existing_env(app):
    (app / ".env").write_text("HOST_IP=1.2.3.4\nCUSTOM=1\n")
    result = init(app)
    assert result.returncode == 0 and "already exists" in result.stdout
    assert (app / ".env").read_text() == "HOST_IP=1.2.3.4\nCUSTOM=1\n"


def test_init_run_twice_changes_nothing(app):
    init(app)
    first = (app / ".env").read_text()
    init(app)
    assert (app / ".env").read_text() == first


def test_without_a_network_address_init_falls_back_to_loopback_and_says_so(app, tmp_path):
    result = init(app, stub_dir(tmp_path, ip="", hostname=""))
    assert result.returncode == 0
    assert repo.env_keys(app / ".env")["HOST_IP"] == "127.0.0.1"
    assert "defaulting HOST_IP=127.0.0.1" in result.stdout


def test_the_detected_address_is_the_one_of_the_default_route(app, tmp_path):
    result = init(app, stub_dir(tmp_path, ip="1.1.1.1 via 10.9.8.1 dev eth0 src 10.9.8.7 uid 1000"))
    assert result.returncode == 0
    assert repo.env_keys(app / ".env")["HOST_IP"] == "10.9.8.7"
    assert "Security" in result.stdout, "the LAN-exposure warning must be shown"


def test_init_never_writes_a_secret_or_a_proxy_into_env(app):
    init(app)
    text = (app / ".env").read_text()
    assert not re.search(r"(?i)password|secret|token|proxy", text)
