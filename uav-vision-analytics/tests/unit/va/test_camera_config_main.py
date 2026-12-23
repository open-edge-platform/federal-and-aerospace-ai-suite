# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-06: the command line of camera_config.py, run in-process (check, plan, schema and its failures)."""
import json

import pytest

from lib import va

cc = va.camera_config()
GOOD = "version: 1\ncameras:\n  - id: a\n  - id: b\n    enabled: false\n"


@pytest.fixture
def file(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "load_pipeline_names", lambda: None)
    original = cc.build_plan
    monkeypatch.setattr(cc, "build_plan", lambda *a, **k: original(*a, **{**k, "check_files": False}))
    path = tmp_path / "cameras.yaml"
    path.write_text(GOOD)
    return str(path)


def test_check_lists_enabled_and_disabled_cameras(file, capsys):
    assert cc.main(["check", file]) == 0
    out = capsys.readouterr().out
    assert "1 camera(s) enabled, disabled: b" in out and "uav_object_detection_" in out


def test_no_command_means_check(file, capsys, monkeypatch):
    monkeypatch.setattr(cc, "DEFAULT_FILE", file)
    assert cc.main([]) == 0 and "valid" in capsys.readouterr().out


def test_plan_prints_the_requests_as_json(file, capsys):
    assert cc.main(["plan", file]) == 0
    plans = json.loads(capsys.readouterr().out)
    assert [p["camera_id"] for p in plans] == ["a"] and plans[0]["request"]["parameters"]["video"]


def test_schema_prints_a_json_schema(capsys):
    assert cc.main(["schema"]) == 0
    assert "cameras" in json.loads(capsys.readouterr().out)["properties"]


def test_an_unknown_command_prints_the_help_and_fails(capsys):
    assert cc.main(["frobnicate"]) == 2
    assert capsys.readouterr().out


@pytest.mark.parametrize("text", ["cameras: [", "version: 1\ncameras:\n  - id: Bad Id\n", "version: 2\ncameras: []\n", ""])
def test_a_bad_file_says_not_valid_and_fails(tmp_path, monkeypatch, capsys, text):
    monkeypatch.setattr(cc, "load_pipeline_names", lambda: None)
    path = tmp_path / "bad.yaml"
    path.write_text(text)
    assert cc.main(["check", str(path)]) == 1
    assert "NOT valid" in capsys.readouterr().err


def test_a_missing_file_says_not_valid_and_fails(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cc, "load_pipeline_names", lambda: None)
    assert cc.main(["check", str(tmp_path / "nope.yaml")]) == 1
    assert "NOT valid" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["", "a b", "x" * 40, "a/b"])
def test_a_bad_uav_id_is_refused(monkeypatch, value):
    monkeypatch.setenv("UAV_ID", value)
    with pytest.raises(cc.ConfigError):
        cc.uav_id()


def test_a_device_that_is_not_a_camera_is_reported(tmp_path):
    assert "not found" in cc._device_problem(str(tmp_path / "nope"))
    assert "not a camera device" in cc._device_problem(str(tmp_path))
