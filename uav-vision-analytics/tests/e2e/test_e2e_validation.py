# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""E2E-01..: runs the skills-validation script (validate_e2e_uav_app.sh) and turns its PASS/WARN/FAIL lines into
one test result each, so they appear in the run report.

The script builds models, starts and stops both stacks, so this is disruptive and heavy:
    UAV_TESTS_HEAVY=1 UAV_TESTS_DISRUPTIVE=1 make test-e2e
Choices are passed to the script through its own variables (DET_DEVICE_CHOICE, CAPTIONING_CHOICE,
GROUND_STATION_CHOICE, GS_VSS_DEVICE_CHOICE); UAV_E2E_TIMEOUT (seconds, default 5400) bounds the run.
"""
import os
import re
import subprocess

import pytest

from lib import repo

pytestmark = [pytest.mark.heavy, pytest.mark.disruptive, pytest.mark.needs_docker]
SCRIPT = repo.VA / "tests/e2e/validate_e2e_uav_app.sh"

# (test id, fragment the script's PASS line contains, applies when)
EXPECTED = [
    ("docker_is_reachable", "Docker", None),
    ("detection_model_is_available", "Detection model", None),
    ("nginx_proxies_dlsps", "reverse proxy is healthy", None),
    ("pipelines_are_registered", "Registered pipelines", None),
    ("camera_file_is_valid", "is valid", None),
    ("pipeline_launches", "Launched pipeline", None),
    ("pipeline_is_running", "is RUNNING at", None),
    ("manager_runs_every_enabled_camera", "RUNNING via the pipeline manager", None),
    ("ground_station_is_healthy", "dashboard", "GROUND_STATION_CHOICE"),
    ("relay_path_is_accepted", "relay-path API accepted", "GROUND_STATION_CHOICE"),
    ("dashboard_plays_the_stream", "plays on the dashboard", "DASHBOARD"),
    ("ground_station_sees_cameras", "sees", "GROUND_STATION_CHOICE"),
    ("pipelines_stop_cleanly", "stopped cleanly", None),
    ("stack_tears_down_cleanly", "torn down cleanly", "TEARDOWN"),
]


@pytest.fixture(scope="module")
def outcome(tmp_path_factory):
    result_file = tmp_path_factory.mktemp("e2e") / "results.tsv"
    env = {**os.environ, "E2E_RESULT_FILE": str(result_file)}
    try:
        completed = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True,
                                   timeout=int(os.environ.get("UAV_E2E_TIMEOUT", "5400")))
        returncode, log = completed.returncode, completed.stdout + completed.stderr
    except subprocess.TimeoutExpired as exc:
        returncode, log = 124, (exc.stdout or b"").decode(errors="ignore") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
    lines = []
    if result_file.is_file():
        lines = [tuple(l.split("\t", 1)) for l in result_file.read_text(encoding="utf-8").splitlines() if "\t" in l]
    tail = re.sub(r"\x1b\[[0-9;]*m", "", log)[-3000:]
    return {"returncode": returncode, "lines": lines, "log": tail}


def _applies(condition):
    if condition == "DASHBOARD":
        return os.environ.get("GROUND_STATION_CHOICE", "basic") != "no" and os.environ.get("E2E_DASHBOARD_STREAM", "try") != "skip"
    if condition == "GROUND_STATION_CHOICE":
        return os.environ.get("GROUND_STATION_CHOICE", "basic") != "no"
    if condition == "TEARDOWN":
        return os.environ.get("E2E_KEEP_STACK", "0") != "1"
    return True


def test_the_script_finishes_successfully(outcome):
    assert outcome["returncode"] == 0, f"exit code {outcome['returncode']}; the last lines:\n{outcome['log']}"


@pytest.mark.parametrize("name,fragment,condition", EXPECTED, ids=[e[0] for e in EXPECTED])
def test_expected_pass_line(outcome, name, fragment, condition):
    if not _applies(condition):
        pytest.skip(f"not applicable with {condition} as set")
    passed = [m for k, m in outcome["lines"] if k == "PASS"]
    assert any(fragment in m for m in passed), f"no PASS line containing {fragment!r}; got:\n" + "\n".join(passed)


def test_there_is_no_failure_line(outcome):
    failures = [m for k, m in outcome["lines"] if k == "FAIL"]
    assert not failures, failures


def test_there_is_no_unexpected_warning(outcome):
    """A WARN is a check that could not be confirmed (slow first start, no ffprobe, no GPU); each one is listed."""
    warnings = [m for k, m in outcome["lines"] if k == "WARN"]
    assert not warnings, "\n".join(warnings)
