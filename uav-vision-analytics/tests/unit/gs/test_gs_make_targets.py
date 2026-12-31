# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The ground station's Makefile and port script in a scratch copy (make init, make up-vss DEVICE=, port moving)."""

import os
import re
import shutil
import socket
import stat
import subprocess

import pytest

from lib import repo

pytestmark = pytest.mark.skipif(not (shutil.which("make") and shutil.which("openssl")), reason="make or openssl missing")

# Read by the Makefile from the environment as well; a value left in the caller's shell (or a parent make) must not leak in.
_MAKE_INPUTS = {"DEVICE", "FORCE", "ACCEPT_VSS_MODELS", "MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "ENV_FILE"}
_ENV = {k: v for k, v in os.environ.items() if k not in _MAKE_INPUTS and k not in repo.env_keys(repo.GS / ".env.example")}

PASSWORDS = ("VSS_MINIO_PASSWORD", "VSS_POSTGRES_PASSWORD")
DEFAULT_MODELS = {"VSS_EMBEDDING_MODEL": "CLIP/clip-vit-b-32", "DATAPREP_DETECTION_MODEL": "OpenVINO/yolox_s-int8-ov"}


def _copy_app(folder):
    (folder / "scripts").mkdir(parents=True)
    for name in ("Makefile", ".env.example", "scripts/resolve-ports.sh"):
        shutil.copy(repo.GS / name, folder / name)
    return folder


@pytest.fixture
def app(tmp_path):
    return _copy_app(tmp_path / "uav-ground-station")


@pytest.fixture(scope="module")
def initialised(tmp_path_factory):
    """Two scratch copies after `make init` with the models accepted, and one after declining them."""
    folders = {name: _copy_app(tmp_path_factory.mktemp(name) / "uav-ground-station") for name in ("first", "second", "declined")}
    runs = {name: make(folder, "init", ACCEPT_VSS_MODELS="y") for name, folder in folders.items() if name != "declined"}
    runs["declined"] = make(folders["declined"], "init", stdin="n\n")
    return {name: (folders[name], runs[name]) for name in folders}


def make(folder, *args, stdin="", path=None, **variables):
    env = {**_ENV, **({"PATH": path} if path else {})}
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


def test_init_creates_env_with_every_setting_and_generated_credentials(initialised):
    folder, result = initialised["first"]
    assert result.returncode == 0, result.stderr
    values = env_of(folder)
    assert set(repo.env_keys(folder / ".env.example")) <= set(values)
    assert values["VSS_MINIO_USER"] == "vss-admin" and values["VSS_POSTGRES_USER"] == "vss"
    assert all(re.fullmatch(r"[0-9a-f]{32}", values[key]) for key in PASSWORDS)
    assert values["VSS_MINIO_PASSWORD"] != values["VSS_POSTGRES_PASSWORD"]


def test_every_init_generates_different_passwords(initialised):
    first, second = env_of(initialised["first"][0]), env_of(initialised["second"][0])
    assert all(first[key] != second[key] for key in PASSWORDS)


@pytest.mark.parametrize(
    "run,message,models", [("first", "set to the defaults", DEFAULT_MODELS), ("declined", "left blank", {key: "" for key in DEFAULT_MODELS})]
)
def test_the_default_models_are_filled_in_only_after_consent(initialised, run, message, models):
    folder, result = initialised[run]
    assert message in result.stdout
    assert {key: env_of(folder)[key] for key in models} == models


def test_the_models_the_guide_names_are_the_ones_init_fills_in():
    text = (repo.GS / "Makefile").read_text(encoding="utf-8")
    guides = [repo.VA / "docs/user-guide/uav-ground-station" / name for name in ("get-started.md", "configuration.md")] + [repo.GS / "README.md"]
    guide_text = "".join(path.read_text(encoding="utf-8") for path in guides)
    for model in DEFAULT_MODELS.values():
        assert model in text and model in guide_text, f"{model}: Makefile and the guides must agree"


def test_init_leaves_an_existing_env_alone(app):
    (app / ".env").write_text("VIZ_PORT=9999\nCUSTOM=1\n")
    result = make(app, "init")
    assert result.returncode == 0 and "already exists" in result.stdout and (app / ".env").read_text() == "VIZ_PORT=9999\nCUSTOM=1\n"


def stub_commands(folder, **scripts):
    """A PATH where each named command runs the given shell script body instead of the real program."""
    stubs = folder / "stubs"
    stubs.mkdir(exist_ok=True)
    for name, body in scripts.items():
        script = stubs / name
        script.write_text(f"#!/bin/sh\n{body}\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return f"{stubs}:/usr/bin:/bin"


@pytest.mark.parametrize(
    "stubs,address,message",
    [
        ({"ip": "echo '1.1.1.1 via 10.9.8.1 dev eth0 src 10.9.8.7 uid 1000'"}, "10.9.8.7", "Security"),
        ({"ip": "exit 1", "hostname": "echo '10.1.2.3 172.17.0.1'"}, "10.1.2.3", "Security"),
        ({"ip": "exit 1", "hostname": "exit 1"}, "127.0.0.1", "defaulting VIZ_HOST_IP/VIZ_PUBLIC_HOST=127.0.0.1"),
    ],
    ids=["route", "hostname-fallback", "loopback"],
)
def test_init_binds_the_detected_lan_address_and_warns(app, tmp_path, stubs, address, message):
    result = make(app, "init", path=stub_commands(tmp_path, **stubs), ACCEPT_VSS_MODELS="y")
    values = env_of(app)
    assert result.returncode == 0 and values["VIZ_HOST_IP"] == values["VIZ_PUBLIC_HOST"] == address and message in result.stdout


# ── make up-vss: the checks before anything starts ────────────────────────────


READY_ENV = {
    "VSS_MINIO_USER": "vss-admin",
    "VSS_MINIO_PASSWORD": "0123456789abcdef",
    "VSS_POSTGRES_USER": "vss",
    "VSS_POSTGRES_PASSWORD": "pgpass",
    **DEFAULT_MODELS,
}
MINIO_LIMITS = ["at least 3 characters", "at least 8"]


@pytest.mark.parametrize(
    "overrides,errors",
    [
        ({}, None),
        ({"VSS_MINIO_USER": "abc", "VSS_MINIO_PASSWORD": "12345678"}, None),
        ({"VSS_MINIO_USER": "ab"}, MINIO_LIMITS),
        ({"VSS_MINIO_PASSWORD": "1234567"}, MINIO_LIMITS),
        ({"VSS_EMBEDDING_MODEL": ""}, ["VSS_EMBEDDING_MODEL"]),
        ({"DATAPREP_DETECTION_MODEL": ""}, ["DATAPREP_DETECTION_MODEL"]),
        ({"VSS_POSTGRES_PASSWORD": ""}, ["VSS_POSTGRES_PASSWORD"]),
    ],
    ids=[
        "complete",
        "minio-shortest-allowed",
        "minio-user-too-short",
        "minio-password-too-short",
        "no-embedding-model",
        "no-detection-model",
        "no-postgres-password",
    ],
)
def test_the_pre_flight_check_passes_a_complete_env_and_names_what_is_wrong(app, overrides, errors):
    write_env(app, **{**READY_ENV, **overrides})
    result = make(app, "_check_vss_env")
    if errors is None:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0 and all(error in result.stderr for error in errors), result.stderr


def test_the_pre_flight_check_lists_everything_that_is_missing_at_once(app):
    write_env(app)
    result = make(app, "_check_vss_env")
    assert result.returncode != 0
    for name in READY_ENV:
        assert name in result.stderr, f"{name} missing from: {result.stderr}"


# ── make up-vss DEVICE= ───────────────────────────────────────────────────────

VSS_DEVICE_VARS = ("VSS_INGEST_EMBEDDING_DEVICE", "VSS_DETECTION_DEVICE", "VSS_QUERY_EMBEDDING_DEVICE")


@pytest.mark.parametrize("given,expected", [("cpu", "CPU"), ("GPU", "GPU"), ("npu", "NPU"), ("Cpu", "CPU")])
def test_device_sets_all_three_vss_devices_together(app, given, expected):
    write_env(app)
    result = make(app, "_set_vss_device", DEVICE=given)
    assert result.returncode == 0, result.stderr
    assert {v: env_of(app)[v] for v in VSS_DEVICE_VARS} == {v: expected for v in VSS_DEVICE_VARS}


@pytest.mark.parametrize(
    "gpu,npu,expected",
    [("/dev/dri/card0", "/dev/accel/accel0", "GPU"), ("/dev/null", "/dev/accel/accel0", "NPU"), ("/dev/null", "/dev/null", "CPU"), ("", "", "CPU")],
)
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
    positions = [
        plan.find(token)
        for token in (
            "cp .env.example",
            "VSS_INGEST_EMBEDDING_DEVICE",
            "missing=",
            "docker image inspect",
            "up -d --no-build",
        )
    ]
    assert all(p >= 0 for p in positions), plan[:400]
    assert positions == sorted(positions)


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

needs_ss = pytest.mark.skipif(not shutil.which("ss"), reason="ss (iproute2) missing: resolve-ports.sh cannot see ports in use")


def run_ports(app, *specs, docker="exit 0"):
    """resolve-ports.sh with a stub `docker` (by default listing no containers), so only the ports in use on this machine count."""
    path = stub_commands(app, docker=docker) + ":" + _ENV.get("PATH", "")
    return subprocess.run([str(app / "scripts/resolve-ports.sh"), *specs], capture_output=True, text=True, cwd=app, env={**_ENV, "PATH": path}, timeout=60)


@pytest.fixture
def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def busy_port():
    """A port some other program listens on for the duration of the test."""
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen()
        yield busy.getsockname()[1]


@needs_ss
def test_a_free_port_is_left_alone(app, free_port):
    write_env(app, VIZ_PORT=str(free_port))
    result = run_ports(app, f"VIZ_PORT:{free_port}")
    assert result.returncode == 0 and env_of(app)["VIZ_PORT"] == str(free_port) and "taken" not in result.stdout


@needs_ss
def test_a_port_in_use_is_moved_to_the_next_free_one_and_saved(app, busy_port):
    write_env(app, VIZ_PORT=str(busy_port))
    result = run_ports(app, f"VIZ_PORT:{busy_port}")
    moved = int(env_of(app)["VIZ_PORT"])
    assert result.returncode == 0 and moved > busy_port and f"using {moved}" in result.stdout


@needs_ss
def test_ports_that_must_stay_together_move_together(app, busy_port):
    write_env(app, MEDIAMTX_WEBRTC_ICE_UDP_PORT=str(busy_port), MEDIAMTX_WEBRTC_ICE_TCP_PORT=str(busy_port))
    run_ports(app, f"MEDIAMTX_WEBRTC_ICE_UDP_PORT+MEDIAMTX_WEBRTC_ICE_TCP_PORT:{busy_port}")
    values = env_of(app)
    assert values["MEDIAMTX_WEBRTC_ICE_UDP_PORT"] == values["MEDIAMTX_WEBRTC_ICE_TCP_PORT"] != str(busy_port)


@needs_ss
def test_two_settings_never_end_up_on_the_same_port(app, busy_port):
    write_env(app, VIZ_PORT=str(busy_port), MEDIAMTX_WEBRTC_PORT=str(busy_port))
    run_ports(app, f"VIZ_PORT:{busy_port}", f"MEDIAMTX_WEBRTC_PORT:{busy_port}")
    values = env_of(app)
    assert values["VIZ_PORT"] != values["MEDIAMTX_WEBRTC_PORT"]


@needs_ss
def test_a_port_published_by_this_stacks_own_container_is_kept(app, busy_port):
    write_env(app, VIZ_PORT=str(busy_port))
    result = run_ports(app, f"VIZ_PORT:{busy_port}", docker=f'case "$*" in *uav-gs-*) echo "0.0.0.0:{busy_port}->8080/tcp";; esac')
    assert result.returncode == 0 and env_of(app)["VIZ_PORT"] == str(busy_port), "running make up again must change nothing"


@pytest.mark.parametrize("var,port", [("VIZ_PORT", 8080), ("MEDIAMTX_WEBRTC_PORT", 8889)])
def test_the_ports_of_the_uav_sdk_are_avoided_when_its_containers_exist(app, var, port):
    """The SDK's MediaMTX must be able to publish its ports even while it is stopped."""
    write_env(app, **{var: str(port)})
    result = run_ports(app, f"{var}:{port}", docker='case "$*" in *px4-gazebo*) echo 0123abcd;; esac')
    assert result.returncode == 0 and int(env_of(app)[var]) > port


def test_without_an_env_file_the_script_does_nothing(app):
    assert run_ports(app, "VIZ_PORT:8080").returncode == 0 and not (app / ".env").exists()


def test_the_makefile_passes_the_ports_the_compose_files_publish():
    text = (repo.GS / "Makefile").read_text(encoding="utf-8")
    for var in ("VIZ_PORT", "MEDIAMTX_WEBRTC_PORT", "MEDIAMTX_WEBRTC_ICE_UDP_PORT", "MEDIAMTX_WEBRTC_ICE_TCP_PORT", "VSS_MANAGER_PORT"):
        assert var in text, f"resolve-ports does not handle {var}"
