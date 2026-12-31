# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Every file a skill sends the agent to exists, written as a path an agent at the repository root can follow.

The agent runs at the repository root (the folder that holds uav-vision-analytics/ and uav-ground-station/, also the root
of the unzipped package), so a guide is named from there: `uav-vision-analytics/docs/user-guide/...`.
"""

import re

import pytest

from lib import docs, repo

SKILL_DIRS = [p.parent for p in docs.skill_files()]
SUFFIXES = (".md", ".py", ".sh", ".yaml", ".yml", ".json", ".conf", ".html", ".js", ".example")
APP_FOLDERS = ("uav-vision-analytics/", "uav-ground-station/", "uav-mission-compute-sdk/")
# Relative to an application folder.
APP_DIRS = ("configs/", "scripts/", "gvapython/", "backend/", "benchmark/", "docker-compose", "resources/", "infra/", ".github/")
# Relative to the skill's own folder.
SKILL_PARTS = ("references/", "example-prompts/", "evals/", "assets/")
TOKEN = re.compile(
    r"(?<![\w/.~$-])((?:\.\./)*(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+(?:" + "|".join(re.escape(s) for s in SUFFIXES) + r"))"
    r"(#[A-Za-z0-9_-]+)?(?![\w/-])"
)


def _text_files(skill_dir):
    """The files of the skill an agent reads (instructions, references, prompts, evals)."""
    return sorted(p for p in skill_dir.rglob("*") if p.is_file() and p.suffix in (".md", ".json", ".txt") and p.name != "evals.json.license")


def _resolve(token, source, skill_dir):
    """The file the token names, or None. Guides and app folders are named from the repository root."""
    token = token.removeprefix("./")
    if token.startswith("../"):
        return (source.parent / token).resolve()
    if token.startswith(APP_FOLDERS):
        return repo.ROOT / token
    if token.startswith(SKILL_PARTS):
        return skill_dir / token
    return None  # app-relative (configs/..., scripts/...): see _app_relative


def _app_relative(token, skill_dir):
    """Where an application-relative path may be: the skill's own application first, then either one."""
    own = repo.GS if repo.GS in skill_dir.parents else repo.VA
    return [base / token for base in (own, *repo.COMPONENTS.values())]


def _references(skill_dir):
    """(source file, line, path token, anchor) of every path a skill names, user and generated files aside."""
    for source in _text_files(skill_dir):
        for number, line in enumerate(repo.text(source).splitlines(), 1):
            for match in TOKEN.finditer(line):
                token = match.group(1)
                if docs.is_user_or_generated(token) or ("/tmp/" in line and token.startswith("tmp/")):
                    continue
                yield source, number, token, (match.group(2) or "")[1:]


def _problems(skill_dir):
    """A message for every path of the skill that names no file (or no heading) from where the agent runs."""
    problems = []
    for source, number, token, anchor in _references(skill_dir):
        where = f"{docs.relative(source)}:{number}"
        bare = token.removeprefix("./")
        if bare.startswith("docs/user-guide/"):
            problems.append(
                f"{where}: `{token}` names no file from the repository root; start it with the application folder (uav-vision-analytics/docs/user-guide/...)"
            )
            continue
        target = _resolve(token, source, skill_dir)
        if target is None:
            if not bare.startswith(APP_DIRS):
                continue
            if not any(c.exists() for c in _app_relative(bare, skill_dir)):
                problems.append(f"{where}: `{token}` exists in no application folder")
            continue
        if not target.exists():
            problems.append(f"{where}: `{token}` does not exist")
        elif anchor and target.suffix == ".md" and anchor not in docs.file_anchors(target):
            problems.append(f"{where}: `{token}#{anchor}` has no such heading")
    return problems


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=docs.relative)
def test_every_file_a_skill_names_exists_from_the_repository_root(skill_dir):
    problems = _problems(skill_dir)
    assert not problems, "\n" + "\n".join(dict.fromkeys(problems))


def test_the_path_check_reports_a_guide_without_its_application_folder_a_missing_heading_and_a_missing_guide(tmp_path):
    skill = tmp_path / "uav-vision-analytics" / ".github" / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "`docs/user-guide/how-to-customize/pipeline-management/manage-pipelines.md`\n"
        "`uav-vision-analytics/docs/user-guide/uav-vision-analytics/troubleshooting.md#no-such-heading`\n"
        "`uav-vision-analytics/docs/user-guide/uav-vision-analytics/no-such-guide.md`\n"
    )
    problems = _problems(skill)
    assert len(problems) == 3, problems
    assert "names no file" in problems[0] and "no such heading" in problems[1] and "does not exist" in problems[2]
