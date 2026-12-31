# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Files, environment variables and ports named in the guides exist in the code."""

import re
from functools import lru_cache

import pytest

from lib import docs, repo

GUIDES = docs.guides()
# Path prefixes of files a guide names; other path-like tokens (URLs, container paths) are not checked.
ROOT_DIRS = (
    "configs/",
    "scripts/",
    "gvapython/",
    "benchmark/",
    "benchmarks/",
    "backend/",
    "infra/",
    "sample-apps/",
    "mcp-server/",
    "skills/",
    "docs/",
    "resources/",
    "docker-compose",
    "uav-vision-analytics/",
    "uav-ground-station/",
)
# Prompts and instructions for coding agents describe the apps an agent generates, not the shipped one.
AGENT_FILES = ("/.github/", "/.claude/", "/skills/", "CLAUDE.md")
# A block introduced as a future or optional feature may name variables that do not exist yet.
SHIPPED_GUIDES = [p for p in GUIDES if not any(part in str(p) for part in AGENT_FILES)]
PROPOSED = re.compile(r"future|coming soon|if using|planned|proposed|not implemented", re.I)
INLINE_CODE = re.compile(r"`([^`\n]+)`")
CREATES = re.compile(r"\b(cp|touch|mv|tee)\s|>>?\s")
READS = re.compile(r"\b(cat|less|nano|vi|vim|cd|source)\b|\./")
TOKEN = re.compile(
    r"(?<![\w/.~$-])((?:\./)?(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.(?:py|sh|yaml|yml|json|conf|md|post|txt|avi|html|js|css)"
    r"|docker-compose[A-Za-z0-9_.-]*\.ya?ml)(?![\w/-])"
)


def _candidates(md, token):
    """Where a file the guide names may be: its own application, the other one, the repository root, the guide's folder."""
    token = token.removeprefix("./")
    return [base / token for base in (repo.COMPONENTS[docs.owner(md)], *repo.COMPONENTS.values(), repo.ROOT, md.parent)]


def _tokens(md):
    """(line, path token, line text) of every file path in inline code and in the code blocks (comment lines aside)."""
    found = []
    for number, line in enumerate(repo.text(md).splitlines(), 1):
        for span in INLINE_CODE.findall(line):
            found += [(number, m.group(1), line) for m in TOKEN.finditer(span)]
    for fence in docs.file_fences(md):
        for offset, line in enumerate(fence.body.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            found += [(fence.line + offset, m.group(1), line) for m in TOKEN.finditer(line)]
    return found


@pytest.mark.parametrize("md", GUIDES, ids=docs.relative)
def test_files_named_in_the_guide_exist(md):
    missing = []
    for number, token, line in _tokens(md):
        if not token.removeprefix("./").startswith(ROOT_DIRS):
            continue
        if docs.is_user_or_generated(token):
            continue
        if CREATES.search(line) and not READS.search(line):
            continue  # the guide creates this file
        if not any(c.exists() for c in _candidates(md, token)):
            missing.append(f"line {number}: {token}")
    assert not missing, "named but not in the repository:\n  " + "\n  ".join(dict.fromkeys(missing))


# ── environment variables ─────────────────────────────────────────────────────

GENERIC_ENV = {
    "PATH",
    "HOME",
    "USER",
    "LD_LIBRARY_PATH",
    "DISPLAY",
    "SHELL",
    "PWD",
    "LANG",
    "TERM",
    "DEBIAN_FRONTEND",
    "PYTHONPATH",
    "VIRTUAL_ENV",
    "XDG_RUNTIME_DIR",
    "DOCKER_HOST",
    "COMPOSE_PROJECT_NAME",
    "COMPOSE_FILE",
    "GST_PLUGIN_PATH",
    "GST_DEBUG",
    "HF_TOKEN",
    "HF_ENDPOINT",
    "HF_HUB_OFFLINE",
    "REQUESTS_CA_BUNDLE",
    "SSL_CERT_FILE",
    "CURL_CA_BUNDLE",
    "OPENVINO_LOG_LEVEL",
    "ACCEPT_LICENSE",
    "INSTANCE_ID",
    "DEVICE",
    "CAMERAS",
    "FC_IP",
    "VENV",
    "SHA",
    "TAG",
    "VERSION",
    "LIBVA_DRIVER_NAME",
    "ZE_ENABLE_ALT_DRIVERS",
    # read by the download_models.sh that `make vlm-model` fetches from the LVC app, not by this repository
    "MODEL_DOWNLOAD_EPHEMERAL_SCRIPT_URL",
}


UPPER_NAME = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)=")
TABLE_NAME = re.compile(r"`([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?:=[^`]*)?`")


@lru_cache(maxsize=1)
def _known_variables():
    """Every UPPER_CASE word of the code and configuration of the components (compose, scripts, backend)."""
    return {name for component in repo.COMPONENTS.values() for _path, content in repo.code_files(component) for name in UPPER_NAME.findall(content)}


def _assigned_variables(md):
    """(line, name) of the variables a guide sets in a code block or lists in a table (blocks about proposed features aside)."""
    found = []
    lines = repo.text(md).splitlines()
    for fence in docs.file_fences(md):
        context = "\n".join(lines[max(0, fence.line - 5) : fence.line + 2])
        if PROPOSED.search(context):
            continue
        for offset, line in enumerate(fence.body.splitlines(), 1):
            match = ASSIGNMENT.match(line)
            if match:
                found.append((fence.line + offset, match.group(1)))
    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith("|"):
            found += [(number, name) for name in TABLE_NAME.findall(line)]
    return found


@pytest.mark.parametrize("md", SHIPPED_GUIDES, ids=docs.relative)
def test_environment_variables_named_in_the_guide_are_read_by_the_code(md):
    known = _known_variables() | GENERIC_ENV
    unknown = [f"line {n}: {v}" for n, v in _assigned_variables(md) if v not in known]
    assert not unknown, "set or tabulated in the guide, read by no compose file, script or backend:\n  " + "\n  ".join(unknown)


# ── the ground-station settings table ─────────────────────────────────────────

GS_CONFIGURATION = docs.GS_GUIDE / "configuration.md"


def _gs_defaults():
    """VAR -> the value a fresh install runs with: .env.example, else the default of a compose file."""
    defaults = {}
    for compose in sorted(repo.GS.glob("docker-compose*.yml")):
        defaults.update(re.findall(r"\$\{([A-Z][A-Z0-9_]*):-([^}]*)\}", repo.text(compose)))
    defaults.update({k: v for k, v in repo.env_example(repo.GS).items() if v})
    return defaults


def _gs_settings_table():
    """(line, names, default values) of each row of the configuration.md settings table."""
    rows = []
    for number, line in enumerate(repo.text(GS_CONFIGURATION).splitlines(), 1):
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]] if line.startswith("|") else []
        names = re.findall(r"`([A-Z][A-Z0-9_]+)`", cells[0]) if len(cells) >= 3 else []
        if names:
            rows.append((number, names, re.findall(r"`([^`]*)`", cells[1].split("(")[0])))
    return rows


def test_ground_station_settings_table_states_the_shipped_defaults():
    defaults, compared, wrong = _gs_defaults(), 0, []
    for number, names, values in _gs_settings_table():
        values = values * len(names) if len(values) == 1 else values
        if len(values) != len(names):
            continue
        for name, value in zip(names, values, strict=True):
            if name in defaults and "..." not in value:
                compared += 1
                if value != defaults[name]:
                    wrong.append(f"line {number}: {name} is `{value}` in the guide, `{defaults[name]}` when installed")
    assert compared >= 20, f"only {compared} defaults compared: the table parsing broke"
    assert not wrong, "\n".join(wrong)


def test_every_ground_station_setting_is_in_the_settings_table():
    documented = {name for _n, names, _v in _gs_settings_table() for name in names}
    missing = sorted(set(repo.env_example(repo.GS)) - documented)
    assert not missing, f"in .env.example but not in {docs.relative(GS_CONFIGURATION)}: {missing}"


# ── shipped helpers are documented ────────────────────────────────────────────


def test_every_shipped_script_is_mentioned_in_a_guide():
    """A script nobody can find in the guides is dead weight (or a missing guide)."""
    text = "\n".join(repo.text(md) for md in docs.md_files())
    mentioned = set(re.findall(r"[\w.-]+\.(?:py|sh)", text))
    missing = []
    for folder in ("scripts", "benchmark"):
        for path in sorted((repo.VA / folder).glob("*")):
            if path.is_file() and not {path.name, path.name.removeprefix("mavlink_")} & mentioned:
                missing.append(f"uav-vision-analytics/{folder}/{path.name}")
    for path in sorted((repo.GS / "scripts").glob("*")):
        if path.name not in text:
            missing.append(f"uav-ground-station/scripts/{path.name}")
    assert not missing, f"not mentioned in any guide: {missing}"
