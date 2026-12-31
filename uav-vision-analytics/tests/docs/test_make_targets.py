# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Every `make <target>` a guide tells the reader to run exists in a Makefile of the product it describes."""

import re
import shlex

import pytest

from lib import docs, repo

GUIDES = docs.guides()
NAMES = {key: path.name for key, path in repo.COMPONENTS.items()}
SHELL_LANGS = {"bash", "sh", "shell", "console", "zsh", ""}
INLINE_MAKE = re.compile(r"`make ([a-z][\w-]*)(?:[^`]*)`")
# Targets of the UAV Mission Compute SDK and of the application's SDK mode, which are being removed.
SDK_MODE_TARGETS = re.compile(r"^(up|down)-(sim|usb|realsense|ethernet)(-.*)?$|^uavsdk-(up|down)$|^logs-infra$|^apps(-.*)?$")

# component -> targets of its top-level Makefile
APP_TARGETS = {key: repo.makefile_targets(path / "Makefile") for key, path in repo.COMPONENTS.items()}
ANY_APP_TARGET = set().union(*APP_TARGETS.values())


def _nearest_makefile_targets(md) -> set:
    """Targets of a Makefile in the guide's own folder tree (the MCP server has its own)."""
    for parent in md.parents:
        if parent in repo.COMPONENTS.values():
            break
        if (parent / "Makefile").is_file():
            return repo.makefile_targets(parent / "Makefile")
    return set()


def _make_targets(command):
    """Targets of every `make ...` call in one shell command line (options, variables and the -C folder aside)."""
    targets = []
    for segment in re.split(r"\s*(?:&&|\|\||;|\|)\s*", re.sub(r"\s+#.*$", "", command)):
        segment = re.sub(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)+", "", segment.strip())  # drop the FOO=bar of `FOO=bar make x`
        if not re.match(r"^(?:sudo\s+)?make(\s|$)", segment):
            continue
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = segment.split()
        tokens = tokens[tokens.index("make") + 1 :]
        for previous, token in zip([None, *tokens], tokens, strict=False):
            if previous in ("-C", "--directory") or token.startswith(("-", "$", "<", ">", "#")) or "=" in token:
                continue
            if re.fullmatch(r"[A-Za-z_][\w-]*", token):
                targets.append(token)
    return targets


def _leaves_the_applications(cd_target):
    """True when a `cd` in a code block goes to a folder outside both applications (another product's commands follow)."""
    return not (
        cd_target in (".", "..", "~")
        or cd_target.startswith(("..", "$"))
        or any(name in cd_target for name in NAMES.values())
        or "federal-and-aerospace" in cd_target
    )


@pytest.mark.parametrize("md", GUIDES, ids=docs.relative)
def test_make_targets_in_the_code_blocks_exist_in_the_makefile_of_their_application(md):
    """A target of the other application is fine when the guide names that application."""
    text = repo.text(md)
    known_here = APP_TARGETS[docs.owner(md)] | _nearest_makefile_targets(md)
    bad = []
    for fence in docs.file_fences(md):
        if fence.lang not in SHELL_LANGS:
            continue
        foreign = False
        for command in docs.commands(fence.body):
            cd = re.match(r"^cd\s+(\S+)", command)
            if cd:
                foreign = _leaves_the_applications(cd.group(1))
                continue
            if foreign:
                continue
            for target in _make_targets(command):
                if SDK_MODE_TARGETS.match(target) or target in known_here:
                    continue
                owners = [k for k in NAMES if target in APP_TARGETS[k]]
                if not owners:
                    bad.append(f"line {fence.line}: `{command[:80]}` -> no target '{target}' in any Makefile")
                elif not any(NAMES[k] in text for k in owners):
                    bad.append(f"line {fence.line}: `make {target}` belongs to {NAMES[owners[0]]} but the guide never says so")
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("md", GUIDES, ids=docs.relative)
def test_inline_make_commands_name_a_real_target(md):
    """Inline `make x` in tables and sentences; `make up-<profile>` is a pattern, not a target."""
    everywhere = ANY_APP_TARGET | _nearest_makefile_targets(md)
    bad = [
        f"line {number}: `make {target}` is not a target of any Makefile"
        for number, line in enumerate(repo.text(md).splitlines(), 1)
        for target in INLINE_MAKE.findall(line)
        if not (target.endswith("-") or target in everywhere or SDK_MODE_TARGETS.match(target))
    ]
    assert not bad, "\n".join(bad)
