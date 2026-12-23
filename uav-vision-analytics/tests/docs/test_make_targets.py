# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""DC-02: every `make <target>` a guide tells the reader to run exists in a Makefile of the product it describes."""
import re
import shlex
from pathlib import Path

import pytest

from lib import docs, repo

DOCS = docs.md_files(repo.VA, repo.GS)
IDS = [docs.relative(p) for p in DOCS]
# Guides of other products are left out here, not skipped at run time.
GUIDES = [p for p in DOCS if not docs.is_foreign(p)]
GUIDE_IDS = [docs.relative(p) for p in GUIDES]
NAMES = {"va": "uav-vision-analytics", "gs": "uav-ground-station"}
SHELL_LANGS = {"bash", "sh", "shell", "console", "zsh", ""}
# Guides about other products (the Edge AI packages) run their own Makefiles.
FOREIGN_GUIDES = ("docs/user-guide/infrastructure/", "benchmarking/run-edge-benchmarks.md", "install-oep-sdks.md",
                  "infrastructure-setup.md")

# Targets of the UAV Mission Compute SDK and of the application's SDK mode, which are being removed.
SDK_MODE_TARGETS = re.compile(r"^(up|down)-(sim|usb|realsense|ethernet)(-.*)?$|^uavsdk-(up|down)$|^logs-infra$|^apps(-.*)?$")

_ROOT_TARGETS = {key: repo.makefile_targets(path / "Makefile") for key, path in repo.COMPONENTS.items()}


def _own_component(md: Path) -> str:
    """The product a guide describes: VA keeps the ground-station guides in its docs tree."""
    if "/docs/user-guide/uav-ground-station/" in str(md):
        return "gs"
    for key, path in repo.COMPONENTS.items():
        if path in md.parents:
            return key
    raise AssertionError(md)


def _nearest_makefile_targets(md: Path) -> set:
    """Targets of a Makefile in the guide's own folder tree (the MCP server has its own)."""
    for parent in md.parents:
        if parent in repo.COMPONENTS.values():
            break
        if (parent / "Makefile").is_file():
            return repo.makefile_targets(parent / "Makefile")
    return set()


def _make_calls(command):
    """(targets, directory hint) for each `make ...` call in one shell command line."""
    calls = []
    command = re.sub(r"\s+#.*$", "", command)
    for segment in re.split(r"\s*(?:&&|\|\||;|\|)\s*", command):
        segment = segment.strip()
        segment = re.sub(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)+", "", segment)       # FOO=bar make x
        if not re.match(r"^(?:sudo\s+)?make(\s|$)", segment):
            continue
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = segment.split()
        tokens = tokens[tokens.index("make") + 1:]
        targets, directory, skip = [], None, False
        for i, token in enumerate(tokens):
            if skip:
                skip = False
                continue
            if token in ("-C", "--directory"):
                directory = tokens[i + 1] if i + 1 < len(tokens) else None
                skip = True
            elif token.startswith("-") or "=" in token or token.startswith(("$", "<", ">", "#")):
                continue
            elif re.fullmatch(r"[A-Za-z_][\w-]*", token):
                targets.append(token)
        calls.append((targets, directory))
    return calls


def _mentions(text, key):
    return NAMES[key] in text


@pytest.mark.parametrize("md", GUIDES, ids=GUIDE_IDS)
def test_make_targets_in_the_guide_exist(md):
    own = _own_component(md)
    text = md.read_text(encoding="utf-8")
    known_here = _ROOT_TARGETS[own] | _nearest_makefile_targets(md)
    everywhere = set().union(*_ROOT_TARGETS.values()) | known_here
    bad = []
    for fence in docs.fences(text):
        if fence.lang not in SHELL_LANGS:
            continue
        foreign = False
        for command in docs.commands(fence.body):
            cd = re.match(r"^cd\s+(\S+)", command)
            if cd:
                where = cd.group(1)
                foreign = not (where in (".", "..", "~") or where.startswith(("..", "$")) or
                               any(name in where for name in NAMES.values()) or "federal-and-aerospace" in where)
                continue
            if foreign:
                continue
            for targets, _directory in _make_calls(command):
                for target in targets:
                    if SDK_MODE_TARGETS.match(target):
                        continue
                    if target not in everywhere:
                        bad.append(f"line {fence.line}: `{command[:80]}` -> no target '{target}' in any Makefile")
                    elif target not in known_here:
                        owners = [k for k in NAMES if target in _ROOT_TARGETS[k]]
                        if not any(_mentions(text, k) for k in owners):
                            bad.append(f"line {fence.line}: `make {target}` belongs to {NAMES[owners[0]]} but the guide "
                                       f"never says so")
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("md", GUIDES, ids=GUIDE_IDS)
def test_make_in_running_text_names_a_real_target(md):
    """Inline `make x` outside code blocks (tables, sentences)."""
    everywhere = set().union(*_ROOT_TARGETS.values()) | _nearest_makefile_targets(md)
    bad = []
    for number, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
        for match in re.finditer(r"`make ([a-z][\w-]*)(?:[^`]*)`", line):
            target = match.group(1)
            if target.endswith("-") or target in everywhere or SDK_MODE_TARGETS.match(target):      # `make up-<profile>` is a pattern, not a target
                continue
            bad.append(f"line {number}: `make {target}` is not a target of any Makefile")
    assert not bad, "\n".join(bad)
