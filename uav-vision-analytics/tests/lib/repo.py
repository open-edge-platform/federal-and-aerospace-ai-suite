# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Where the applications are, and cached readers for their files, Makefiles, compose files and .env files."""

import copy
import fnmatch
import json
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

import yaml

# tests/ lives inside uav-vision-analytics/, so the repository root is three folders up.
ROOT = Path(os.environ.get("UAV_SUITE_ROOT") or Path(__file__).resolve().parents[3]).resolve()
VA = ROOT / "uav-vision-analytics"
GS = ROOT / "uav-ground-station"
COMPONENTS = {"va": VA, "gs": GS}
# The compose files each application ships (the SDK-mode file of VA is left out like every SDK-mode file).
COMPOSE_FILES = {
    "va": ("docker-compose-pymavlink.yml",),
    "gs": ("docker-compose.yml", "docker-compose-mediamtx.yml", "docker-compose-vss.yml"),
}

# Folders that hold generated or third-party content, never guides or sources.
SKIP_DIRS = frozenset({".cache", "resources", "node_modules", ".venv", "venv", ".git", "__pycache__", "tests", "reports"})
# Files of the UAV Mission Compute SDK mode, which is being removed.
SDK_MODE_NAMES = ("switch-deployment-mode.md", "uav-sdk-apps-skill.md")
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def is_skipped(path, base: Path = ROOT) -> bool:
    """True for generated, third-party or SDK-mode files; only the part of the path below `base` is looked at."""
    path = Path(path)
    try:
        parts = path.relative_to(base).parts[:-1]
    except ValueError:
        parts = path.parts[:-1]
    return bool(SKIP_DIRS.intersection(parts)) or "uavsdk" in path.name or path.name in SDK_MODE_NAMES


@lru_cache(maxsize=None)
def _visible(component: Path):
    """Paths (relative to the component) git would track; None outside a git checkout (e.g. an unzipped package).

    Local deployment state (.env, generated TLS keys, models) is git-ignored, so it never reaches a PR or a ZIP and
    must not make a source-hygiene test fail on one machine and pass on another.
    """
    try:
        out = subprocess.run(["git", "-C", str(component), "ls-files", "-co", "--exclude-standard", "-z", "."], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return tuple(n for n in out.stdout.decode().split("\0") if n) if out.returncode == 0 else None


@lru_cache(maxsize=None)
def _tree(component: Path) -> tuple:
    """Every non-skipped file of the component, sorted."""
    visible = _visible(component)
    if visible is not None:
        found = (component / name for name in visible)
    else:
        found = []
        for folder, dirs, names in os.walk(component):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            found += [Path(folder) / name for name in names]
    return tuple(sorted(p for p in found if p.is_file() and not is_skipped(p, component)))


def files(component: Path, pattern: str = "*") -> list:
    """Files of the component whose name matches the glob `pattern`, without generated, git-ignored or third-party ones."""
    return [p for p in _tree(Path(component)) if fnmatch.fnmatchcase(p.name, pattern)]


def _stamp(path: Path) -> tuple:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


@lru_cache(maxsize=None)
def _read(path: Path, stamp: tuple):
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        return exc


def text(path: Path) -> str:
    """UTF-8 content of the file, cached until the file changes; raises OSError or UnicodeDecodeError like read_text."""
    path = Path(path)
    content = _read(path, _stamp(path))
    if isinstance(content, Exception):
        raise content
    return content


BINARY_SUFFIXES = frozenset({".avi", ".mp4", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pyc", ".bin", ".xml", ".pdf", ".zip"})


def text_files(component: Path, max_bytes: int = 2_000_000) -> list:
    """(path, content) of every text source of the component (no media, models or files above `max_bytes`)."""
    found = []
    for path in files(component):
        if path.suffix.lower() in BINARY_SUFFIXES or path.stat().st_size > max_bytes:
            continue
        try:
            found.append((path, text(path)))
        except (UnicodeDecodeError, OSError):
            continue
    return found


# Folders of guides and agent instructions: their words are prose, not settings the code reads.
NON_CODE_PARTS = ("/docs/", "/.github/", "/.claude/", "/skills/")


def code_files(component: Path) -> list:
    """(path, content) of the text sources of the component that are code or configuration (no guides, skills or agent files)."""
    return [(p, content) for p, content in text_files(component) if p.suffix != ".md" and not any(part in str(p) for part in NON_CODE_PARTS)]


# ── Makefile ──────────────────────────────────────────────────────────────────

_TARGET = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*(?:[ \t]+[A-Za-z0-9_][A-Za-z0-9_.-]*)*)[ \t]*:(?!=)(?!\s*=)")
_HELP_TARGET = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_-]*):.*?##")


def makefile_targets(path: Path) -> set:
    """Every target the Makefile defines (variable assignments and pattern rules are not targets)."""
    names = set()
    for line in text(path).splitlines():
        if line.startswith(("\t", " ", "#", ".")):
            continue
        match = _TARGET.match(line)
        if match and "=" not in line.split(":", 1)[0]:
            names.update(match.group(1).split())
    return names


def makefile_help_targets(path: Path) -> set:
    """Targets with a `## description`, which `make help` lists."""
    return {m.group(1) for m in map(_HELP_TARGET.match, text(path).splitlines()) if m}


# ── .env.example and compose ─────────────────────────────────────────────────


def env_keys(path: Path) -> dict:
    """KEY -> value of an .env style file (commented lines are ignored)."""
    values = {}
    for line in text(path).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def env_example(component: Path) -> dict:
    """KEY -> value of the component's .env.example."""
    return env_keys(Path(component) / ".env.example")


@lru_cache(maxsize=None)
def _parsed(path: Path, kind: str, stamp: tuple):
    content = text(path)
    return yaml.load(content, Loader=_YAML_LOADER) if kind == "yaml" else json.loads(content)


def load_yaml(path: Path):
    """The parsed YAML file (a private copy: callers may change it)."""
    path = Path(path)
    return copy.deepcopy(_parsed(path, "yaml", _stamp(path)))


def load_json(path: Path):
    """The parsed JSON file (a private copy: callers may change it)."""
    path = Path(path)
    return copy.deepcopy(_parsed(path, "json", _stamp(path)))


_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?[-?+]([^}]*))?\}")
_VAR_OP = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(:?[-?+])?")


def expand(value: str, env: dict | None = None) -> str:
    """Compose style ${VAR:-default} expansion; an unset variable without a default becomes ''."""
    env = env or {}

    def repl(match):
        name, default = match.group(1), match.group(2)
        return env.get(name) or (default if default is not None and ":?" not in match.group(0) else "") or ""

    return _VAR.sub(repl, value)


def compose_variables_with_default(path: Path) -> dict:
    """VAR -> True if every use of it in the file has a default (:-) or is declared required (:?)."""
    result = {}
    for match in _VAR_OP.finditer(text(path)):
        covered = match.group(2) in (":-", "-", ":?", "?")
        result[match.group(1)] = result.get(match.group(1), True) and covered
    return result


def compose_required_vars(path: Path) -> set:
    """Variables declared required with ${VAR:?message}."""
    return {m.group(1) for m in _VAR_OP.finditer(text(path)) if m.group(2) in (":?", "?")}


def compose_services(compose_path: Path) -> dict:
    """service -> spec of a compose file."""
    return (load_yaml(compose_path) or {}).get("services") or {}


def service_environment(compose_path: Path, service: str) -> dict:
    """NAME -> value of a service's `environment:` (list or mapping form); a bare NAME passed from the host maps to None."""
    environment = compose_services(compose_path)[service].get("environment") or {}
    if isinstance(environment, dict):
        return dict(environment)
    return dict(entry.split("=", 1) if "=" in entry else (entry, None) for entry in map(str, environment))


def container_names(*compose_paths: Path) -> set:
    """The container_name of every service of the compose files that sets one."""
    return {spec["container_name"] for path in compose_paths for spec in compose_services(path).values() if "container_name" in spec}


def compose_images(compose_path: Path) -> dict:
    """service -> raw image string."""
    return {name: spec["image"] for name, spec in compose_services(compose_path).items() if "image" in spec}


def published_ports(compose_path: Path, env: dict | None = None) -> list:
    """(service, host_ip, host_port, container_port, protocol) for every `ports:` entry."""
    found = []
    for service, spec in compose_services(compose_path).items():
        for entry in spec.get("ports") or []:
            if isinstance(entry, dict):
                found.append((service, entry.get("host_ip", ""), str(entry.get("published", "")), str(entry.get("target", "")), entry.get("protocol", "tcp")))
                continue
            value = expand(str(entry), env)
            proto = "tcp"
            if "/" in value:
                value, proto = value.rsplit("/", 1)
            parts = value.split(":")
            if len(parts) == 3:
                host_ip, host_port, container = parts
            elif len(parts) == 2:
                host_ip, (host_port, container) = "", parts
            else:
                host_ip, host_port, container = "", parts[0], parts[0]
            found.append((service, host_ip, host_port, container, proto))
    return found
