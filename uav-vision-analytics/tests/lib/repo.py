# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Where the applications are, and small readers for their Makefiles, compose files and .env files."""
import json
import os
import re
import subprocess
from pathlib import Path

import yaml

# tests/ lives inside uav-vision-analytics/, so the repository root is three folders up.
ROOT = Path(os.environ.get("UAV_SUITE_ROOT") or Path(__file__).resolve().parents[3]).resolve()
VA = ROOT / "uav-vision-analytics"
GS = ROOT / "uav-ground-station"
COMPONENTS = {"va": VA, "gs": GS}

# Folders that hold generated or third-party content, never guides or sources.
SKIP_PARTS = ("/.cache/", "/resources/", "/node_modules/", "/.venv/", "/venv/", "/.git/", "/__pycache__/", "/tests/", "/reports/")


# The UAV Mission Compute SDK and the application's SDK mode are being removed; their files are not tested.
SDK_MODE_NAMES = ("switch-deployment-mode.md", "uav-sdk-apps-skill.md")


def is_skipped(path) -> bool:
    path = Path(path)
    return (any(part in str(path) + "/" for part in SKIP_PARTS) or "uavsdk" in path.name
            or path.name in SDK_MODE_NAMES)


_VISIBLE = {}


def _visible(component: Path):
    """Files git would track (tracked, or new and not ignored); None outside a git checkout (e.g. an unzipped package).

    Local deployment state (.env, generated TLS keys, models) is git-ignored, so it never reaches a PR or a ZIP and
    must not make a source-hygiene test fail on one machine and pass on another.
    """
    if component not in _VISIBLE:
        try:
            out = subprocess.run(["git", "-C", str(component), "ls-files", "-co", "--exclude-standard", "-z", "."],
                                 capture_output=True, timeout=60)
            _VISIBLE[component] = ({(component / n).resolve() for n in out.stdout.decode().split("\0") if n}
                                   if out.returncode == 0 else None)
        except (OSError, subprocess.SubprocessError):
            _VISIBLE[component] = None
    return _VISIBLE[component]


def files(component: Path, pattern: str):
    visible = _visible(component)
    return sorted(p for p in component.rglob(pattern)
                  if p.is_file() and not is_skipped(p) and (visible is None or p.resolve() in visible))


# ── Makefile ──────────────────────────────────────────────────────────────────

_TARGET = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*(?:[ \t]+[A-Za-z0-9_][A-Za-z0-9_.-]*)*)[ \t]*:(?!=)(?!\s*=)")


def makefile_targets(path: Path) -> set:
    """Every target the Makefile defines (variable assignments and pattern rules are not targets)."""
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(("\t", " ", "#", ".")):
            continue
        match = _TARGET.match(line)
        if match and "=" not in line.split(":", 1)[0]:
            names.update(match.group(1).split())
    return names


def makefile_help_targets(path: Path) -> set:
    """Targets with a `## description`, which `make help` lists."""
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z0-9_][A-Za-z0-9_-]*):.*?##", line)
        if match:
            names.add(match.group(1))
    return names


# ── .env.example and compose ─────────────────────────────────────────────────

def env_keys(path: Path) -> dict:
    """KEY -> value of an .env style file (commented lines are ignored)."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?[-?+]([^}]*))?\}")


def expand(text: str, env: dict | None = None) -> str:
    """Compose style ${VAR:-default} expansion; an unset variable without a default becomes ''."""
    env = env or {}

    def repl(match):
        name, default = match.group(1), match.group(2)
        return env.get(name) or (default if default is not None and ":?" not in match.group(0) else "") or ""

    return _VAR.sub(repl, text)


def compose_vars(path: Path) -> set:
    """Names of the ${VARIABLES} a compose file reads."""
    return set(re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)", path.read_text(encoding="utf-8")))


_VAR_OP = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(:?[-?+])?")


def compose_variables_with_default(path: Path) -> dict:
    """VAR -> True if every use of it in the file has a default (:-) or is declared required (:?)."""
    result = {}
    for match in _VAR_OP.finditer(path.read_text(encoding="utf-8")):
        covered = match.group(2) in (":-", "-", ":?", "?")
        result[match.group(1)] = result.get(match.group(1), True) and covered
    return result


def compose_required_vars(path: Path) -> set:
    """Variables declared required with ${VAR:?message}."""
    return {m.group(1) for m in _VAR_OP.finditer(path.read_text(encoding="utf-8")) if m.group(2) in (":?", "?")}


def published_ports(compose_path: Path, env: dict | None = None) -> list:
    """(service, host_ip, host_port, container_port, protocol) for every `ports:` entry."""
    data = load_yaml(compose_path)
    found = []
    for service, spec in (data.get("services") or {}).items():
        for entry in spec.get("ports") or []:
            if isinstance(entry, dict):
                found.append((service, entry.get("host_ip", ""), str(entry.get("published", "")),
                              str(entry.get("target", "")), entry.get("protocol", "tcp")))
                continue
            text = expand(str(entry), env)
            proto = "tcp"
            if "/" in text:
                text, proto = text.rsplit("/", 1)
            parts = text.split(":")
            if len(parts) == 3:
                host_ip, host_port, container = parts
            elif len(parts) == 2:
                host_ip, (host_port, container) = "", parts
            else:
                host_ip, host_port, container = "", parts[0], parts[0]
            found.append((service, host_ip, host_port, container, proto))
    return found


def compose_images(compose_path: Path) -> dict:
    """service -> raw image string."""
    data = load_yaml(compose_path)
    return {name: spec["image"] for name, spec in (data.get("services") or {}).items() if "image" in spec}


def compose_services(compose_path: Path) -> dict:
    return (load_yaml(compose_path) or {}).get("services") or {}
