# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""DC-08..10: files, environment variables and ports named in the guides exist in the code."""
import re
from functools import lru_cache
from pathlib import Path

import pytest

from lib import docs, repo

DOCS = docs.md_files(repo.VA, repo.GS)
IDS = [docs.relative(p) for p in DOCS]
# Guides of other products are left out here, not skipped at run time.
GUIDES = [p for p in DOCS if not docs.is_foreign(p)]
GUIDE_IDS = [docs.relative(p) for p in GUIDES]
ROOT_DIRS = ("configs/", "scripts/", "gvapython/", "benchmark/", "benchmarks/", "backend/", "infra/", "sample-apps/",
             "mcp-server/", "skills/", "docs/", "resources/", "docker-compose", "uav-vision-analytics/", "uav-ground-station/")
FOREIGN_GUIDES = docs.FOREIGN_GUIDES
# Prompts and instructions for coding agents describe the apps an agent generates, not the shipped one.
AGENT_FILES = ("/.github/", "/.claude/", "/skills/", "CLAUDE.md")
# A block introduced as a future or optional feature may name variables that do not exist yet.
SHIPPED_GUIDES = [p for p in GUIDES if not any(part in str(p) for part in AGENT_FILES)]
PROPOSED = re.compile(r"future|coming soon|if using|planned|proposed|not implemented", re.I)
TOKEN = re.compile(r"(?<![\w/.~$-])((?:\./)?(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.(?:py|sh|yaml|yml|json|conf|md|post|txt|avi|html|js|css)"
                   r"|docker-compose[A-Za-z0-9_.-]*\.ya?ml)(?![\w/-])")


def _own(md):
    if "/docs/user-guide/uav-ground-station/" in str(md):
        return repo.GS
    return next(path for path in repo.COMPONENTS.values() if path in md.parents)


def _candidates(md, token):
    token = token.removeprefix("./")
    bases = [_own(md), *repo.COMPONENTS.values(), repo.ROOT, md.parent]
    return [base / token for base in bases]


def _tokens(md):
    text = md.read_text(encoding="utf-8")
    found = []
    for number, line in enumerate(docs.prose(text).splitlines(), 1):       # prose() blanks inline code, so use raw lines
        pass
    for number, line in enumerate(text.splitlines(), 1):
        for span in re.findall(r"`([^`\n]+)`", line):
            found += [(number, m.group(1), line) for m in TOKEN.finditer(span)]
    for fence in docs.fences(text):
        for offset, line in enumerate(fence.body.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            found += [(fence.line + offset, m.group(1), line) for m in TOKEN.finditer(line)]
    return found


@pytest.mark.parametrize("md", GUIDES, ids=GUIDE_IDS)
def test_files_named_in_the_guide_exist(md):
    missing = []
    for number, token, line in _tokens(md):
        if not token.removeprefix("./").startswith(ROOT_DIRS):
            continue
        if docs.is_user_or_generated(token):
            continue
        if re.search(r"\b(cp|touch|mv|tee|>|>>)\s", line) and not re.search(r"\b(cat|less|nano|vi|vim|cd|source|\./)", line):
            continue                                                # the guide creates this file
        if not any(c.exists() for c in _candidates(md, token)):
            missing.append(f"line {number}: {token}")
    assert not missing, "named but not in the repository:\n  " + "\n  ".join(dict.fromkeys(missing))


# ── environment variables ─────────────────────────────────────────────────────

GENERIC_ENV = {"PATH", "HOME", "USER", "LD_LIBRARY_PATH", "DISPLAY", "SHELL", "PWD", "LANG", "TERM", "DEBIAN_FRONTEND",
               "PYTHONPATH", "VIRTUAL_ENV", "XDG_RUNTIME_DIR", "DOCKER_HOST", "COMPOSE_PROJECT_NAME", "COMPOSE_FILE",
               "GST_PLUGIN_PATH", "GST_DEBUG", "HF_TOKEN", "HF_ENDPOINT", "HF_HUB_OFFLINE", "REQUESTS_CA_BUNDLE",
               "SSL_CERT_FILE", "CURL_CA_BUNDLE", "OPENVINO_LOG_LEVEL", "ACCEPT_LICENSE", "INSTANCE_ID", "DEVICE",
               "CAMERAS", "FC_IP", "VENV", "SHA", "TAG", "VERSION", "LIBVA_DRIVER_NAME", "ZE_ENABLE_ALT_DRIVERS",
               # read by the download_models.sh that `make vlm-model` fetches from the LVC app, not by this repository
               "MODEL_DOWNLOAD_EPHEMERAL_SCRIPT_URL"}


@lru_cache(maxsize=1)
def _known_variables():
    """Every UPPER_CASE word that appears in a non-guide file of the three components (compose, scripts, code)."""
    known = set()
    for component in repo.COMPONENTS.values():
        for path in repo.files(component, "*"):
            if path.suffix in (".md", ".avi", ".png", ".jpg", ".svg", ".gif", ".pyc") or path.stat().st_size > 1_500_000:
                continue
            if "/docs/" in str(path) or "/skills/" in str(path) or "/.github/" in str(path) or "/.claude/" in str(path):
                continue
            try:
                known |= set(re.findall(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b", path.read_text(encoding="utf-8")))
            except (UnicodeDecodeError, OSError):
                continue
    return known


def _assigned_variables(md):
    text = md.read_text(encoding="utf-8")
    found = []
    lines = text.splitlines()
    for fence in docs.fences(text):
        context = "\n".join(lines[max(0, fence.line - 5):fence.line + 2])
        if PROPOSED.search(context):
            continue
        for offset, line in enumerate(fence.body.splitlines(), 1):
            match = re.match(r"^\s*(?:export\s+)?([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)=", line)
            if match:
                found.append((fence.line + offset, match.group(1)))
    for number, line in enumerate(text.splitlines(), 1):
        for span in re.findall(r"`([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?:=[^`]*)?`", line):
            if line.lstrip().startswith("|"):
                found.append((number, span))
    return found


@pytest.mark.parametrize("md", SHIPPED_GUIDES, ids=[docs.relative(p) for p in SHIPPED_GUIDES])
def test_environment_variables_named_in_the_guide_are_read_by_the_code(md):
    known = _known_variables() | GENERIC_ENV
    unknown = [f"line {n}: {v}" for n, v in _assigned_variables(md) if v not in known]
    assert not unknown, "set or tabulated in the guide, read by no compose file, script or backend:\n  " + "\n  ".join(unknown)


# ── ports ─────────────────────────────────────────────────────────────────────

def test_ground_station_guide_ports_match_the_env_example():
    env = repo.env_keys(repo.GS / ".env.example")
    text = (repo.VA / "docs/user-guide/uav-ground-station/configuration.md").read_text(encoding="utf-8")
    for var in ("VIZ_PORT", "MEDIAMTX_WEBRTC_PORT", "VSS_MANAGER_PORT"):
        match = re.search(rf"`{var}`[^\n|]*\|\s*`?(\d+)`?", text)
        if match:
            assert match.group(1) == env[var], f"configuration.md says {var} defaults to {match.group(1)}, .env.example {env[var]}"


# ── shipped helpers are documented ────────────────────────────────────────────

def test_every_shipped_script_is_mentioned_in_a_guide():
    """A script nobody can find in the guides is dead weight (or a missing guide)."""
    text = "\n".join(md.read_text(encoding="utf-8") for md in DOCS)
    missing = []
    for folder in ("scripts", "benchmark"):
        for path in sorted((repo.VA / folder).glob("*")):
            if path.is_file() and not {path.name, path.name.removeprefix("mavlink_")} & set(re.findall(r"[\w.-]+\.(?:py|sh)", text)):
                missing.append(f"uav-vision-analytics/{folder}/{path.name}")
    for path in sorted((repo.GS / "scripts").glob("*")):
        if path.name not in text:
            missing.append(f"uav-ground-station/scripts/{path.name}")
    assert not missing, f"not mentioned in any guide: {missing}"
