# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""SK-10..: what the skills tell an agent to enforce is what the code enforces (positive and negative cases)."""
import json
import re

import pytest

from lib import docs, repo, va

cc = va.camera_config()
SKILLS_VA = repo.VA / ".github/skills"
SKILL = {p.parent.name: p.read_text(encoding="utf-8") for p in list(SKILLS_VA.glob("*/SKILL.md")) + list(repo.GS.glob(".github/skills/*/SKILL.md"))}


def section(skill, title):
    match = re.search(rf"## {re.escape(title)}.*?\n(.*?)(?=\n## |\Z)", SKILL[skill], re.S)
    assert match, f"{skill} has no '{title}' section"
    return match.group(1)


# ── the rule texts equal the code's ───────────────────────────────────────────

@pytest.mark.parametrize("skill", ["uav-manage-cameras", "uav-vision-analytics"])
def test_camera_id_rule_is_the_one_the_parser_enforces(skill):
    rule = re.search(r"`(\^\[a-z\]\[a-z0-9_\]\{0,31\}\$)`", section(skill, "Parameter Validation (enforce BEFORE " + ("writing the file)" if skill == "uav-manage-cameras" else "file generation)")))
    assert rule and rule.group(1) == cc._ID.pattern
    for good in ("front_camera", "a", "cam_1"):
        assert re.match(rule.group(1), good) and cc.Camera(id=good)
    for bad in ("Front", "1cam", "a-b", "a b", "x" * 33):
        assert not re.match(rule.group(1), bad)
        with pytest.raises(Exception):
            cc.Camera(id=bad)


@pytest.mark.parametrize("skill", ["uav-change-detection-model"])
def test_detection_model_rule_is_the_one_the_parser_enforces(skill):
    text = section(skill, "Parameter Validation (enforce BEFORE editing the camera file)")
    assert r"^[A-Za-z0-9_./-]+\.xml$" in text and cc._REL_MODEL.pattern == r"^[A-Za-z0-9_./-]+\.xml$"
    assert "no `..`" in text
    for bad in ("../x.xml", "a/../x.xml", "/abs/x.xml", "x.pt", "x.onnx", "x.bin"):
        with pytest.raises(Exception):
            cc.Detection(model=bad)
    assert cc.Detection(model="yolo11m/yolo11m_openvino_model/yolo11m.xml")


@pytest.mark.parametrize("skill", ["uav-vision-analytics"])
def test_prompt_rule_is_the_one_the_parser_enforces(skill):
    assert "^[A-Za-z0-9 ,.?'-]+$" in SKILL[skill] and cc._PROMPT.pattern == "^[A-Za-z0-9 ,.?'-]+$"


@pytest.mark.parametrize("skill", ["uav-manage-cameras", "uav-change-vlm-model"])
@pytest.mark.parametrize("prompt,ok", [("Describe what you see.", True), ("Cars, trucks? Yes - it's busy", True), ("no;semicolon", False),
                                       ("a\"quote", False), ("$(rm -rf /)", False), ("back`tick", False), ("line\nbreak", False)])
def test_prompt_characters_the_skills_allow(skill, prompt, ok):
    assert "letters, digits, spaces, and `, . ? ' -` only" in section(skill, "Parameter Validation (enforce BEFORE " + (
        "writing the file)" if skill == "uav-manage-cameras" else "editing the camera file)"))
    if ok:
        assert cc.Captioning(prompt=prompt)
    else:
        with pytest.raises(Exception):
            cc.Captioning(prompt=prompt)


@pytest.mark.parametrize("skill", ["uav-manage-cameras", "uav-change-vlm-model", "uav-vision-analytics"])
def test_the_vlm_never_runs_on_the_npu(skill):
    assert "npu" in SKILL[skill].lower() and ("never `npu`" in SKILL[skill] or "never npu" in SKILL[skill].lower())
    with pytest.raises(Exception):
        cc.Captioning(device="npu")
    assert not [p for p in va.pipeline_config("config-pymavlink") if re.search(r"_npu$", p["name"]) and "gvagenai" in p["pipeline"]]
    for p in va.pipeline_config("config-pymavlink"):
        for device in re.findall(r"gvagenai[^!]*?device=(\w+)", p["pipeline"]):
            assert device in ("CPU", "GPU"), p["name"]


@pytest.mark.parametrize("extra,ok", [({"video": "a.avi"}, True), ({"device": "/dev/video0"}, True), ({}, True),
                                      ({"video": "a.avi", "device": "/dev/video0"}, False)])
def test_a_camera_has_one_source(extra, ok):
    if ok:
        assert cc.Camera(id="a", **extra)
    else:
        with pytest.raises(Exception):
            cc.Camera(id="a", **extra)


@pytest.mark.parametrize("tokens,ok", [(1, True), (70, True), (4096, True), (0, False), (-5, False)])
def test_caption_length_is_a_positive_integer(tokens, ok):
    assert ("positive integer" in section("uav-change-vlm-model", "Parameter Validation (enforce BEFORE editing the camera file)"))
    if ok:
        assert cc.Captioning(max_new_tokens=tokens)
    else:
        with pytest.raises(Exception):
            cc.Captioning(max_new_tokens=tokens)


def test_the_five_second_caption_interval_the_skill_mentions_is_the_pipelines():
    assert "~5 s sampling interval" in section("uav-change-vlm-model", "Parameter Validation (enforce BEFORE editing the camera file)")
    for p in va.pipeline_config("config-pymavlink"):
        if "gvagenai" in p["pipeline"]:
            assert "framerate=1/5" in p["pipeline"]


def test_the_manage_pipelines_skill_rules_hold_for_every_pipeline():
    text = section("uav-manage-pipelines", "Parameter Validation (enforce BEFORE acting)")
    assert "DELETE /pipelines/{instance_id}" in text and "32-char hex" in text
    for config in ("config-pymavlink", "config-pymavlink-realsense"):
        for p in va.pipeline_config(config):
            for prop, spec in p["parameters"]["properties"].items():
                assert "type" in spec and "default" in spec and ("pattern" in spec or "minimum" in spec), f"{p['name']}.{prop}"
            device = re.search(r"uav_(?:object_detection|camera)_(cpu|gpu|npu)", p["name"]).group(1).upper()
            assert f"gvadetect device={device}" in p["pipeline"] or re.search(rf"gvadetect[^!]*device={device}", p["pipeline"]), p["name"]


# ── evals of the main skill, checked against the standalone application ───────

EVALS = json.loads((SKILLS_VA / "uav-vision-analytics/evals/evals.json").read_text(encoding="utf-8"))["cases"]
EXPECT = {c["name"]: c["expectations"] for c in EVALS}


def test_expected_services_of_the_standalone_stack_exist():
    assert any("px4, mavlink-router, broker, dlstreamer-pipeline-server, metrics-manager and nginx" in e for e in EXPECT["pymavlink-all-devices"])
    services = set(repo.compose_services(repo.VA / "docker-compose-pymavlink.yml"))
    assert {"px4", "mavlink-router", "broker", "dlstreamer-pipeline-server", "metrics-manager", "nginx"} <= services


def test_only_nginx_and_the_mavlink_router_publish_ports():
    published = {}
    for svc, _ip, hp, _cp, proto in repo.published_ports(repo.VA / "docker-compose-pymavlink.yml", {}):
        published.setdefault(svc, set()).add((hp, proto))
    assert set(published) == {"nginx", "mavlink-router"}
    assert {p for p, _ in published["nginx"]} >= {"80", "443", "8555", "1883"}
    assert published["mavlink-router"] == {("14551", "udp")}


def test_the_pipeline_matrix_has_cpu_gpu_and_npu_detection():
    names = {p["name"] for p in va.pipeline_config("config-pymavlink")}
    assert {"uav_object_detection_cpu", "uav_object_detection_gpu", "uav_object_detection_npu"} <= names


def test_the_pipeline_manager_rereads_the_file_at_every_arming_and_calls_rest_per_camera():
    text = (repo.VA / "scripts/mavlink_pipeline_manager.py").read_text(encoding="utf-8")
    assert "active.refresh(force=True, quiet=True)" in text and "start_cameras(active.plans)" in text
    assert "requests.post(f\"{PIPELINE_BASE_URL}/{plan.pipeline}\"" in text


def test_pipelines_are_deleted_by_instance_id():
    text = (repo.VA / "scripts/mavlink_pipeline_manager.py").read_text(encoding="utf-8")
    assert 'PIPELINE_DELETE_URL = f"{PIPELINE_SERVER_URL}/pipelines/{{instance_id}}"' in text


def test_the_airframe_hook_is_mounted_into_px4_and_the_model_export_is_pinned():
    compose = (repo.VA / "docker-compose-pymavlink.yml").read_text(encoding="utf-8")
    assert "./10040_sihsim_quadx.post:/opt/px4/etc/init.d-posix/airframes/10040_sihsim_quadx.post" in compose
    pinned = re.search(r"^ultralytics==([\d.]+)", (repo.VA / "resources/requirements.txt").read_text(encoding="utf-8"), re.M)
    assert pinned, "ultralytics is not pinned in resources/requirements.txt"
    assert any(pinned.group(1) in e for e in EXPECT["pymavlink-all-devices"]), "the eval names a different ultralytics version"


def test_mavlink_router_builds_from_inside_the_application_folder():
    """eval 1: 'never a sibling repo path'."""
    assert any("never a sibling repo path" in e for e in EXPECT["pymavlink-all-devices"])
    context = repo.load_yaml(repo.VA / "docker-compose-pymavlink.yml")["services"]["mavlink-router"]["build"]["context"]
    assert (repo.VA / context).resolve().is_relative_to(repo.VA.resolve()), f"build context {context} is outside uav-vision-analytics"


def test_the_realsense_expectations():
    """eval 'realsense-gpu'."""
    pipelines = {p["name"]: p for p in va.pipeline_config("config-pymavlink-realsense")}
    gpu = pipelines["uav_camera_gpu"]
    gst = gpu["pipeline"]
    assert "v4l2src device={parameters[device]}" in gst or "v4l2src device=" in gst
    assert re.search(r"gvadetect device=GPU", gst) and 'ie-config="GPU_THROUGHPUT_STREAMS=1"' in gst
    assert "telemetry-overlay-pymavlink.py" in gst
    # the eval names model-instance-id=instgpu0: the pipeline takes it as a parameter, whose default must be that value
    case = EXPECT["realsense-gpu"]
    named = re.search(r"model-instance-id=(\w+)", " ".join(case))
    assert named, "the eval does not name a model instance id"
    assert gpu["parameters"]["properties"]["detection_instance_id"]["default"] == named.group(1), \
        f"eval expects {named.group(1)}, the pipeline default is {gpu['parameters']['properties']['detection_instance_id']['default']}"


def test_the_captioning_expectations():
    case = EXPECT["pymavlink-captioning"]
    assert any("videorate drop-only=true" in e and "framerate=1/5" in e for e in case)
    for p in va.pipeline_config("config-pymavlink"):
        if "gvagenai" in p["pipeline"]:
            assert "tee name=split" in p["pipeline"] and "class=MQTTPublisher" in p["pipeline"] and "videorate drop-only=true" in p["pipeline"]


def test_the_negative_eval_is_negative():
    case = next(c for c in EVALS if c["name"] == "cloud-only-negative")
    assert case["should_trigger"] is False and "outside the UAV vision analytics scope" in case["expectations"][0]


def test_every_prompt_file_of_the_evals_exists_and_is_not_empty():
    for case in EVALS:
        if case.get("prompt_file"):
            path = SKILLS_VA / "uav-vision-analytics" / case["prompt_file"]
            assert path.is_file() and path.read_text(encoding="utf-8").strip(), case["prompt_file"]


# ── ground station skill and VSS tuning skill ─────────────────────────────────

GS_TEXT = "".join(SKILL[k] for k in ("uav-ground-station",))


def test_the_minio_length_rules_of_the_skill_are_the_makefiles():
    makefile = (repo.GS / "Makefile").read_text(encoding="utf-8")
    assert "length ≥ 3" in GS_TEXT and "length ≥ 8" in GS_TEXT
    assert "-lt 3" in makefile and "-lt 8" in makefile


def test_the_vss_models_the_skill_names_are_the_ones_init_prefills():
    makefile = (repo.GS / "Makefile").read_text(encoding="utf-8")
    for model in ("CLIP/clip-vit-b-32", "OpenVINO/yolox_s-int8-ov"):
        assert model in GS_TEXT and model in makefile


def test_the_device_choices_of_the_skill_are_the_makefiles():
    makefile = (repo.GS / "Makefile").read_text(encoding="utf-8")
    assert "`CPU`/`GPU`/`NPU`" in GS_TEXT and "CPU|GPU|NPU) ;;" in makefile


def test_the_public_host_note_is_implemented_in_the_mediamtx_compose_file():
    assert "0.0.0.0" in GS_TEXT and "VIZ_PUBLIC_HOST" in GS_TEXT
    assert "MTX_WEBRTCADDITIONALHOSTS=${VIZ_PUBLIC_HOST:-}" in (repo.GS / "docker-compose-mediamtx.yml").read_text(encoding="utf-8")


TUNING = SKILL["uav-tune-vss-search"]
ENV = repo.env_keys(repo.GS / ".env.example")


@pytest.mark.parametrize("name", ["VSS_SEARCH_MIN_PEAK_SCORE", "VSS_SEARCH_RELATIVE_CUTOFF"])
def test_scores_are_between_0_and_1(name):
    assert name in TUNING and 0 <= float(ENV[name]) <= 1
    from lib import gs
    gs.load()
    import vss_search
    assert 0 <= getattr(vss_search, name) <= 1


@pytest.mark.parametrize("name", ["VSS_MAX_RESULTS", "VSS_LIVE_STREAM_MAX_CONCURRENT", "VSS_FRAME_INTERVAL"])
def test_counts_are_positive_integers(name):
    assert name in TUNING and re.fullmatch(r"[1-9]\d*", ENV[name])


def test_zero_disables_a_relevance_filter(monkeypatch):
    from lib import gs
    gs.load()
    import vss_search
    results = [{"peak_score": 0.01, "source": "live", "host": "h", "camera": "c", "score": 0.5},
               {"peak_score": 0.5, "source": "live", "host": "h", "camera": "c", "score": 0.9}]
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0)
    monkeypatch.setattr(vss_search, "VSS_SEARCH_RELATIVE_CUTOFF", 0)
    assert len(vss_search._filter_and_score([dict(r) for r in results])[0]) == 2
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0.2)
    assert len(vss_search._filter_and_score([dict(r) for r in results])[0]) == 1


def test_the_vss_variables_the_tuning_skill_names_exist_in_the_env_file():
    names = set(re.findall(r"`(VSS_[A-Z_]+|DATAPREP_[A-Z_]+)`", TUNING))
    assert names, "no variables found in the skill"
    known = (repo.GS / ".env.example").read_text(encoding="utf-8") + (repo.GS / "docker-compose.yml").read_text(encoding="utf-8")
    missing = sorted(n for n in names if n not in known)
    assert not missing, f"the tuning skill names variables that neither .env.example nor the compose file know: {missing}"


def test_changing_the_embedding_model_warning_is_backed_by_the_guide():
    guide = (repo.VA / "docs/user-guide/uav-vision-analytics/how-to-customize/search-tuning/vss-search-tuning.md").read_text(encoding="utf-8")
    assert "VSS_EMBEDDING_MODEL" in guide and "VSS_EMBEDDING_MODEL" in TUNING
