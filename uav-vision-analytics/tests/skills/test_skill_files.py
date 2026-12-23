# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""SK-01..: the agent skills are well formed, find their files and their examples are usable (P10)."""
import ast
import json
import re
from pathlib import Path

import pytest
import yaml

from lib import docs, repo

SKILLS = sorted(p for c in (repo.VA, repo.GS, repo.ROOT / ".github") for p in c.rglob("SKILL.md")
                if not repo.is_skipped(p))
IDS = [docs.relative(p) for p in SKILLS]


def _front_matter(path: Path):
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    assert match, "no YAML front matter (--- ... ---) at the top of the file"
    return yaml.safe_load(match.group(1))


def test_skills_are_found():
    assert len(SKILLS) >= 8, f"found only {IDS}"


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_skill_front_matter(skill):
    meta = _front_matter(skill)
    assert isinstance(meta, dict)
    assert meta.get("name") == skill.parent.name, f"name {meta.get('name')!r} must equal the folder {skill.parent.name!r}"
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", meta["name"]) and len(meta["name"]) <= 64
    description = " ".join(str(meta.get("description", "")).split())
    assert 40 <= len(description) <= 1024, f"description is {len(description)} characters (40..1024)"


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_skill_files_it_mentions_exist(skill):
    text = skill.read_text(encoding="utf-8")
    missing = []
    for match in re.finditer(r"`((?:references|example-prompts|evals|benchmark)/[A-Za-z0-9_./-]+\.(?:md|json))`", text):
        if not (skill.parent / match.group(1)).exists():
            missing.append(match.group(1))
    assert not missing, missing


EVALS = sorted(p for c in (repo.VA,) for p in c.rglob("evals.json") if not repo.is_skipped(p))


@pytest.mark.parametrize("evals", EVALS, ids=[docs.relative(p) for p in EVALS])
def test_evals_are_complete(evals):
    data = json.loads(evals.read_text(encoding="utf-8"))
    cases = data.get("cases") or data.get("evals") or []
    assert cases, "no cases"
    for case in cases:
        assert case.get("expectations") or case.get("expected_output"), f"case {case.get('id')} expects nothing"
        prompt_file = case.get("prompt_file")
        if prompt_file:
            assert (evals.parent.parent / prompt_file).is_file() or (evals.parent / prompt_file).is_file(), prompt_file


def test_skill_expectations_state_the_current_ports():
    """The VA skill lists the ports nginx publishes; it must be the compose truth."""
    data = json.loads((repo.VA / ".github/skills/uav-vision-analytics/evals/evals.json").read_text(encoding="utf-8"))
    text = json.dumps(data)
    published = {"80", "443", "8555", "1883"}
    assert all(port in text for port in published)


REFERENCE_DOCS = [p for p in repo.files(repo.VA, "*.md") if "/.github/skills/" in str(p) and "/references/" in str(p)]


@pytest.mark.parametrize("md", REFERENCE_DOCS, ids=[docs.relative(p) for p in REFERENCE_DOCS])
def test_skill_reference_code_blocks_parse(md):
    bad = []
    for fence in docs.fences(md.read_text(encoding="utf-8")):
        if fence.lang == "python":
            try:
                ast.parse(fence.body)
            except SyntaxError as exc:
                bad.append(f"line {fence.line}: python block: {exc.msg}")
        elif fence.lang == "json" and "..." not in fence.body and "//" not in fence.body:
            try:
                json.loads(fence.body)
            except ValueError as exc:
                bad.append(f"line {fence.line}: json block: {exc}")
        elif fence.lang in ("yaml", "yml") and "..." not in fence.body:
            try:
                list(yaml.safe_load_all(fence.body))
            except yaml.YAMLError as exc:
                bad.append(f"line {fence.line}: yaml block: {str(exc).splitlines()[0]}")
    assert not bad, "\n".join(bad)


LOOPBACK_URL = re.compile(r"(?:https?|rtsp)://(?:localhost|127\.0\.0\.1)(?::(\d+))?(?=[/\"'`)\s]|$)")
# Inside the pipeline-server container the REST server really is at localhost:8081 (the manager and overlay scripts run there).
IN_CONTAINER_PORT = "8081"


def test_skill_examples_do_not_use_localhost_for_the_published_endpoints():
    """nginx and the RTSP/MQTT passthrough bind HOST_IP, so https://localhost and rtsp://localhost:8555 are refused once
    `make init` wrote a LAN address (P10). Use the host's address."""
    bad = []
    for md in docs.md_files(repo.VA, repo.GS):
        if "/skills/" not in str(md) and "/.github/" not in str(md):
            continue
        for number, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            for match in LOOPBACK_URL.finditer(line):
                if match.group(1) != IN_CONTAINER_PORT:
                    bad.append(f"{docs.relative(md)}:{number}: {line.strip()[:90]}")
    assert not bad, "\n".join(bad)


def test_the_loopback_check_sees_the_forms_that_slipped_through():
    for line in ("curl https://localhost/pipelines", "ffplay rtsp://localhost:8555/uav-front", "DLSPS_REST_URL=https://localhost pytest",
                 'REST_BASE = "https://127.0.0.1"'):
        assert LOOPBACK_URL.search(line), line
    assert LOOPBACK_URL.search("PIPELINE_SERVER_URL = \"http://localhost:8081\"").group(1) == IN_CONTAINER_PORT
    assert not LOOPBACK_URL.search("https://<HOST_IP>/pipelines")
