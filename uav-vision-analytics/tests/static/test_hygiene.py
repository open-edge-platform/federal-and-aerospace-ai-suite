# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""ST-16, ST-17: generated and secret files stay out of the repository; every source file has its license header."""
import re
import shutil
import subprocess

import pytest

from lib import repo

SECRET = [
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("AWS key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("Hugging Face token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b")),
]


def _git_ok():
    return shutil.which("git") and subprocess.run(["git", "-C", str(repo.ROOT), "rev-parse"], capture_output=True).returncode == 0


GENERATED = {
    "va": [".env", "configs/nginx/ssl/server.key", "configs/nginx/ssl/server.crt", "resources/models/yolo11s/x.xml",
           "resources/ov_models/gpu/x/model.xml", "resources/venv/bin/python", ".cache/download_models.sh",
           "benchmark/results/run/x.csv"],
    "gs": [".env"],
}


@pytest.mark.skipif(not _git_ok(), reason="not a git checkout")
@pytest.mark.parametrize("component,path", [(c, p) for c, paths in GENERATED.items() for p in paths])
def test_generated_files_are_ignored_by_git(component, path):
    full = repo.COMPONENTS[component] / path
    result = subprocess.run(["git", "-C", str(repo.ROOT), "check-ignore", "-q", str(full)], capture_output=True)
    assert result.returncode == 0, f"{component}/{path} would be committed; add it to .gitignore"


@pytest.mark.skipif(not _git_ok(), reason="not a git checkout")
def test_no_generated_secret_is_tracked():
    tracked = subprocess.run(["git", "-C", str(repo.ROOT), "ls-files", "uav-vision-analytics", "uav-ground-station"],
                             capture_output=True, text=True).stdout.splitlines()
    bad = [t for t in tracked if re.search(r"(^|/)(\.env|server\.key|server\.crt|.*\.pem)$", t)]
    assert not bad, bad


def test_no_secrets_in_the_sources():
    found = []
    for component in repo.COMPONENTS.values():
        for path in repo.files(component, "*"):
            if path.suffix in (".avi", ".png", ".jpg", ".gif", ".svg", ".pyc", ".bin", ".xml") or path.stat().st_size > 2_000_000:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for label, regex in SECRET:
                if regex.search(text):
                    found.append(f"{path.relative_to(repo.ROOT)}: {label}")
    assert not found, found


def test_env_examples_hold_no_credentials():
    """Passwords and users are chosen by the operator; the example leaves them empty."""
    keys = repo.env_keys(repo.GS / ".env.example")
    for key in ("VSS_MINIO_USER", "VSS_MINIO_PASSWORD", "VSS_POSTGRES_USER", "VSS_POSTGRES_PASSWORD"):
        assert keys[key] == "", f"{key} must be empty in .env.example"


def test_published_ports_default_to_loopback_in_the_ground_station():
    """The GS is loopback-only until the operator sets an address; VA documents its LAN default."""
    gs = repo.env_keys(repo.GS / ".env.example")
    assert gs["VIZ_HOST_IP"] == "127.0.0.1" and gs["VIZ_PUBLIC_HOST"] == "127.0.0.1"
    for compose in ("docker-compose.yml", "docker-compose-mediamtx.yml", "docker-compose-vss.yml"):
        wide = [p for p in repo.published_ports(repo.GS / compose, {}) if p[1] != "127.0.0.1"]
        assert not wide, f"GS {compose} publishes beyond loopback when no address is set: {wide}"
    wide = [p for p in repo.published_ports(repo.VA / "docker-compose-pymavlink.yml", {}) if p[1] != "127.0.0.1"]
    assert not wide, f"VA publishes beyond loopback when HOST_IP is unset: {wide}"


def test_sources_carry_an_spdx_license_header():
    suffixes = {".py", ".sh", ".yml", ".yaml"}
    names = {"Makefile", "Dockerfile"}
    missing = []
    for component in repo.COMPONENTS.values():
        for path in repo.files(component, "*"):
            if path.suffix in suffixes or path.name in names or path.suffix == ".conf":
                head = "\n".join(path.read_text(encoding="utf-8", errors="ignore").splitlines()[:12])
                if "SPDX-License-Identifier" not in head:
                    missing.append(str(path.relative_to(repo.ROOT)))
    assert not missing, "no SPDX-License-Identifier in the first lines of:\n  " + "\n  ".join(missing)


def test_model_export_requirements_pin_what_breaks_a_fresh_install():
    """A fresh virtualenv resolves the newest packages: ultralytics 8.4.115+ exports a graph NPU/GPU cannot load, and torch 2.16
    has no torch.jit.trace (found by the e2e run on a clean machine: `make model` failed)."""
    text = (repo.VA / "resources/requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^ultralytics==\d+\.\d+\.\d+", text, re.M), "ultralytics must stay pinned"
    assert re.search(r"^torch[^\n#]*<\s*2\.16", text, re.M), "torch needs an upper bound below 2.16"
