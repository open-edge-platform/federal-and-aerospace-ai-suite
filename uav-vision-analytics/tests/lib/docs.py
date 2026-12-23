# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Markdown helpers for the guides: code fences, links, anchors and shell commands."""
import re
from dataclasses import dataclass
from pathlib import Path

from . import repo

_FENCE_OPEN = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([\w+-]*)\s*(.*)$")


@dataclass
class Fence:
    lang: str
    body: str
    line: int           # 1-based line of the opening fence
    info: str = ""


def md_files(*components) -> list:
    out = []
    for component in components:
        out += repo.files(component, "*.md")
    return out


def fences(text: str) -> list:
    """Fenced code blocks, in order."""
    result, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        match = _FENCE_OPEN.match(lines[i])
        if not match:
            i += 1
            continue
        marker, lang, info, start = match.group(2), match.group(3).lower(), match.group(4), i + 1
        body = []
        i += 1
        while i < len(lines) and not re.match(rf"^\s*{re.escape(marker[0])}{{{len(marker)},}}\s*$", lines[i]):
            body.append(lines[i])
            i += 1
        result.append(Fence(lang, "\n".join(body), start, info))
        i += 1
    return result


def prose(text: str) -> str:
    """The text with code fences and inline code blanked, line numbers unchanged."""
    out, in_fence, marker = [], False, ""
    for line in text.splitlines():
        match = _FENCE_OPEN.match(line)
        if not in_fence and match:
            in_fence, marker = True, match.group(2)[0]
            out.append("")
            continue
        if in_fence:
            if re.match(rf"^\s*{re.escape(marker)}{{3,}}\s*$", line):
                in_fence = False
            out.append("")
            continue
        out.append(re.sub(r"`[^`\n]*`", "``", line))
    return "\n".join(out)


_LINK = re.compile(r"!?\[(?:[^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_REF_DEF = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)", re.M)


def links(text: str) -> list:
    """(line, target) for inline links, images and reference definitions outside code."""
    found = []
    for number, line in enumerate(prose(text).splitlines(), 1):
        for match in _LINK.finditer(line):
            found.append((number, match.group(1)))
        ref = _REF_DEF.match(line)
        if ref:
            found.append((number, ref.group(1)))
    return found


def slugify(heading: str) -> str:
    """GitHub style anchor of a heading."""
    text = re.sub(r"`", "", heading.strip().lower())
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[^\w\- ]", "", text, flags=re.UNICODE)
    return text.replace(" ", "-")


def anchors(text: str) -> set:
    found, seen = set(), {}
    in_fence = False
    for line in text.splitlines():
        if _FENCE_OPEN.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
        if match:
            slug = slugify(match.group(1))
            count = seen.get(slug, 0)
            seen[slug] = count + 1
            found.add(slug if count == 0 else f"{slug}-{count}")
        found.update(re.findall(r'<a\s+(?:name|id)="([^"]+)"', line))
    return found


def commands(body: str) -> list:
    """Logical shell commands of a fenced block: continuation lines joined, comments and prompts removed."""
    result, current = [], ""
    for raw in body.splitlines():
        line = raw.rstrip()
        if not current and (not line.strip() or line.lstrip().startswith("#")):
            continue
        line = re.sub(r"^\s*\$\s+", "", line) if not current else line
        if line.endswith("\\"):
            current += line[:-1].strip() + " "
            continue
        current += line.strip()
        result.append(current)
        current = ""
    if current:
        result.append(current)
    return result


def relative(path: Path) -> str:
    try:
        return str(path.relative_to(repo.ROOT))
    except ValueError:
        return str(path)


# Pages about other products or the SDK integration that sit in the Vision Analytics guide folder; their links and
# references are not the standalone applications' to keep.
FOREIGN_GUIDES = ("docs/user-guide/infrastructure/", "benchmarking/run-edge-benchmarks.md", "install-oep-sdks.md",
                  "infrastructure-setup.md", "use-dlstreamer-coding-agent.md")


def is_foreign(path) -> bool:
    return any(part in str(path) for part in FOREIGN_GUIDES)


# Created by the user or by a build/run, so a guide or skill may name them before they exist.
GENERATED = ("resources/models", "resources/ov_models", "resources/venv", "resources/videos/", "configs/nginx/ssl",
             "benchmark/results", "benchmarks/results", ".cache", "configs/certs", "configs/devices", "reports/", ".venv")
# A placeholder anywhere in the token, or a file name that is the user's own (my-cameras.yaml). The hint is matched against
# the file name only: matching the whole path skipped every guide under how-to-customize/.
PLACEHOLDER = re.compile(r"(<|\*|\{|\$|\.\.\.)")
USER_FILE_HINT = re.compile(r"^(my[-_]|your|custom|example|new[-_]|sample[-_]?config)", re.I)


def is_user_or_generated(token: str) -> bool:
    return bool(PLACEHOLDER.search(token) or USER_FILE_HINT.search(token.rsplit("/", 1)[-1]) or any(g in token for g in GENERATED))
