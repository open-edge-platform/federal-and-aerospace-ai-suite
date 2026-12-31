# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The agent skills are well formed, find their files and their examples are usable."""

import ast
import json
import re

import pytest
import yaml

from lib import docs, repo

SKILLS = docs.skill_files()
EVALS = sorted(p for root in docs.SKILL_ROOTS for p in root.glob("*/evals/evals.json"))
REFERENCE_DOCS = sorted(p for root in docs.SKILL_ROOTS for p in root.glob("*/references/*.md"))
LOOPBACK_URL = re.compile(r"(?:https?|rtsp)://(?:localhost|127\.0\.0\.1)(?::(\d+))?(?=[/\"'`)\s]|$)")
# Inside the pipeline-server container the REST server really is at localhost:8081 (the manager and overlay scripts run there).
IN_CONTAINER_PORT = "8081"


def _front_matter(path):
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", repo.text(path), re.S)
    assert match, "no YAML front matter (--- ... ---) at the top of the file"
    return yaml.safe_load(match.group(1))


def _python_error(body):
    try:
        ast.parse(body)
    except SyntaxError as exc:
        return exc.msg
    return None


def _json_error(body):
    if "..." in body or "//" in body:  # an elided or commented example
        return None
    try:
        json.loads(body)
    except ValueError as exc:
        return str(exc)
    return None


def _yaml_error(body):
    if "..." in body:
        return None
    try:
        list(yaml.safe_load_all(body))
    except yaml.YAMLError as exc:
        return str(exc).splitlines()[0]
    return None


# fence language -> function returning the parse error of a block or None
BLOCK_PARSERS = {"python": _python_error, "json": _json_error, "yaml": _yaml_error, "yml": _yaml_error}


def test_skills_are_found():
    assert len(SKILLS) >= 8, f"found only {[docs.relative(p) for p in SKILLS]}"


def test_every_skill_folder_has_a_skill_file():
    """An agent only loads a folder with a SKILL.md; a renamed or lost one hides the skill."""
    folders = [d for root in docs.SKILL_ROOTS for d in root.iterdir() if d.is_dir() and not repo.is_skipped(d / "SKILL.md")]
    assert [d for d in folders if not (d / "SKILL.md").is_file()] == []


@pytest.mark.parametrize("skill", SKILLS, ids=docs.relative)
def test_skill_front_matter_names_the_folder_and_describes_the_skill(skill):
    meta = _front_matter(skill)
    assert isinstance(meta, dict)
    assert meta.get("name") == skill.parent.name, f"name {meta.get('name')!r} must equal the folder {skill.parent.name!r}"
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", meta["name"]) and len(meta["name"]) <= 64
    description = " ".join(str(meta.get("description", "")).split())
    assert 40 <= len(description) <= 1024, f"description is {len(description)} characters (40..1024)"


@pytest.mark.parametrize("skill", SKILLS, ids=docs.relative)
def test_the_files_of_its_own_folder_a_skill_mentions_exist(skill):
    mentioned = re.findall(r"`((?:references|example-prompts|evals|benchmark)/[A-Za-z0-9_./-]+\.(?:md|json))`", repo.text(skill))
    missing = [name for name in mentioned if not (skill.parent / name).exists()]
    assert not missing, missing


@pytest.mark.parametrize("evals", EVALS, ids=docs.relative)
def test_every_eval_case_expects_something_and_its_prompt_file_has_content(evals):
    data = repo.load_json(evals)
    cases = data.get("cases") or data.get("evals") or []
    assert cases, "no cases"
    for case in cases:
        assert case.get("expectations") or case.get("expected_output"), f"case {case.get('id')} expects nothing"
        prompt_file = case.get("prompt_file")
        if prompt_file:
            found = [p for p in (evals.parent.parent / prompt_file, evals.parent / prompt_file) if p.is_file()]
            assert found and repo.text(found[0]).strip(), f"{prompt_file} is missing or empty"


def test_the_main_skill_evals_name_the_ports_nginx_publishes():
    text = json.dumps(repo.load_json(repo.VA / ".github/skills/uav-vision-analytics/evals/evals.json"))
    published = {hp for svc, _ip, hp, _cp, _proto in repo.published_ports(repo.VA / "docker-compose-pymavlink.yml") if svc == "nginx"}
    assert published, "nginx publishes no port"
    missing = sorted(port for port in published if not re.search(rf"(?<![\d.]){port}(?![\d.])", text))
    assert not missing, f"the evals do not name nginx's port(s) {missing}"


@pytest.mark.parametrize("md", REFERENCE_DOCS, ids=docs.relative)
def test_skill_reference_code_blocks_parse(md):
    bad = [
        f"line {fence.line}: {fence.lang} block: {error}"
        for fence in docs.file_fences(md)
        if fence.lang in BLOCK_PARSERS and (error := BLOCK_PARSERS[fence.lang](fence.body))
    ]
    assert not bad, "\n".join(bad)


def test_skill_examples_do_not_use_localhost_for_the_published_endpoints():
    """nginx and the RTSP/MQTT passthrough bind HOST_IP, so https://localhost and rtsp://localhost:8555 are refused once
    `make init` wrote a LAN address. The examples use the host's address."""
    bad = [
        f"{docs.relative(md)}:{number}: {line.strip()[:90]}"
        for md in docs.md_files()
        if "/skills/" in str(md) or "/.github/" in str(md)
        for number, line in enumerate(repo.text(md).splitlines(), 1)
        for match in LOOPBACK_URL.finditer(line)
        if match.group(1) != IN_CONTAINER_PORT
    ]
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize(
    "line,port",
    [
        ("curl https://localhost/pipelines", None),
        ("ffplay rtsp://localhost:8555/uav-front", "8555"),
        ("DLSPS_REST_URL=https://localhost pytest", None),
        ('REST_BASE = "https://127.0.0.1"', None),
        ('PIPELINE_SERVER_URL = "http://localhost:8081"', IN_CONTAINER_PORT),
    ],
)
def test_the_loopback_check_sees_the_forms_that_slipped_through(line, port):
    match = LOOPBACK_URL.search(line)
    assert match and match.group(1) == port


def test_the_loopback_check_ignores_a_placeholder_host():
    assert not LOOPBACK_URL.search("https://<HOST_IP>/pipelines")
