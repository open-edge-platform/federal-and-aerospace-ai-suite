# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""`camera_config.py check|plan|schema`, which `make check-cameras` runs inside the container."""

import ast
import dataclasses
import json
import subprocess
import sys

import pytest

from lib import repo, va

cc = va.camera_config()
SCRIPT = repo.VA / "scripts" / "camera_config.py"
SHIPPED = str(repo.VA / "configs" / "cameras-pymavlink.yaml")
MISSING_CAMERA = "/dev/v4l/by-id/uav-tests-no-such-camera"
LIVE_CPU_CAMERA = f"cameras:\n  - id: a\n    detection: {{device: cpu}}\n    device: {MISSING_CAMERA}\n"
PIPELINE_MISSING = "uav_camera_cpu is not in the pipeline server's config.json"


@pytest.fixture
def cli(monkeypatch, capsys, resources, build_plan_overrides, standalone_pipelines):
    """Runs main() in-process as the container does: its resources folder, the standalone config.json, the shipped file as default."""
    build_plan_overrides(resources_dir=str(resources))
    monkeypatch.setattr(cc, "DEFAULT_FILE", SHIPPED)

    def run(*args):
        code = cc.main(list(args))
        out, err = capsys.readouterr()
        return code, out, err

    return run


def write(tmp_path, text):
    f = tmp_path / "cameras.yaml"
    f.write_text(text)
    return str(f)


# ── check ─────────────────────────────────────────────────────────────────────


def test_check_of_the_shipped_file_prints_a_table_of_the_enabled_cameras(cli):
    code, out, err = cli("check", SHIPPED)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0] == f"{SHIPPED}: valid, 3 camera(s) enabled, disabled: realsense_camera"
    assert lines[1].split() == ["camera", "pipeline", "stream", "path", "overlay", "source:", "detection", "/", "captioning"]
    assert [line.split()[:3] for line in lines[2:]] == [
        ["front_camera", "uav_object_detection_npu_gpu", "uav-front-camera"],
        ["bottom_camera", "uav_object_detection_npu_gpu", "uav-bottom-camera"],
        ["back_camera", "uav_object_detection_npu", "uav-back-camera"],
    ]


@pytest.mark.parametrize("args", [(), ("check",)], ids=["no-command", "no-file"])
def test_check_without_a_file_uses_the_default_file(cli, args):
    code, out, _ = cli(*args)
    assert code == 0 and out.startswith(f"{SHIPPED}: valid")


def test_check_shows_the_overlay_column(cli, tmp_path):
    code, out, _ = cli("check", write(tmp_path, "cameras:\n  - id: a\n  - id: b\n    overlay: false\n    video: uav_sample_back.avi\n"))
    rows = {line.split()[0]: line.split()[3] for line in out.splitlines()[2:]}
    assert code == 0 and rows == {"a": "on", "b": "off"}


def test_check_reports_every_problem_and_exits_1(cli, tmp_path):
    f = write(tmp_path, "cameras:\n  - id: A\n    video: x.mov\n    detection: {device: tpu}\n")
    code, out, err = cli("check", f)
    assert code == 1 and out == ""
    lines = err.splitlines()
    assert lines[0] == f"{f}: NOT valid"
    assert sorted(line.split(":")[0] for line in lines[1:]) == ["  cameras.0.detection.device", "  cameras.0.id", "  cameras.0.video"]


@pytest.mark.parametrize(
    "command,text,message",
    [
        ("check", "cameras: [", "not valid YAML"),
        ("check", "version: 1\ncameras:\n  - id: Bad Id\n", "cameras.0.id"),
        ("check", "version: 2\ncameras: []\n", "unsupported version 2"),
        ("check", "", "mapping"),
        ("check", "cameras:\n  - id: a\n  - id: a\n", "duplicate camera id 'a'"),
        ("check", None, "cannot read"),
        ("check", "cameras:\n  - id: a\n    detection: {model: nowhere/x.xml}\n", "cameras[a]: detection model not found: {resources}/models/nowhere/x.xml"),
        ("check", LIVE_CPU_CAMERA, PIPELINE_MISSING),
        ("plan", "cameras: [", "not valid YAML"),
    ],
    ids=["yaml", "id", "version", "empty", "duplicate", "missing-file", "missing-model", "pipeline-the-server-lacks", "plan-of-a-bad-file"],
)
def test_a_bad_file_says_not_valid_and_why_and_exits_1(cli, tmp_path, resources, command, text, message):
    f = write(tmp_path, text) if text is not None else str(tmp_path / "missing.yaml")
    code, out, err = cli(command, f)
    assert code == 1 and out == ""
    assert f"{f}: NOT valid" in err and message.format(resources=resources) in err


def test_check_warns_about_a_live_camera_that_is_not_plugged_in(cli, tmp_path):
    code, out, err = cli("check", write(tmp_path, f"cameras:\n  - id: a\n  - id: cam\n    device: {MISSING_CAMERA}\n"))
    assert code == 0 and "valid, 1 camera(s) enabled" in out
    assert err.startswith(f"WARNING cameras[cam]: camera device {MISSING_CAMERA} not found") and err.rstrip().endswith("; left out")


def test_a_file_with_every_camera_disabled_is_valid_and_says_none_are_enabled(cli, tmp_path):
    code, out, _ = cli("check", write(tmp_path, "version: 1\ncameras:\n  - id: a\n    enabled: false\n  - id: b\n    enabled: false\n"))
    assert code == 0 and "0 camera(s) enabled, disabled: a, b" in out


# ── plan and schema ───────────────────────────────────────────────────────────


def test_plan_prints_the_start_requests_as_json(cli):
    code, out, _ = cli("plan", SHIPPED)
    assert code == 0
    plans = json.loads(out)
    assert [p["camera_id"] for p in plans] == ["front_camera", "bottom_camera", "back_camera"]
    fields = {f.name for f in dataclasses.fields(cc.CameraPlan)}
    for item in plans:
        assert set(item) == fields and set(item["request"]) == {"destination", "parameters"}


def test_schema_prints_the_json_schema(cli):
    code, out, _ = cli("schema")
    schema = json.loads(out)
    assert code == 0 and "cameras" in schema["properties"] and "Camera" in schema["$defs"]


def test_an_unknown_command_prints_the_usage_and_exits_2(cli):
    code, out, _ = cli("frobnicate")
    assert code == 2 and "check [FILE]" in out and "plan  [FILE]" in out


# ── as a script ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "camera,code,expected",
    [(None, 0, "cameras-pymavlink.yaml: valid, 3 camera(s) enabled"), (LIVE_CPU_CAMERA, 1, PIPELINE_MISSING)],
    ids=["CAMERAS_CONFIG-and-PIPELINE_RESOURCES_DIR", "PIPELINES_CONFIG"],
)
def test_the_script_takes_its_files_from_the_environment(tmp_path, resources, camera, code, expected):
    """`make check-cameras` runs the script with CAMERAS_CONFIG, PIPELINES_CONFIG and PIPELINE_RESOURCES_DIR set by compose."""
    env = {
        "PIPELINE_RESOURCES_DIR": str(resources),
        "PIPELINES_CONFIG": str(repo.VA / "configs/config-pymavlink.json"),
        "CAMERAS_CONFIG": write(tmp_path, camera) if camera else SHIPPED,
        "PATH": "/usr/bin:/bin",
    }
    result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, env=env, timeout=60)
    assert result.returncode == code, result.stdout + result.stderr
    assert expected in result.stdout + result.stderr


def test_the_module_does_not_need_mavlink_or_the_manager():
    """The REST API or a web UI can reuse it (module docstring)."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    assert not imported & {"pymavlink", "requests", "paho", "mavlink_pipeline_manager", "pipeline_manager"}, imported
