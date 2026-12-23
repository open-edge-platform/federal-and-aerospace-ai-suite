# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""SK-20..: every file a skill sends the agent to exists, with the path written the way an agent can follow it.

A skill says "read this file in the target repo first". The agent runs at the repository root (the folder that holds
uav-vision-analytics/ and uav-ground-station/, also the root of the unzipped package), so a guide is named from that root:
`uav-vision-analytics/docs/user-guide/uav-vision-analytics/troubleshooting.md#pipelines`. A path such as
`docs/user-guide/how-to-guides/troubleshooting.md` names no file from there; it used to pass because the guide test treated
"how-to-customize" as a user's own file ("custom").
"""
import re
from pathlib import Path

import pytest

from lib import docs, repo

SKILL_DIRS = sorted(p.parent for c in (repo.VA, repo.GS) for p in c.rglob("SKILL.md") if not repo.is_skipped(p))
IDS = [docs.relative(p) for p in SKILL_DIRS]
SUFFIXES = (".md", ".py", ".sh", ".yaml", ".yml", ".json", ".conf", ".html", ".js", ".example")
APP_FOLDERS = ("uav-vision-analytics/", "uav-ground-station/", "uav-mission-compute-sdk/")
# Relative to the skill's own folder.
SKILL_PARTS = ("references/", "example-prompts/", "evals/", "assets/")
TOKEN = re.compile(r"(?<![\w/.~$-])((?:\.\./)*(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+(?:" + "|".join(re.escape(s) for s in SUFFIXES) + r"))"
                   r"(#[A-Za-z0-9_-]+)?(?![\w/-])")


def _text_files(skill_dir):
    return sorted(p for p in skill_dir.rglob("*") if p.is_file() and p.suffix in (".md", ".json", ".txt") and p.name != "evals.json.license")


def _own_app(skill_dir):
    return repo.GS if repo.GS in skill_dir.parents else repo.VA


def _resolve(token, source, skill_dir):
    """The file the token names, or None. Guides and app folders are named from the repository root."""
    token = token.removeprefix("./")
    if token.startswith("../"):
        return (source.parent / token).resolve()
    if token.startswith(APP_FOLDERS):
        return repo.ROOT / token
    if token.startswith(SKILL_PARTS):
        return skill_dir / token
    return None          # app-relative (configs/..., scripts/...): see _app_relative


def _app_relative(token, skill_dir):
    return [base / token for base in (_own_app(skill_dir), *repo.COMPONENTS.values())]


def _references(skill_dir):
    for source in _text_files(skill_dir):
        for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            for match in TOKEN.finditer(line):
                token = match.group(1)
                if docs.is_user_or_generated(token) or "/tmp/" in line and token.startswith("tmp/"):
                    continue
                yield source, number, token, (match.group(2) or "")[1:]


def _problems(skill_dir):
    problems = []
    for source, number, token, anchor in _references(skill_dir):
        where = f"{docs.relative(source)}:{number}"
        bare = token.removeprefix("./")
        if bare.startswith("docs/user-guide/"):
            problems.append(f"{where}: `{token}` names no file from the repository root; start it with the application folder "
                            f"(uav-vision-analytics/docs/user-guide/...)")
            continue
        target = _resolve(token, source, skill_dir)
        if target is None:
            if not bare.startswith(("configs/", "scripts/", "gvapython/", "backend/", "benchmark/", "docker-compose", "resources/", "infra/")):
                continue
            if not any(c.exists() for c in _app_relative(bare, skill_dir)):
                problems.append(f"{where}: `{token}` exists in no application folder")
            continue
        if not target.exists():
            problems.append(f"{where}: `{token}` does not exist")
        elif anchor and target.suffix == ".md" and anchor not in docs.anchors(target.read_text(encoding="utf-8")):
            problems.append(f"{where}: `{token}#{anchor}` has no such heading")
    return problems


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=IDS)
def test_every_file_a_skill_names_exists_from_the_repository_root(skill_dir):
    problems = _problems(skill_dir)
    assert not problems, "\n" + "\n".join(dict.fromkeys(problems))


def test_the_path_check_is_not_blind_to_the_old_wrong_paths(tmp_path):
    """Negative: the shape that used to slip through is reported (docs/... without the application folder, a missing anchor)."""
    skill = tmp_path / "uav-vision-analytics" / ".github" / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("`docs/user-guide/how-to-customize/pipeline-management/manage-pipelines.md`\n"
                                    "`uav-vision-analytics/docs/user-guide/uav-vision-analytics/troubleshooting.md#no-such-heading`\n"
                                    "`uav-vision-analytics/docs/user-guide/uav-vision-analytics/no-such-guide.md`\n")
    problems = _problems(skill)
    assert len(problems) == 3, problems
    assert "names no file" in problems[0] and "no such heading" in problems[1] and "does not exist" in problems[2]
