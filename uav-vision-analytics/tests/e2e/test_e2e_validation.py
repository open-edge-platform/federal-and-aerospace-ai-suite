# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""E2E-01..: runs validate_e2e_uav_app.sh and reports each of its PASS/WARN/FAIL lines as a test result.

The script builds models, starts and stops both stacks, so this is disruptive and heavy:
    UAV_TESTS_HEAVY=1 UAV_TESTS_DISRUPTIVE=1 make test-e2e
Choices go to the script through its own variables (DET_DEVICE_CHOICE, CAPTIONING_CHOICE, GROUND_STATION_CHOICE,
GS_VSS_DEVICE_CHOICE); UAV_E2E_TIMEOUT (seconds, default 5400) bounds the run.
"""

import os
import re
import shutil
import signal
import subprocess

import pytest

from lib import repo

RUN_TIMEOUT = int(os.environ.get("UAV_E2E_TIMEOUT", "5400"))
CLEANUP_GRACE = 300  # the script's exit trap tears both stacks down
pytestmark = [pytest.mark.heavy, pytest.mark.disruptive, pytest.mark.needs_docker, pytest.mark.timeout(RUN_TIMEOUT + CLEANUP_GRACE + 60)]
SCRIPT = repo.VA / "tests/e2e/validate_e2e_uav_app.sh"

# (test id, fragment of the script's PASS line, condition under which the check runs)
EXPECTED = [
    ("docker_is_reachable", "Docker", None),
    ("devices_are_resolved", "Devices:", None),
    ("detection_model_is_available", "Detection model", None),
    ("nginx_proxies_dlsps", "reverse proxy is healthy", None),
    ("pipelines_are_registered", "Registered pipelines", None),
    ("camera_file_is_valid", "is valid", None),
    ("pipeline_launches", "Launched pipeline", None),
    ("pipeline_is_running", "is RUNNING at", None),
    ("caption_reaches_mqtt", "caption received over MQTT", "CAPTIONS"),
    ("rtsp_stream_is_h264", "is H.264 and readable", "FFPROBE"),
    ("manager_runs_every_enabled_camera", "RUNNING via the pipeline manager", None),
    ("vss_devices_are_set", "set all three VSS device variables", "VSS"),
    ("ground_station_is_healthy", "dashboard", "GROUND_STATION"),
    ("relay_path_is_accepted", "relay-path API accepted", "GROUND_STATION"),
    ("dashboard_plays_the_stream", "plays on the dashboard", "DASHBOARD"),
    ("ground_station_sees_cameras", "sees", "GROUND_STATION"),
    ("pipelines_stop_cleanly", "stopped cleanly", None),
    ("stack_tears_down_cleanly", "torn down cleanly", "TEARDOWN"),
]


def _run_script(env: dict) -> tuple[int, str]:
    """(exit code, output) of the script; on timeout its process group gets SIGTERM so the exit trap tears the stacks down."""
    with subprocess.Popen(["bash", str(SCRIPT)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True) as proc:
        try:
            output, _ = proc.communicate(timeout=RUN_TIMEOUT)
            return proc.returncode, output
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                output, _ = proc.communicate(timeout=CLEANUP_GRACE)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                output, _ = proc.communicate()
            return 124, (output or "") + f"\n[timeout] stopped after {RUN_TIMEOUT} s"


@pytest.fixture(scope="module")
def outcome(tmp_path_factory):
    result_file = tmp_path_factory.mktemp("e2e") / "results.tsv"
    returncode, log = _run_script({**os.environ, "E2E_RESULT_FILE": str(result_file)})
    rows = [tuple(row.split("\t", 1)) for row in result_file.read_text(encoding="utf-8").splitlines() if "\t" in row] if result_file.is_file() else []
    return {"returncode": returncode, "lines": rows, "log": re.sub(r"\x1b\[[0-9;]*m", "", log)[-3000:]}


def _applies(condition) -> bool:
    ground_station = os.environ.get("GROUND_STATION_CHOICE", "basic") != "no"
    return {
        None: True,
        "CAPTIONS": os.environ.get("CAPTIONING_CHOICE", "auto").lower() != "off",
        "FFPROBE": shutil.which("ffprobe") is not None,
        "GROUND_STATION": ground_station,
        "VSS": os.environ.get("GROUND_STATION_CHOICE", "basic") == "vss",
        "DASHBOARD": ground_station and os.environ.get("E2E_DASHBOARD_STREAM", "try") != "skip",
        "TEARDOWN": os.environ.get("E2E_KEEP_STACK", "0") != "1",
    }[condition]


def test_the_script_finishes_successfully(outcome):
    assert outcome["returncode"] == 0, f"exit code {outcome['returncode']}; the last lines:\n{outcome['log']}"


def test_the_exit_code_is_recorded(outcome):
    exits = [value for kind, value in outcome["lines"] if kind == "EXIT"]
    assert exits == [str(outcome["returncode"])] or outcome["returncode"] == 124, exits


APPLICABLE = [e for e in EXPECTED if _applies(e[2])]  # the run's settings are fixed, so rows that do not apply are not collected


@pytest.mark.parametrize("name,fragment", [e[:2] for e in APPLICABLE], ids=[e[0] for e in APPLICABLE])
def test_expected_pass_line(outcome, name, fragment):
    passed = [m for k, m in outcome["lines"] if k == "PASS"]
    assert any(fragment in m for m in passed), f"no PASS line containing {fragment!r}; got:\n" + "\n".join(passed)


def test_there_is_no_failure_line(outcome):
    failures = [m for k, m in outcome["lines"] if k == "FAIL"]
    assert not failures, failures


def test_there_is_no_unexpected_warning(outcome):
    """A WARN is a check that could not be confirmed (no ffprobe, VSS settings missing, a slow VSS start); each one is listed."""
    warnings = [m for k, m in outcome["lines"] if k == "WARN"]
    assert not warnings, "\n".join(warnings)
