# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""E2E-20..: what `make model` installs is what resources/requirements.txt says, and what it exports runs on every device.

A fresh virtualenv is built from the file, as the Makefile does. Nothing here names a package or a version: a version
that moves, a package that arrives from somewhere else (a CUDA runtime, say) or a model that GPU and NPU cannot load
fails the run.
"""

import json
import re
import subprocess
import sys

import pytest

from lib import repo

pytestmark = [pytest.mark.heavy, pytest.mark.needs_network, pytest.mark.timeout(900)]
REQUIREMENTS = repo.VA / "resources/requirements.txt"


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pinned() -> dict:
    pins = {}
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([A-Za-z0-9_.\-]+)(?:\[[a-z,]+\])?==(\S+)", line.strip())
        if match:
            pins[_normal(match[1])] = match[2]
    return pins


@pytest.fixture(scope="module")
def venv(tmp_path_factory):
    path = tmp_path_factory.mktemp("export-env") / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(path)], check=True)
    pip = [str(path / "bin/python"), "-m", "pip"]
    subprocess.run([*pip, "install", "--quiet", "--upgrade", "pip"], check=True)
    result = subprocess.run([*pip, "install", "--quiet", "-r", str(REQUIREMENTS)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    return path


def test_the_installed_packages_are_exactly_the_pinned_ones(venv):
    listing = subprocess.run([str(venv / "bin/python"), "-m", "pip", "list", "--format=json"], capture_output=True, text=True, check=True)
    installed = {_normal(p["name"]): p["version"] for p in json.loads(listing.stdout) if _normal(p["name"]) != "pip"}
    pinned = _pinned()
    assert {n: v for n, v in installed.items() if pinned.get(n) != v} == {}, "installed but not pinned, or a different version"
    assert sorted(set(pinned) - set(installed)) == [], "pinned but not installed"


def test_the_pinned_packages_agree_with_each_other(venv):
    result = subprocess.run([str(venv / "bin/python"), "-m", "pip", "check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_the_exported_detection_model_has_nothing_the_gpu_and_npu_plugins_cannot_load(venv, tmp_path):
    """The CPU-only graph ops (CumSum in the box decoder) load on the CPU and nowhere else."""
    result = subprocess.run(
        [str(venv / "bin/yolo"), "export", "model=yolo11s.pt", "format=openvino", "dynamic=True", "opset=18", "imgsz=640", "half=True"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-1500:]
    graph = (tmp_path / "yolo11s_openvino_model/yolo11s.xml").read_text(encoding="utf-8")
    ops = set(re.findall(r'<layer [^>]*type="([A-Za-z0-9_]+)"', graph))
    assert "CumSum" not in ops, "the box decoder uses CumSum: it runs on the CPU only"
    assert "Range" in ops
