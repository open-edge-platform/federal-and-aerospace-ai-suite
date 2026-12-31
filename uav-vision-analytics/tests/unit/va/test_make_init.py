# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""`make init` in a scratch copy of the application folder (the first command of every guide).

The commands init uses to look at the host (ip, hostname, ls of /dev, v4l2-ctl) are replaced by stubs, so the result is the
same on a laptop with an NPU and a camera and on a CPU-only CI runner.
"""

import re
import shutil
import stat
import subprocess

import pytest

from lib import repo

pytestmark = pytest.mark.skipif(not shutil.which("make"), reason="make not installed")

DEVICE_KEYS = ("GPU_DEVICE", "GPU_RENDER_DEVICE", "NPU_DEVICE", "CAMERA_DEVICE_1")
GID_KEYS = ("GPU_CARD_GID", "GPU_RENDER_GID", "NPU_GID", "CAMERA_GID")
# a RealSense: its first node has no colour format, the second has; the laptop camera is not on USB
V4L2_DEVICES = "Intel(R) RealSense(TM) Depth Ca (usb-0000:00:14.0-1):\n\t/dev/video4\n\t/dev/video5\n\nIntegrated Camera (platform:x):\n\t/dev/video0\n"


@pytest.fixture
def app(tmp_path):
    folder = tmp_path / "uav-vision-analytics"
    (folder / "scripts").mkdir(parents=True)
    shutil.copy(repo.VA / "Makefile", folder / "Makefile")
    shutil.copy(repo.VA / ".env.example", folder / ".env.example")
    shutil.copy(repo.VA / "scripts/update_device_gids.sh", folder / "scripts/update_device_gids.sh")
    return folder


def _script(folder, name, body):
    script = folder / name
    script.write_text("#!/bin/sh\n" + body + "\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)


def host(tmp_path, *, ip="1.1.1.1 via 10.9.8.1 dev eth0 src 10.9.8.7 uid 1000", hostname="10.9.8.7 172.17.0.1", gpu=False, npu=False, camera=False):
    """A PATH whose ip, hostname, ls and v4l2-ctl describe the given host; an empty or false value means the command finds nothing."""
    folder = tmp_path / "host"
    folder.mkdir()
    _script(folder, "ip", f"echo '{ip}'" if ip else "exit 1")
    _script(folder, "hostname", f"echo '{hostname}'" if hostname else "exit 1")
    nodes = {"*dri/card*": "/dev/dri/card1", "*dri/renderD*": "/dev/dri/renderD129"} if gpu else {}
    nodes |= {"*accel/accel*": "/dev/accel/accel0"} if npu else {}
    _script(folder, "ls", 'case "$*" in\n' + "".join(f"  {pattern}) echo {node} ;;\n" for pattern, node in nodes.items()) + "  *) exit 2 ;;\nesac")
    if camera:
        _script(
            folder, "v4l2-ctl", f'case "$1" in\n  --list-devices) printf \'{V4L2_DEVICES}\' ;;\n  -d) [ "$2" = /dev/video5 ] && echo "[0]: \'YUYV\'" ;;\nesac'
        )
    else:
        _script(folder, "v4l2-ctl", "exit 1")
    return f"{folder}:/usr/bin:/bin"


def init(folder, path):
    return subprocess.run(["make", "-C", str(folder), "init"], capture_output=True, text=True, env={"PATH": path, "HOME": str(folder)}, timeout=60)


def env_of(folder):
    return repo.env_keys(folder / ".env")


def test_init_on_a_host_with_a_gpu_an_npu_and_a_usb_camera(app, tmp_path):
    result = init(app, host(tmp_path, gpu=True, npu=True, camera=True))
    assert result.returncode == 0, result.stderr
    values, template = env_of(app), repo.env_keys(app / ".env.example")
    assert set(template) <= set(values), "init must keep every setting of the template"
    assert [values[k] for k in DEVICE_KEYS] == ["/dev/dri/card1", "/dev/dri/renderD129", "/dev/accel/accel0", "/dev/video5"]
    assert values["HOST_IP"] == "10.9.8.7"
    assert values["DLSTREAMER_PIPELINE_SERVER_IMAGE"] == template["DLSTREAMER_PIPELINE_SERVER_IMAGE"]
    assert "GPU detected" in result.stdout and "NPU detected" in result.stdout and "USB camera detected: /dev/video5" in result.stdout


def test_a_host_without_a_gpu_npu_or_camera_gets_null_devices_so_compose_can_start(app, tmp_path):
    result = init(app, host(tmp_path))
    assert result.returncode == 0, result.stderr
    assert [env_of(app)[k] for k in DEVICE_KEYS] == ["/dev/null"] * 4
    assert "No Intel GPU found" in result.stdout and "No Intel NPU found" in result.stdout and "No USB camera found" in result.stdout


@pytest.mark.parametrize("devices", [{}, {"gpu": True, "npu": True, "camera": True}], ids=["no-devices", "all-devices"])
def test_init_writes_four_different_group_ids_for_compose(app, tmp_path, devices):
    """Compose rejects a group_add list with the same number twice."""
    assert init(app, host(tmp_path, **devices)).returncode == 0
    gids = [env_of(app)[k] for k in GID_KEYS]
    assert all(g.isdigit() for g in gids) and len(set(gids)) == 4, gids


@pytest.mark.parametrize(
    "ip,hostname,expected,warning",
    [
        ("1.1.1.1 via 10.9.8.1 dev eth0 src 10.9.8.7 uid 1000", "10.0.0.1", "10.9.8.7", "Security"),
        ("", "10.0.0.1 172.17.0.1", "10.0.0.1", "Security"),
        ("", "", "127.0.0.1", "defaulting HOST_IP=127.0.0.1"),
    ],
    ids=["default-route", "hostname-fallback", "loopback"],
)
def test_the_host_address_comes_from_the_default_route_then_hostname_then_loopback(app, tmp_path, ip, hostname, expected, warning):
    """A LAN address publishes the HTTPS and RTSP ports on the network, so init says so."""
    result = init(app, host(tmp_path, ip=ip, hostname=hostname))
    assert result.returncode == 0, result.stderr
    assert env_of(app)["HOST_IP"] == expected
    assert warning in result.stdout


def test_init_leaves_an_existing_env_file_untouched(app, tmp_path):
    (app / ".env").write_text("HOST_IP=1.2.3.4\nCUSTOM=1\n")
    result = init(app, host(tmp_path, gpu=True))
    assert result.returncode == 0 and "already exists" in result.stdout
    assert (app / ".env").read_text() == "HOST_IP=1.2.3.4\nCUSTOM=1\n"


def test_init_run_twice_changes_nothing(app, tmp_path):
    path = host(tmp_path, gpu=True, npu=True, camera=True)
    init(app, path)
    first = (app / ".env").read_text()
    init(app, path)
    assert (app / ".env").read_text() == first


def test_init_never_writes_a_secret_or_a_proxy_into_the_env_file(app, tmp_path):
    init(app, host(tmp_path, gpu=True, npu=True, camera=True))
    assert not re.search(r"(?i)password|secret|token|proxy", (app / ".env").read_text())
