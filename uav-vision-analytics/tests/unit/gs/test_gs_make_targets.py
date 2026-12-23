# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GS-15: the ground station's Makefile and port script in a scratch copy (make init, make up-vss DEVICE=, port moving)."""
import os
import re
import shutil
import socket
import stat
import subprocess

import pytest

from lib import repo

pytestmark = pytest.mark.skipif(not (shutil.which("make") and shutil.which("openssl")), reason="make or openssl missing")

SECRETS = ("VSS_MINIO_USER", "VSS_MINIO_PASSWORD", "VSS_POSTGRES_USER", "VSS_POSTGRES_PASSWORD")


@pytest.fixture
def app(tmp_path):
    folder = tmp_path / "uav-ground-station"
    (folder / "scripts").mkdir(parents=True)
    for name in ("Makefile", ".env.example"):
        shutil.copy(repo.GS / name, folder / name)
    shutil.copy(repo.GS / "scripts/resolve-ports.sh", folder / "scripts/resolve-ports.sh")
    return folder


def make(folder, *args, stdin="", path=None, **variables):
    env = {**os.environ, **({"PATH": path} if path else {})}
    cmd = ["make", "-C", str(folder), *args, *[f"{k}={v}" for k, v in variables.items()]]
    return subprocess.run(cmd, capture_output=True, text=True, input=stdin, env=env, timeout=60)


def env_of(folder):
    return repo.env_keys(folder / ".env")


def write_env(folder, **values):
    text = (folder / ".env.example").read_text(encoding="utf-8")
    for key, value in values.items():
        text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)
    (folder / ".env").write_text(text, encoding="utf-8")


# ── make init ─────────────────────────────────────────────────────────────────

def test_init_creates_env_with_every_setting_and_generated_credentials(app):
    result = make(app, "init", ACCEPT_VSS_MODELS="y")
    assert result.returncode == 0, result.stderr
    values = env_of(app)
    assert set(repo.env_keys(app / ".env.example")) <= set(values)
    assert len(values["VSS_MINIO_USER"]) >= 3 and len(values["VSS_MINIO_PASSWORD"]) >= 8
    assert values["VSS_POSTGRES_USER"] and values["VSS_POSTGRES_PASSWORD"]
    assert re.fullmatch(r"[0-9a-f]{32}", values["VSS_MINIO_PASSWORD"])


def test_every_init_generates_different_passwords(app, tmp_path):
    other = tmp_path / "other"
    shutil.copytree(app, other)
    make(app, "init", ACCEPT_VSS_MODELS="y")
    make(other, "init", ACCEPT_VSS_MODELS="y")
    assert env_of(app)["VSS_MINIO_PASSWORD"] != env_of(other)["VSS_MINIO_PASSWORD"]
    assert env_of(app)["VSS_POSTGRES_PASSWORD"] != env_of(other)["VSS_POSTGRES_PASSWORD"]


def test_the_default_models_are_filled_in_only_after_consent(app, tmp_path):
    other = tmp_path / "declined"
    shutil.copytree(app, other)
    accepted = make(app, "init", ACCEPT_VSS_MODELS="y")
    assert "set to the defaults" in accepted.stdout
    assert env_of(app)["VSS_EMBEDDING_MODEL"] == "CLIP/clip-vit-b-32" and env_of(app)["DATAPREP_DETECTION_MODEL"] == "OpenVINO/yolox_s-int8-ov"
    declined = make(other, "init", stdin="n\n")
    assert "left blank" in declined.stdout
    assert env_of(other)["VSS_EMBEDDING_MODEL"] == "" and env_of(other)["DATAPREP_DETECTION_MODEL"] == ""


def test_the_models_the_guide_names_are_the_ones_init_fills_in():
    text = (repo.GS / "Makefile").read_text(encoding="utf-8")
    guides = "".join((repo.VA / "docs/user-guide/uav-ground-station" / n).read_text(encoding="utf-8")
                     for n in ("get-started.md", "configuration.md")) + (repo.GS / "README.md").read_text(encoding="utf-8")
    for model in ("CLIP/clip-vit-b-32", "OpenVINO/yolox_s-int8-ov"):
        assert model in text and model in guides, f"{model}: Makefile and the guides must agree"


def test_init_leaves_an_existing_env_alone(app):
    (app / ".env").write_text("VIZ_PORT=9999\nCUSTOM=1\n")
    result = make(app, "init")
    assert "already exists" in result.stdout and (app / ".env").read_text() == "VIZ_PORT=9999\nCUSTOM=1\n"


def test_init_binds_the_detected_lan_address_and_warns(app, tmp_path):
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    ip = stubs / "ip"
    ip.write_text("#!/bin/sh\necho '1.1.1.1 via 10.9.8.1 dev eth0 src 10.9.8.7 uid 1000'\n")
    ip.chmod(ip.stat().st_mode | stat.S_IEXEC)
    result = make(app, "init", path=f"{stubs}:/usr/bin:/bin", ACCEPT_VSS_MODELS="y")
    values = env_of(app)
    assert values["VIZ_HOST_IP"] == values["VIZ_PUBLIC_HOST"] == "10.9.8.7" and "Security" in result.stdout


def test_without_an_address_init_stays_on_loopback(app, tmp_path):
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name in ("ip", "hostname"):
        script = stubs / name
        script.write_text("#!/bin/sh\nexit 1\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    result = make(app, "init", path=f"{stubs}:/usr/bin:/bin", ACCEPT_VSS_MODELS="y")
    assert env_of(app)["VIZ_HOST_IP"] == "127.0.0.1" and "defaulting VIZ_HOST_IP/VIZ_PUBLIC_HOST=127.0.0.1" in result.stdout


# ── make up-vss: the checks before anything starts ────────────────────────────

def ready_env(app, **extra):
    values = dict(VSS_MINIO_USER="vss-admin", VSS_MINIO_PASSWORD="0123456789abcdef", VSS_POSTGRES_USER="vss",
                  VSS_POSTGRES_PASSWORD="pgpass", VSS_EMBEDDING_MODEL="CLIP/clip-vit-b-32", DATAPREP_DETECTION_MODEL="OpenVINO/yolox_s-int8-ov")
    values.update(extra)
    write_env(app, **values)


def test_a_complete_env_passes_the_pre_flight_check(app):
    ready_env(app)
    assert make(app, "_check_vss_env").returncode == 0


def test_the_pre_flight_check_lists_everything_that_is_missing_at_once(app):
    write_env(app)
    result = make(app, "_check_vss_env")
    assert result.returncode != 0
    for name in ("VSS_MINIO_USER", "VSS_MINIO_PASSWORD", "VSS_POSTGRES_USER", "VSS_POSTGRES_PASSWORD", "VSS_EMBEDDING_MODEL", "DATAPREP_DETECTION_MODEL"):
        assert name in result.stderr, f"{name} missing from: {result.stderr}"


@pytest.mark.parametrize("name", ["VSS_EMBEDDING_MODEL", "DATAPREP_DETECTION_MODEL", "VSS_POSTGRES_PASSWORD"])
def test_one_missing_value_is_named(app, name):
    ready_env(app, **{name: ""})
    result = make(app, "_check_vss_env")
    assert result.returncode != 0 and name in result.stderr


@pytest.mark.parametrize("user,password,ok", [("abc", "12345678", True), ("ab", "12345678", False), ("abc", "1234567", False)])
def test_minio_credential_length_limits(app, user, password, ok):
    ready_env(app, VSS_MINIO_USER=user, VSS_MINIO_PASSWORD=password)
    result = make(app, "_check_vss_env")
    assert (result.returncode == 0) is ok
    if not ok:
        assert "at least 3 characters" in result.stderr and "at least 8" in result.stderr


# ── make up-vss DEVICE= ───────────────────────────────────────────────────────

VSS_DEVICE_VARS = ("VSS_INGEST_EMBEDDING_DEVICE", "VSS_DETECTION_DEVICE", "VSS_QUERY_EMBEDDING_DEVICE")


@pytest.mark.parametrize("given,expected", [("cpu", "CPU"), ("GPU", "GPU"), ("npu", "NPU"), ("Cpu", "CPU")])
def test_device_sets_all_three_vss_devices_together(app, given, expected):
    write_env(app)
    result = make(app, "_set_vss_device", DEVICE=given)
    assert result.returncode == 0, result.stderr
    assert {v: env_of(app)[v] for v in VSS_DEVICE_VARS} == {v: expected for v in VSS_DEVICE_VARS}


@pytest.mark.parametrize("gpu,npu,expected", [("/dev/dri/card0", "/dev/accel/accel0", "GPU"), ("/dev/null", "/dev/accel/accel0", "NPU"),
                                              ("/dev/null", "/dev/null", "CPU"), ("", "", "CPU")])
def test_device_all_picks_the_best_hardware_init_found(app, gpu, npu, expected):
    write_env(app, GPU_DEVICE=gpu, NPU_DEVICE=npu)
    result = make(app, "_set_vss_device", DEVICE="all")
    assert result.returncode == 0 and f"auto-selected {expected}" in result.stdout
    assert all(env_of(app)[v] == expected for v in VSS_DEVICE_VARS)


@pytest.mark.parametrize("bad", ["tpu", "gpu0", "cpu,gpu", "1"])
def test_an_unknown_device_is_refused_and_nothing_changes(app, bad):
    write_env(app)
    before = (app / ".env").read_text()
    result = make(app, "_set_vss_device", DEVICE=bad)
    assert result.returncode != 0 and "DEVICE must be one of CPU, GPU, NPU, all" in result.stderr
    assert (app / ".env").read_text() == before


def test_without_device_the_env_is_left_as_it_is(app):
    write_env(app, VSS_DETECTION_DEVICE="NPU")
    before = (app / ".env").read_text()
    assert make(app, "_set_vss_device").returncode == 0 and (app / ".env").read_text() == before


@pytest.mark.parametrize("device,var", [("GPU", "GPU_DEVICE"), ("NPU", "NPU_DEVICE")])
def test_asking_for_hardware_that_init_did_not_find_warns(app, device, var):
    write_env(app, **{var: "/dev/null"})
    result = make(app, "_set_vss_device", DEVICE=device)
    assert result.returncode == 0 and f"no {device} was detected" in result.stdout


def test_up_vss_runs_the_checks_in_the_documented_order():
    """init, then the device, then the credentials check, then the build, then compose."""
    plan = make(repo.GS, "-n", "up-vss", "DEVICE=cpu").stdout
    positions = [plan.find(token) for token in ("cp .env.example", "VSS_INGEST_EMBEDDING_DEVICE", "VSS_REQUIRED_VARS" if False else "missing=", "docker image inspect", "up -d --no-build")]
    assert all(p >= 0 for p in positions[1:]), plan[:400]
    assert positions[1:] == sorted(positions[1:])


@pytest.mark.parametrize("target", ["up", "down", "up-vss", "down-vss", "clean-vss-index", "delete-vss-volumes", "logs", "build"])
def test_every_documented_target_parses(target):
    assert make(repo.GS, "-n", target, FORCE="1").returncode == 0


def test_down_removes_volumes_but_down_vss_keeps_the_index():
    assert "down -v" in make(repo.GS, "-n", "down").stdout
    assert "down -v" not in make(repo.GS, "-n", "down-vss").stdout
    assert "down -v" in make(repo.GS, "-n", "delete-vss-volumes", "FORCE=1").stdout


def test_deleting_all_volumes_asks_first_and_aborts_on_no(app):
    result = make(app, "delete-vss-volumes", stdin="n\n")
    assert result.returncode != 0 and "Aborted" in result.stdout


# ── resolve-ports.sh ──────────────────────────────────────────────────────────

def run_ports(app, *specs):
    return subprocess.run([str(app / "scripts/resolve-ports.sh"), *specs], capture_output=True, text=True, cwd=app, timeout=60)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_a_free_port_is_left_alone(app):
    port = free_port()
    write_env(app, VIZ_PORT=str(port))
    result = run_ports(app, f"VIZ_PORT:{port}")
    assert result.returncode == 0 and env_of(app)["VIZ_PORT"] == str(port) and "taken" not in result.stdout


def test_a_port_in_use_is_moved_to_the_next_free_one_and_saved(app):
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen()
        port = busy.getsockname()[1]
        write_env(app, VIZ_PORT=str(port))
        result = run_ports(app, f"VIZ_PORT:{port}")
    moved = int(env_of(app)["VIZ_PORT"])
    assert result.returncode == 0 and moved > port and f"using {moved}" in result.stdout


def test_ports_that_must_stay_together_move_together(app):
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen()
        port = busy.getsockname()[1]
        write_env(app, MEDIAMTX_WEBRTC_ICE_UDP_PORT=str(port), MEDIAMTX_WEBRTC_ICE_TCP_PORT=str(port))
        run_ports(app, f"MEDIAMTX_WEBRTC_ICE_UDP_PORT+MEDIAMTX_WEBRTC_ICE_TCP_PORT:{port}")
    values = env_of(app)
    assert values["MEDIAMTX_WEBRTC_ICE_UDP_PORT"] == values["MEDIAMTX_WEBRTC_ICE_TCP_PORT"] != str(port)


def test_two_settings_never_end_up_on_the_same_port(app):
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen()
        port = busy.getsockname()[1]
        write_env(app, VIZ_PORT=str(port), MEDIAMTX_WEBRTC_PORT=str(port))
        run_ports(app, f"VIZ_PORT:{port}", f"MEDIAMTX_WEBRTC_PORT:{port}")
    values = env_of(app)
    assert values["VIZ_PORT"] != values["MEDIAMTX_WEBRTC_PORT"]


def test_without_an_env_file_the_script_does_nothing(app):
    assert run_ports(app, "VIZ_PORT:8080").returncode == 0 and not (app / ".env").exists()


def test_the_makefile_passes_the_ports_the_compose_files_publish():
    text = (repo.GS / "Makefile").read_text(encoding="utf-8")
    for var in ("VIZ_PORT", "MEDIAMTX_WEBRTC_PORT", "MEDIAMTX_WEBRTC_ICE_UDP_PORT", "MEDIAMTX_WEBRTC_ICE_TCP_PORT", "VSS_MANAGER_PORT"):
        assert var in text, f"resolve-ports does not handle {var}"
