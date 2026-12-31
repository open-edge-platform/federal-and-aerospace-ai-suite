# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The skills-validation script (e2e/validate_e2e_uav_app.sh) is consistent with the application it drives.

The script is only run (tests/e2e) on a host that may start the stacks; this file keeps it from rotting between
those runs: every make target, container, variable, route, payload and flag it uses must still exist.
"""

import json
import os
import re
import subprocess
from functools import lru_cache
from importlib import util

import pytest

from lib import gs, repo, va

SCRIPT = repo.VA / "tests/e2e/validate_e2e_uav_app.sh"
TEXT = repo.text(SCRIPT)
CODE = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("#"))
HEADER = TEXT.split("set -e", 1)[0]
MAKE_TARGET = re.compile(r"\bmake ([a-z][a-z-]*)")
MAKE_VARIABLE = re.compile(r"(?<![\w$])([A-Z][A-Z0-9_]*)=")
VA_TARGETS = repo.makefile_targets(repo.VA / "Makefile")
GS_TARGETS = repo.makefile_targets(repo.GS / "Makefile")


def test_the_script_is_valid_bash():
    result = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_the_script_is_executable():
    assert os.access(SCRIPT, os.X_OK), "chmod +x tests/e2e/validate_e2e_uav_app.sh"


def test_the_script_stops_at_the_first_failure_and_always_cleans_up():
    assert re.search(r"^set -[a-z]*e", TEXT, re.M) or "log_fail()" in TEXT
    assert re.search(r"trap [\"']?cleanup", TEXT), "no cleanup trap"
    assert "log_fail() { echo" in TEXT and "exit 1" in TEXT


def test_the_script_locates_the_applications_from_its_own_place_inside_the_application_folder():
    assert 'SUITE_ROOT="${E2E_APP_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"' in TEXT
    assert SCRIPT.parents[3] == repo.ROOT


@pytest.mark.parametrize("knob", ["E2E_APP_ROOT", "E2E_DASHBOARD_STREAM", "E2E_PYTHON"])
def test_the_ci_knob_is_documented_in_the_header_and_used(knob):
    """E2E_APP_ROOT lets the script run against an unzipped package, which has no tests/ folder to find the applications from."""
    assert knob in HEADER and TEXT.count(knob) >= 2


def test_the_dashboard_stream_check_fails_the_run_in_require_mode():
    assert 'if [ "${DASH_MODE}" = "require" ]; then log_fail' in TEXT
    assert "dashboard_stream_check.py" in TEXT and (SCRIPT.parent / "dashboard_stream_check.py").is_file()


def test_the_browser_check_uses_what_the_dashboard_really_has():
    """The helper drives the page by id and class: a front-end rename must fail here, not in a pull request's e2e job."""
    helper = repo.text(SCRIPT.parent / "dashboard_stream_check.py")
    static = repo.GS / "backend" / "static"
    html, app = repo.text(static / "index.html"), repo.text(static / "js" / "app.js")
    for element_id in ("connect-host-input", "connect-submit-btn"):
        assert f"#{element_id}" in helper and f'id="{element_id}"' in html, element_id
    assert "iframe.device-video-webrtc" in helper and "device-video-webrtc" in app
    assert "mediamtx" in app and "/api/relay-path" in app, "the dashboard no longer plays the stream through the mediamtx relay"


def test_the_script_does_not_use_the_sdk():
    assert not re.search(r"uav-mission-compute-sdk|uavsdk|sdk-up|SDK_MODE", TEXT, re.I)


def test_the_script_records_results_for_the_report():
    assert "E2E_RESULT_FILE" in TEXT and all(f"log_{k}()" in TEXT for k in ("pass", "warn", "fail"))


@lru_cache(maxsize=1)
def _split_by_folder():
    """(VA part, GS part) of the script: everything before STAGE 5 and the teardown run in uav-vision-analytics, STAGE 5 in the ground station."""
    head, _, tail = TEXT.partition('echo "== STAGE 5')
    gs_part, _, teardown = tail.partition('echo "== STAGE 6')
    in_gs = re.compile(r"cd \"\$\{UGS_DIR\}\" && make [^)]*")
    assert gs_part and teardown, "the STAGE 5 / STAGE 6 markers moved: update this split"
    return in_gs.sub("", head + teardown), gs_part + "\n".join(in_gs.findall(TEXT))


def test_make_targets_the_script_runs_exist_in_the_makefile_of_their_folder():
    va_part, gs_part = _split_by_folder()
    wanted_va, wanted_gs = set(MAKE_TARGET.findall(va_part)), set(MAKE_TARGET.findall(gs_part))
    assert wanted_va and wanted_gs
    assert not (wanted_va - VA_TARGETS), f"missing in uav-vision-analytics/Makefile: {sorted(wanted_va - VA_TARGETS)}"
    assert not (wanted_gs - GS_TARGETS), f"missing in uav-ground-station/Makefile: {sorted(wanted_gs - GS_TARGETS)}"


def test_make_variables_the_script_passes_are_ones_the_makefiles_read():
    va_part, gs_part = _split_by_folder()
    unread = []
    for part, makefile in ((va_part, repo.VA / "Makefile"), (gs_part, repo.GS / "Makefile")):
        passed = {v for line in part.splitlines() if MAKE_TARGET.search(line) for v in MAKE_VARIABLE.findall(line.split("make ", 1)[1])}
        if part is va_part:
            passed |= set(re.findall(r"^\s*(?:VA_COMPOSE|CAMERAS_MAKE)=\(([A-Z_]+)=", TEXT, re.M))
        assert passed, f"no make variable found for {makefile.parent.name}: the extraction broke"
        unread += [f"{makefile.parent.name}: {v}" for v in sorted(passed) if not re.search(rf"\b{v}\b", repo.text(makefile))]
    assert not unread, f"the script passes variables the Makefile never reads: {unread}"


def test_the_containers_the_script_expects_are_named_in_a_compose_file():
    names = repo.container_names(*(repo.COMPONENTS[c] / name for c, files in repo.COMPOSE_FILES.items() for name in files))
    used = set(re.findall(r"=\"(uav-[a-z-]+)\"", CODE)) | set(re.findall(r"-qx \"(uav-[a-z-]+)\"", CODE))
    assert len(used) >= 5
    assert not (used - names), f"containers the script expects but no compose names: {sorted(used - names)}"


def test_the_ground_station_variables_the_script_reads_are_defined_by_the_ground_station():
    env = repo.env_example(repo.GS)
    names = set(re.findall(r"\b((?:VIZ|VSS|DATAPREP)_[A-Z_]+)\b", CODE))
    assert names
    missing = sorted(n for n in names if n not in env and n not in repo.text(repo.GS / "docker-compose.yml"))
    assert not missing, f"the script reads variables the ground station does not define: {missing}"


def test_the_three_vss_device_variables_are_the_ones_make_up_vss_sets():
    loop = re.search(r"for v in (VSS_INGEST_EMBEDDING_DEVICE VSS_DETECTION_DEVICE VSS_QUERY_EMBEDDING_DEVICE)", CODE)
    assert loop, "the script no longer loops over the three VSS device variables"
    gs_make = repo.text(repo.GS / "Makefile")
    assert [v for v in loop.group(1).split() if v not in gs_make] == []


def test_the_script_reads_the_host_ip_the_vision_analytics_env_defines():
    assert "${HOST_IP}" in CODE and "HOST_IP" in repo.env_example(repo.VA)


# ── the REST calls ────────────────────────────────────────────────────────────


def test_the_dashboard_routes_and_their_required_parameters_are_the_apps():
    routes = {path: (methods, required) for path, methods, required, _all in gs.routes()}
    methods, required = routes["/api/relay-path"]
    assert "POST" in methods and {"host", "camera"} <= required
    methods, required = routes["/api/detect-pipelines"]
    assert "GET" in methods and "host" in required
    assert "/api/relay-path?host=${HOST_IP}&camera=" in TEXT and "/api/detect-pipelines?host=${HOST_IP}" in TEXT


def test_the_relay_camera_name_the_script_sends_is_one_the_ground_station_accepts():
    camera = re.search(r"/api/relay-path\?host=[^&]+&camera=([^\s\"&]+)", TEXT).group(1)
    assert re.fullmatch(gs.load().CAMERA_PATTERN, camera), f"the ground station answers 422 for camera={camera}"


def test_the_dlsps_rest_paths_are_the_ones_the_manager_and_the_pipelines_use():
    for fragment in ("/pipelines/status", "/pipelines/user_defined_pipelines/${TARGET_PIPELINE}", "/pipelines/${INSTANCE_ID}"):
        assert fragment in TEXT
    manager = va.manager()
    assert manager.PIPELINE_DELETE_URL.endswith("/pipelines/{instance_id}")
    assert "user_defined_pipelines" in repo.text(repo.VA / "scripts/mavlink_pipeline_manager.py")


def test_the_script_starts_the_manager_where_the_compose_file_mounts_it():
    """static/test_makefiles checks that the manager has --start-now."""
    assert "--start-now" in TEXT
    assert "/home/pipeline-server/scripts/pipeline_manager.py" in TEXT
    assert "./scripts/mavlink_pipeline_manager.py:/home/pipeline-server/scripts/pipeline_manager.py" in repo.text(repo.VA / "docker-compose-pymavlink.yml")


def _payloads():
    """The JSON start requests of the script, the MQTT topic variable replaced by a valid topic."""
    payloads = []
    for m in re.finditer(r"PAYLOAD='(\{.*?\})'(?:\"\$\{MQTT_TOPIC\}\"')?", TEXT):
        raw = m.group(0).replace("PAYLOAD='", "", 1).replace("'\"${MQTT_TOPIC}\"'", "uav/caption/e2e_validation")
        payloads.append(json.loads(raw.rstrip("'")))
    return payloads


def test_the_script_has_a_payload_with_and_one_without_captioning():
    payloads = _payloads()
    assert len(payloads) == 2 and sum("mqtt_topic" in p["parameters"] for p in payloads) == 1


@pytest.mark.parametrize("captioning", [True, False], ids=["with-captioning", "without-captioning"])
def test_the_payload_is_valid_for_the_pipelines_it_is_sent_to(captioning):
    payload = next(p for p in _payloads() if ("mqtt_topic" in p["parameters"]) == captioning)
    targets = [
        p
        for p in va.pipeline_config("config-pymavlink")
        if p["name"].startswith("uav_object_detection") and ("mqtt_topic" in p["parameters"]["properties"]) == captioning
    ]
    assert targets
    for p in targets:
        props = p["parameters"]["properties"]
        for key, value in payload["parameters"].items():
            assert key in props, f"{p['name']} has no parameter {key}"
            if "pattern" in props[key]:
                assert re.search(props[key]["pattern"], value), f"{p['name']}.{key}={value!r}"
    frame = payload["destination"]["frame"]
    assert frame["type"] == "rtsp" and re.fullmatch(r"[A-Za-z0-9_-]+", frame["path"]) and frame["encoding"] == "h264"


def test_the_sample_video_the_payloads_use_ships_with_the_application():
    names = set(re.findall(r'"video":"([^"]+)"', TEXT))
    assert names, "no payload names a video"
    missing = [n for n in sorted(names) if not (repo.VA / "resources/videos" / n).is_file()]
    assert not missing, f"not in uav-vision-analytics/resources/videos: {missing}"


def test_the_model_files_the_script_waits_for_are_the_ones_make_model_writes():
    yolo = re.search(r'YOLO_XML="([^"]+)"', TEXT)
    assert yolo and "yolo11" in yolo.group(1)
    make = repo.text(repo.VA / "Makefile") + "".join(repo.text(p) for p in (repo.VA / "scripts").glob("*.sh"))
    assert "InternVL2-1B/openvino_language_model.xml" in TEXT and "InternVL2-1B" in make


def test_the_pass_lines_the_pytest_wrapper_looks_for_are_written_by_the_script():
    spec = util.spec_from_file_location("e2e_wrapper", repo.VA / "tests/e2e/test_e2e_validation.py")
    wrapper = util.module_from_spec(spec)
    spec.loader.exec_module(wrapper)
    passes = re.findall(r"log_pass \"([^\"]*)\"", TEXT)
    for name, fragment, _ in wrapper.EXPECTED:
        assert any(fragment in line for line in passes), f"{name}: no log_pass line contains {fragment!r}"
