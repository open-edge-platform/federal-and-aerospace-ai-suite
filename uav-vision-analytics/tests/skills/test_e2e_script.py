# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""SK-20..: the skills-validation script (e2e/validate_e2e_uav_app.sh) is consistent with the application it drives.

The script is only run (tests/e2e) on a host that may start the stacks; this file keeps it from rotting between
those runs: every make target, container, variable, route, payload and flag it uses must still exist.
"""
import json
import os
import re
import subprocess

import pytest

from lib import gs, repo, va

SCRIPT = repo.VA / "tests/e2e/validate_e2e_uav_app.sh"
TEXT = SCRIPT.read_text(encoding="utf-8")
CODE = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("#"))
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
    assert 'log_fail() { echo' in TEXT and "exit 1" in TEXT


def test_the_script_locates_the_applications_from_its_own_place_inside_the_application_folder():
    assert 'SUITE_ROOT="${E2E_APP_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"' in TEXT
    assert SCRIPT.parents[3] == repo.ROOT


def test_the_script_can_run_against_an_unzipped_package():
    """E2E_APP_ROOT: the package has no tests/ folder, so the script cannot find the applications from its own place."""
    assert "E2E_APP_ROOT" in TEXT.split("set -e", 1)[0], "E2E_APP_ROOT is not documented in the header"


def test_the_ci_knobs_are_documented_and_used():
    head = TEXT.split("set -e", 1)[0]
    for knob in ("E2E_APP_ROOT", "E2E_DASHBOARD_STREAM", "E2E_PYTHON"):
        assert knob in head and TEXT.count(knob) >= 2, f"{knob} must be documented in the header and used"


def test_the_dashboard_stream_check_fails_the_run_in_require_mode():
    assert 'if [ "${DASH_MODE}" = "require" ]; then log_fail' in TEXT
    assert "dashboard_stream_check.py" in TEXT and (SCRIPT.parent / "dashboard_stream_check.py").is_file()


def test_the_browser_check_uses_what_the_dashboard_really_has():
    """The helper drives the page by id and class: a front-end rename must fail here, not in a pull request's e2e job."""
    helper = (SCRIPT.parent / "dashboard_stream_check.py").read_text(encoding="utf-8")
    static = repo.GS / "backend" / "static"
    html, app = (static / "index.html").read_text(encoding="utf-8"), (static / "js" / "app.js").read_text(encoding="utf-8")
    for element_id in ("connect-host-input", "connect-submit-btn"):
        assert f"#{element_id}" in helper and f'id="{element_id}"' in html, element_id
    assert "iframe.device-video-webrtc" in helper and "device-video-webrtc" in app
    assert "mediamtx" in app and "/api/relay-path" in app, "the dashboard no longer plays the stream through the mediamtx relay"



def test_the_script_does_not_use_the_sdk():
    assert not re.search(r"uav-mission-compute-sdk|uavsdk|sdk-up|SDK_MODE", TEXT, re.I)


def test_the_script_records_results_for_the_report():
    assert "E2E_RESULT_FILE" in TEXT and all(f"log_{k}()" in TEXT for k in ("pass", "warn", "fail"))


def test_make_targets_the_script_runs_in_the_vision_analytics_folder_exist():
    # everything before STAGE 5 runs in uav-vision-analytics, STAGE 5 in the ground station, the teardown in both
    head, _, tail = TEXT.partition("echo \"== STAGE 5")
    gs_part, _, teardown = tail.partition("echo \"== STAGE 6")
    in_gs = re.compile(r"cd \"\$\{UGS_DIR\}\" && make ([a-z-]+)")
    wanted_gs = set(re.findall(r"\bmake ([a-z][a-z-]*)", gs_part)) | set(in_gs.findall(TEXT))
    wanted_va = set(re.findall(r"\bmake ([a-z][a-z-]*)", in_gs.sub("", head + teardown)))
    assert wanted_va and wanted_gs
    assert not (wanted_va - VA_TARGETS), f"missing in uav-vision-analytics/Makefile: {sorted(wanted_va - VA_TARGETS)}"
    assert not (wanted_gs - GS_TARGETS), f"missing in uav-ground-station/Makefile: {sorted(wanted_gs - GS_TARGETS)}"


def test_make_variables_the_script_passes_are_ones_the_makefiles_read():
    va_make = (repo.VA / "Makefile").read_text(encoding="utf-8")
    gs_make = (repo.GS / "Makefile").read_text(encoding="utf-8")
    for var in ("ACCEPT_LICENSE", "VLM_DEVICE"):
        assert var in va_make, var
    assert "DEVICE" in gs_make


def test_container_names_are_the_composes():
    names = set()
    for path in (repo.VA / "docker-compose-pymavlink.yml", *repo.GS.glob("docker-compose*.yml")):
        names |= {s.get("container_name") for s in repo.compose_services(path).values()}
    used = set(re.findall(r"=\"(uav-[a-z-]+)\"", CODE)) | set(re.findall(r"-qx \"(uav-[a-z-]+)\"", CODE))
    assert len(used) >= 5
    assert not (used - names), f"containers the script expects but no compose names: {sorted(used - names)}"


def test_the_ground_station_variables_exist_in_its_env_example():
    env = repo.env_keys(repo.GS / ".env.example")
    names = set(re.findall(r"\b((?:VIZ|VSS|DATAPREP)_[A-Z_]+)\b", CODE))
    assert names
    missing = sorted(n for n in names if n not in env and n not in (repo.GS / "docker-compose.yml").read_text(encoding="utf-8"))
    assert not missing, f"the script reads variables the ground station does not define: {missing}"


def test_the_three_vss_device_variables_are_the_ones_make_up_vss_sets():
    gs_make = (repo.GS / "Makefile").read_text(encoding="utf-8")
    for var in re.findall(r"for v in (VSS_INGEST_EMBEDDING_DEVICE VSS_DETECTION_DEVICE VSS_QUERY_EMBEDDING_DEVICE)", CODE)[0].split():
        assert var in gs_make, var


def test_the_host_ip_variable_is_the_one_of_the_vision_analytics_env():
    assert "HOST_IP" in repo.env_keys(repo.VA / ".env.example") or "HOST_IP" in (repo.VA / "Makefile").read_text(encoding="utf-8")


# ── the REST calls ────────────────────────────────────────────────────────────

def test_the_dashboard_routes_and_their_required_parameters_are_the_apps():
    routes = {path: (methods, required, allp) for path, methods, required, allp in gs.routes()}
    methods, required, allp = routes["/api/relay-path"]
    assert "POST" in methods and {"host", "camera"} <= required
    methods, required, allp = routes["/api/detect-pipelines"]
    assert "GET" in methods and "host" in required
    assert "/api/relay-path?host=${HOST_IP}&camera=" in TEXT and "/api/detect-pipelines?host=${HOST_IP}" in TEXT


def test_the_relay_camera_name_the_script_sends_is_a_valid_path_name():
    camera = re.search(r"camera=([a-z0-9-]+)", TEXT).group(1)
    handler = gs.load()
    pattern = getattr(handler, "_SAFE_NAME", None) or getattr(handler, "SAFE_NAME", None)
    if pattern is not None:
        assert re.fullmatch(pattern.pattern if hasattr(pattern, "pattern") else pattern, camera)
    assert camera == camera.lower() and "_" not in camera


def test_the_dlsps_rest_paths_are_the_ones_the_manager_and_the_pipelines_use():
    for fragment in ("/pipelines/status", "/pipelines/user_defined_pipelines/${TARGET_PIPELINE}", "/pipelines/${INSTANCE_ID}"):
        assert fragment in TEXT
    manager = va.manager()
    assert manager.PIPELINE_DELETE_URL.endswith("/pipelines/{instance_id}")
    assert "user_defined_pipelines" in (repo.VA / "scripts/mavlink_pipeline_manager.py").read_text(encoding="utf-8")


def test_the_manager_flags_and_the_script_path_inside_the_container_exist():
    assert "--start-now" in TEXT and "--start-now" in (repo.VA / "scripts/mavlink_pipeline_manager.py").read_text(encoding="utf-8")
    assert "/home/pipeline-server/scripts/pipeline_manager.py" in TEXT
    assert "./scripts/mavlink_pipeline_manager.py:/home/pipeline-server/scripts/pipeline_manager.py" in (
        repo.VA / "docker-compose-pymavlink.yml").read_text(encoding="utf-8")


def _payloads():
    out = []
    for m in re.finditer(r"PAYLOAD='(\{.*?\})'(?:\"\$\{MQTT_TOPIC\}\"')?", TEXT):
        raw = m.group(0)
        raw = raw.replace("PAYLOAD='", "", 1).replace("'\"${MQTT_TOPIC}\"'", "uav/caption/e2e_validation")
        out.append(raw.rstrip("'"))
    return out


def test_the_script_has_a_payload_with_and_one_without_captioning():
    payloads = [json.loads(p) for p in _payloads()]
    assert len(payloads) == 2 and sum("mqtt_topic" in p["parameters"] for p in payloads) == 1


@pytest.mark.parametrize("index", [0, 1])
def test_the_payload_is_valid_for_the_pipelines_it_is_sent_to(index):
    payload = json.loads(_payloads()[index])
    expected = ["uav_object_detection_cpu_cpu", "uav_object_detection_cpu"][index]  # fallback, always present
    candidates = [p for p in va.pipeline_config("config-pymavlink") if p["name"].startswith("uav_object_detection")]
    assert candidates
    for p in candidates:
        if ("mqtt_topic" in payload["parameters"]) != ("mqtt_topic" in p["parameters"]["properties"]):
            continue
        props = p["parameters"]["properties"]
        for key, value in payload["parameters"].items():
            assert key in props, f"{p['name']} has no parameter {key}"
            if "pattern" in props[key]:
                assert re.search(props[key]["pattern"], value), f"{p['name']}.{key}={value!r}"
    assert expected in {p["name"] for p in va.pipeline_config("config-pymavlink")}
    frame = payload["destination"]["frame"]
    assert frame["type"] == "rtsp" and re.fullmatch(r"[A-Za-z0-9_-]+", frame["path"]) and frame["encoding"] == "h264"


def test_the_sample_video_the_payload_uses_ships_with_the_application_or_is_downloaded():
    name = re.search(r'"video":"([^"]+)"', TEXT).group(1)
    where = [repo.VA / "Makefile", repo.VA / "scripts", repo.VA / "docs"]
    blob = "".join(p.read_text(encoding="utf-8", errors="ignore") for w in where for p in ([w] if w.is_file() else w.rglob("*")) if p.is_file())
    assert name in blob or name in (repo.VA / "configs/cameras-pymavlink.yaml").read_text(encoding="utf-8"), name


def test_the_pipeline_names_the_script_picks_exist_for_every_device_combination():
    names = {p["name"] for p in va.pipeline_config("config-pymavlink")}
    for det in ("cpu", "gpu", "npu"):
        assert f"uav_object_detection_{det}" in names
    for det, cap in (("cpu", "cpu"), ("gpu", "gpu"), ("npu", "cpu"), ("npu", "gpu"), ("cpu", "gpu"), ("gpu", "cpu")):
        assert f"uav_object_detection_{det}_{cap}" in names, f"{det}+{cap}"


def test_the_model_files_the_script_waits_for_are_the_ones_make_model_writes():
    yolo = re.search(r'YOLO_XML="\$\{?[A-Za-z_]*\}?([^"]*)"|YOLO_XML="([^"]+)"', TEXT)
    assert yolo
    make = (repo.VA / "Makefile").read_text(encoding="utf-8") + "".join(p.read_text(encoding="utf-8") for p in (repo.VA / "scripts").glob("*.sh"))
    assert "yolo11s" in "".join(yolo.groups("")) or "yolo11" in "".join(yolo.groups(""))
    assert "InternVL2-1B/openvino_language_model.xml" in TEXT and "InternVL2-1B" in make


def test_the_pass_lines_the_pytest_wrapper_looks_for_are_written_by_the_script():
    from importlib import util
    spec = util.spec_from_file_location("e2e_wrapper", repo.VA / "tests/e2e/test_e2e_validation.py")
    wrapper = util.module_from_spec(spec)
    spec.loader.exec_module(wrapper)
    passes = re.findall(r"log_pass \"([^\"]*)\"", TEXT)
    for name, fragment, _ in wrapper.EXPECTED:
        assert any(fragment in line for line in passes), f"{name}: no log_pass line contains {fragment!r}"
