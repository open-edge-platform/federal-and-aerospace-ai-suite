# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import argparse
import json
import shutil

import yaml

from app import cli
from app import prereq as p
from conftest import APP_DIR, seed_model

PHI = "microsoft/Phi-3.5-mini-instruct"
GEMMA = "google/gemma-4-E2B-it"


def test_default_devices_present():
    env = {"DEFAULT_LLM_DEVICE": "GPU", "DEFAULT_EMBEDDING_DEVICE": "NPU", "DEFAULT_RERANKER_DEVICE": "NPU"}
    assert p.check_default_devices(env, gpu=True, npu=True).status == p.OK
    check = p.check_default_devices(env, gpu=True, npu=False)
    assert check.status == p.WARN and "not present: NPU" in check.detail and not check.blocking
    assert p.check_default_devices({}, gpu=False, npu=False).status == p.OK  # settings.default.yaml applies


def test_check_docker_hides_exception_text(monkeypatch):
    def fail(*_args, **_kwargs):
        raise OSError("/secret/path/docker.sock")

    monkeypatch.setattr(p.shutil, "which", lambda _name: "/usr/bin/docker")
    monkeypatch.setattr(p.subprocess, "run", fail)
    (check,) = p.check_docker([])
    assert check.status == p.FAIL and "/secret" not in check.detail


def _lock(cache, **files):
    lock = {"models": [{"id": PHI, "revision": "0" * 40, "seeded": True, **files}]}
    (cache / "models.lock.json").write_text(json.dumps(lock))
    return cache / "models.lock.json"


def test_check_models_requires_locked_npu_export(tmp_path):
    seed_model(tmp_path, PHI)
    assert p.check_models(tmp_path, _lock(tmp_path))[0].status == p.OK
    npu_lock = _lock(tmp_path, npu_files={"openvino_model.xml": {"bytes": 1}})
    check = p.check_models(tmp_path, npu_lock)[0]
    assert check.status == p.FAIL and "NPU export" in check.detail
    seed_model(tmp_path, PHI, npu=True)
    check = p.check_models(tmp_path, npu_lock)[0]
    assert check.status == p.OK and "NPU export" in check.detail


def test_models_lock_records_npu_export(tmp_path, monkeypatch, capsys):
    config, cache = tmp_path / "config", tmp_path / "models"
    shutil.copytree(APP_DIR / "config", config)
    monkeypatch.setenv("CONFIG_DIR", str(config))
    monkeypatch.setenv("MODEL_CACHE_DIR", str(cache))
    models = yaml.safe_load((config / "models.yaml").read_text())["models"]
    for m in models:
        if m.get("seed") == "default":
            seed_model(cache, m["id"])
            (cache / m["id"] / "openvino_model.bin").write_bytes(b"w")
            ref = cache / ("models--" + m["id"].replace("/", "--")) / "refs" / "main"
            ref.write_text(m["revision"])
    args = argparse.Namespace(models="", deep=False, npu=True)
    assert cli.models_lock(args) == 1
    assert f"{GEMMA}: NPU export (npu/) not seeded" in capsys.readouterr().err
    (cache / GEMMA / "npu").mkdir()
    for name in ("openvino_model.xml", "openvino_model.bin", "openvino_tokenizer.xml", "openvino_detokenizer.xml"):
        (cache / GEMMA / "npu" / name).write_text("x")
    assert cli.models_lock(args) == 0
    entry = next(e for e in json.loads((cache / "models.lock.json").read_text())["models"] if e["id"] == GEMMA)
    assert set(entry["npu_files"]) == {"openvino_model.xml", "openvino_model.bin"}
    assert cli.models_lock(argparse.Namespace(models="", deep=False, npu=False)) == 0
