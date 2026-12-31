# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""What the skills tell an agent to enforce is what the code enforces (positive and negative cases)."""

import importlib
import re
import string
from contextlib import nullcontext

import pytest
from pydantic import ValidationError

from lib import docs, gs, repo, va

cc = va.camera_config()
REFUSED = (cc.ConfigError, ValidationError)
SKILL = {p.parent.name: repo.text(p) for p in docs.skill_files()}
GS_MAKEFILE = repo.text(repo.GS / "Makefile")
MANAGER = repo.text(repo.VA / "scripts/mavlink_pipeline_manager.py")
STANDALONE = va.pipeline_config("config-pymavlink")
EVALS = repo.load_json(repo.VA / ".github/skills/uav-vision-analytics/evals/evals.json")["cases"]
EXPECT = {c["name"]: c["expectations"] for c in EVALS}
GS_SKILL = SKILL["uav-ground-station"]
TUNING = SKILL["uav-tune-vss-search"]


def validation(skill):
    """The skill's 'Parameter Validation' section, which the agent enforces before it changes anything."""
    match = re.search(r"^## Parameter Validation\b[^\n]*\n(.*?)(?=^## |\Z)", SKILL[skill], re.S | re.M)
    assert match, f"{skill} has no 'Parameter Validation' section"
    return match.group(1)


def _outcome(ok):
    """No exception when the parser accepts the value, else one of REFUSED."""
    return nullcontext() if ok else pytest.raises(REFUSED)


def _accepts_prompt(prompt):
    try:
        cc.Captioning(prompt=prompt)
    except REFUSED:
        return False
    return True


@pytest.fixture
def vss_search():
    """The ground station's vss_search module, imported the way the backend imports it."""
    gs.load()
    return importlib.import_module("vss_search")


# ── the rule texts equal the code's ───────────────────────────────────────────


@pytest.mark.parametrize("skill", ["uav-manage-cameras", "uav-vision-analytics"])
def test_camera_id_rule_is_the_one_the_parser_enforces(skill):
    rule = re.search(r"^\|[^|\n]*\bid`[^|\n]*\|\s*`(\^[^`]+\$)`", validation(skill), re.M)
    assert rule, "the skill states no pattern for the camera id"
    assert rule.group(1) == cc._ID.pattern
    for good in ("front_camera", "a", "cam_1"):
        assert re.match(rule.group(1), good) and cc.Camera(id=good)
    for bad in ("Front", "1cam", "a-b", "a b", "x" * 33):
        assert not re.match(rule.group(1), bad)
        with pytest.raises(REFUSED):
            cc.Camera(id=bad)


def test_detection_model_rule_is_the_one_the_parser_enforces():
    text = validation("uav-change-detection-model")
    assert r"^[A-Za-z0-9_./-]+\.xml$" in text and cc._REL_MODEL.pattern == r"^[A-Za-z0-9_./-]+\.xml$"
    assert "no `..`" in text
    for bad in ("../x.xml", "a/../x.xml", "/abs/x.xml", "x.pt", "x.onnx", "x.bin"):
        with pytest.raises(REFUSED):
            cc.Detection(model=bad)
    assert cc.Detection(model="yolo11m/yolo11m_openvino_model/yolo11m.xml")


def test_prompt_rule_of_the_main_skill_is_the_one_the_parser_enforces():
    assert "^[A-Za-z0-9 ,.?'-]+$" in SKILL["uav-vision-analytics"] and cc._PROMPT.pattern == "^[A-Za-z0-9 ,.?'-]+$"


@pytest.mark.parametrize(
    "skill,section",
    [("uav-manage-cameras", validation), ("uav-change-vlm-model", validation), ("uav-vision-analytics", SKILL.get)],
    ids=["uav-manage-cameras", "uav-change-vlm-model", "uav-vision-analytics"],
)
def test_prompt_characters_the_skills_allow_are_the_ones_the_parser_accepts(skill, section):
    """The main skill states the characters outside its validation section."""
    stated = re.search(r"letters, digits, spaces,? (?:and )?`([^`]+)` only", section(skill))
    assert stated, "the skill does not list the characters a caption prompt may use"
    allowed = set(string.ascii_letters + string.digits + " ") | set(stated.group(1).replace(" ", ""))
    wrong = [char for char in string.printable if _accepts_prompt(f"a{char}b") != (char in allowed)]
    assert not wrong, f"the skill and the camera parser disagree on {wrong!r}"


@pytest.mark.parametrize("skill", ["uav-manage-cameras", "uav-change-vlm-model", "uav-vision-analytics"])
def test_the_skill_says_the_vlm_never_runs_on_the_npu(skill):
    assert re.search(r"never `?npu`?", SKILL[skill], re.I)


def test_the_parser_refuses_a_vlm_on_the_npu():
    with pytest.raises(REFUSED):
        cc.Captioning(device="npu")


@pytest.mark.parametrize(
    "extra,ok", [({"video": "a.avi"}, True), ({"device": "/dev/video0"}, True), ({}, True), ({"video": "a.avi", "device": "/dev/video0"}, False)]
)
def test_a_camera_has_at_most_one_source(extra, ok):
    with _outcome(ok):
        cc.Camera(id="a", **extra)


def test_the_vlm_skill_says_the_caption_length_is_a_positive_integer():
    assert "positive integer" in validation("uav-change-vlm-model")


@pytest.mark.parametrize("tokens,ok", [(1, True), (70, True), (4096, True), (0, False), (-5, False)])
def test_the_parser_takes_a_positive_integer_caption_length(tokens, ok):
    with _outcome(ok):
        cc.Captioning(max_new_tokens=tokens)


def test_the_caption_interval_the_skill_mentions_is_the_pipelines():
    stated = re.search(r"~(\d+) ?s sampling interval", validation("uav-change-vlm-model"))
    assert stated, "the skill no longer states the caption sampling interval"
    rates = {re.search(r"framerate=1/(\d+)", p["pipeline"]).group(1) for p in STANDALONE if "gvagenai" in p["pipeline"]}
    assert rates == {stated.group(1)}, f"the skill says ~{stated.group(1)} s, the captioning pipelines sample every {rates} s"


def test_every_pipeline_parameter_has_the_type_default_and_bound_the_manage_pipelines_skill_requires():
    text = validation("uav-manage-pipelines")
    assert "DELETE /pipelines/{instance_id}" in text and "32-char hex" in text
    weak = [
        f"{p['name']}.{prop}"
        for config in va.CONFIG_FILES.values()
        for p in va.pipeline_config(config)
        for prop, spec in p["parameters"]["properties"].items()
        if not ("type" in spec and "default" in spec and ("pattern" in spec or "minimum" in spec))
    ]
    assert not weak, weak


# ── evals of the main skill, checked against the standalone application ───────


def test_expected_services_of_the_standalone_stack_exist():
    assert any("px4, mavlink-router, broker, dlstreamer-pipeline-server, metrics-manager and nginx" in e for e in EXPECT["pymavlink-all-devices"])
    services = set(repo.compose_services(repo.VA / "docker-compose-pymavlink.yml"))
    assert {"px4", "mavlink-router", "broker", "dlstreamer-pipeline-server", "metrics-manager", "nginx"} <= services


def test_the_pipeline_manager_rereads_the_file_at_every_arming_and_calls_rest_per_camera():
    assert "active.refresh(force=True, quiet=True)" in MANAGER and "start_cameras(active.plans)" in MANAGER
    assert re.search(r'requests\.post\(\s*f"\{PIPELINE_BASE_URL\}/\{plan\.pipeline\}"', MANAGER), "the manager starts one pipeline per camera over REST"


def test_the_airframe_hook_is_mounted_into_px4_and_the_eval_names_the_pinned_ultralytics():
    compose = repo.text(repo.VA / "docker-compose-pymavlink.yml")
    assert "./10040_sihsim_quadx.post:/opt/px4/etc/init.d-posix/airframes/10040_sihsim_quadx.post" in compose
    pinned = re.search(r"^ultralytics==([\d.]+)", repo.text(repo.VA / "resources/requirements.txt"), re.M)
    assert pinned, "ultralytics is not pinned in resources/requirements.txt"
    assert any(pinned.group(1) in e for e in EXPECT["pymavlink-all-devices"]), "the eval names a different ultralytics version"


def test_the_eval_forbids_a_build_context_outside_the_application():
    """static/test_compose checks that no build context leaves the application folder."""
    assert any("never a sibling repo path" in e for e in EXPECT["pymavlink-all-devices"])


def test_the_realsense_gpu_eval_matches_the_realsense_gpu_pipeline():
    """The eval names model-instance-id=<id>: the pipeline takes it as a parameter, whose default must be that value."""
    gpu = next(p for p in va.pipeline_config("config-pymavlink-realsense") if p["name"] == "uav_camera_gpu")
    assert 'ie-config="GPU_THROUGHPUT_STREAMS=1"' in gpu["pipeline"]
    named = re.search(r"model-instance-id=(\w+)", " ".join(EXPECT["realsense-gpu"]))
    assert named, "the eval does not name a model instance id"
    default = gpu["parameters"]["properties"]["detection_instance_id"]["default"]
    assert default == named.group(1), f"eval expects {named.group(1)}, the pipeline default is {default}"


def test_the_captioning_eval_expects_the_caption_throttle():
    """static/test_pipeline_contract checks that every captioning pipeline has this throttle."""
    assert any("videorate drop-only=true" in e and "framerate=1/5" in e for e in EXPECT["pymavlink-captioning"])


def test_the_negative_eval_is_negative():
    case = next(c for c in EVALS if c["name"] == "cloud-only-negative")
    assert case["should_trigger"] is False and "outside the UAV vision analytics scope" in case["expectations"][0]


# ── ground station skill and VSS tuning skill ─────────────────────────────────


def test_the_minio_length_rules_of_the_skill_are_the_makefiles():
    stated = dict(re.findall(r"^\|\s*`(VSS_MINIO_\w+)`\s*\|\s*length ≥ (\d+)", GS_SKILL, re.M))
    enforced = dict(re.findall(r"\$\$\{#(VSS_MINIO_\w+)\} -lt (\d+)", GS_MAKEFILE))
    assert stated and stated == enforced, f"skill {stated}, Makefile {enforced}"


@pytest.mark.parametrize("model", ["CLIP/clip-vit-b-32", "OpenVINO/yolox_s-int8-ov"])
def test_the_vss_models_the_skill_names_are_the_ones_init_prefills(model):
    assert model in GS_SKILL and model in GS_MAKEFILE


def test_the_device_choices_of_the_skill_are_the_makefiles():
    row = re.search(r"^\|\s*`VSS_INGEST_EMBEDDING_DEVICE`[^|]*\|([^|]*)\|", GS_SKILL, re.M)
    assert row, "the skill has no row for the VSS devices"
    enforced = re.search(r"^\s*((?:[A-Z]+\|)+[A-Z]+)\) ;;", GS_MAKEFILE, re.M)
    assert set(re.findall(r"`([A-Z]+)`", row.group(1))) == set(enforced.group(1).split("|"))


def test_the_public_host_note_is_implemented_in_the_mediamtx_compose_file():
    assert "0.0.0.0" in GS_SKILL and "VIZ_PUBLIC_HOST" in GS_SKILL
    assert "MTX_WEBRTCADDITIONALHOSTS=${VIZ_PUBLIC_HOST:-}" in repo.text(repo.GS / "docker-compose-mediamtx.yml")


@pytest.mark.parametrize("name", ["VSS_SEARCH_MIN_PEAK_SCORE", "VSS_SEARCH_RELATIVE_CUTOFF"])
def test_scores_are_between_0_and_1(name, vss_search):
    assert name in TUNING and 0 <= float(repo.env_example(repo.GS)[name]) <= 1
    assert 0 <= getattr(vss_search, name) <= 1


@pytest.mark.parametrize("name", ["VSS_MAX_RESULTS", "VSS_LIVE_STREAM_MAX_CONCURRENT", "VSS_FRAME_INTERVAL"])
def test_counts_are_positive_integers(name):
    assert name in TUNING and re.fullmatch(r"[1-9]\d*", repo.env_example(repo.GS)[name])


def test_zero_disables_a_relevance_filter(monkeypatch, vss_search):
    results = [
        {"peak_score": 0.01, "source": "live", "host": "h", "camera": "c", "score": 0.5},
        {"peak_score": 0.5, "source": "live", "host": "h", "camera": "c", "score": 0.9},
    ]
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0)
    monkeypatch.setattr(vss_search, "VSS_SEARCH_RELATIVE_CUTOFF", 0)
    assert len(vss_search._filter_and_score([dict(r) for r in results])[0]) == 2
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0.2)
    assert len(vss_search._filter_and_score([dict(r) for r in results])[0]) == 1


def test_the_vss_variables_the_tuning_skill_names_exist_in_the_env_file():
    names = set(re.findall(r"`(VSS_[A-Z_]+|DATAPREP_[A-Z_]+)`", TUNING))
    assert names, "no variables found in the skill"
    known = repo.text(repo.GS / ".env.example") + repo.text(repo.GS / "docker-compose.yml")
    missing = sorted(n for n in names if n not in known)
    assert not missing, f"the tuning skill names variables that neither .env.example nor the compose file know: {missing}"


def test_changing_the_embedding_model_warning_is_backed_by_the_guide():
    guide = repo.text(docs.USER_GUIDE / "uav-vision-analytics/how-to-customize/search-tuning/vss-search-tuning.md")
    assert "VSS_EMBEDDING_MODEL" in guide and "VSS_EMBEDDING_MODEL" in TUNING
