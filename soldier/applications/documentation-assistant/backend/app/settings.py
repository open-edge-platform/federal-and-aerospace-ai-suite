# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""User settings: defaults from config/settings.default.yaml, overrides in SQLite.

Also loads the model allowlist (config/models.yaml) and the placement matrix
(config/xpu-matrix.yaml) that constrain what the Settings page may select.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

from .db import Database

STAGES = ("llm", "embedding", "reranker")
DEVICES = ("CPU", "GPU", "NPU")
LANGUAGES = ("en", "pl")
SELECTABLE = ("validated", "expected")
# Changing any of these keys means chatqna-core must be restarted with a new config.
RESTART_KEYS = ("models", "devices", "language", "max_tokens")
LIMIT_KEYS = ("max_file_mb", "max_pages_per_document", "max_documents", "max_total_pages", "max_files_per_request")


# LLM export for the NPU, inside the model's cache directory (chatqna-core LLM_NPU_MODEL_DIR default).
NPU_EXPORT_DIR = "npu"
NPU_EXPORT_FILES = ("openvino_model.xml", "openvino_model.bin", "openvino_tokenizer.xml", "openvino_detokenizer.xml")


def npu_export_complete(path: Path) -> bool:
    return all((path / name).is_file() for name in NPU_EXPORT_FILES)


class SettingsError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _mem_total_gb() -> float:
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1024 / 1024
    except OSError:
        pass
    return 0.0


class Catalog:
    """Read-only model allowlist and placement matrix."""

    def __init__(self, config_dir: Path, allow_experimental: bool = False, model_cache_dir: Path | None = None):
        self.models: list[dict] = _load_yaml(config_dir / "models.yaml")["models"]
        self.matrix: dict = _load_yaml(config_dir / "xpu-matrix.yaml")
        self.allow_experimental = allow_experimental
        self.model_cache_dir = model_cache_dir

    def installed(self, model_id: str, device: str = "") -> bool:
        """True when `make prereq` seeded the model (chatqna runs offline). No cache dir: not checked.

        With `device="NPU"`, an LLM also needs its NPU export (`<id>/npu`, int4 channel-wise,
        run through OpenVINO GenAI), which `make prereq` creates only when it finds an NPU.
        """
        if self.model_cache_dir is None:
            return True
        cache = self.model_cache_dir
        snapshot = cache / ("models--" + model_id.replace("/", "--")) / "refs" / "main"
        if not ((cache / model_id / "openvino_model.xml").is_file() and snapshot.is_file()):
            return False
        model = self.model(model_id)
        if device == "NPU" and model and model["stage"] == "llm":
            return npu_export_complete(cache / model_id / NPU_EXPORT_DIR)
        return True

    def model(self, model_id: str) -> dict | None:
        return next((m for m in self.models if m["id"] == model_id), None)

    def models_for(self, stage: str) -> list[dict]:
        return [m for m in self.models if m["stage"] == stage]

    def placement(self, model_id: str, device: str) -> dict:
        cell = self.matrix.get("models", {}).get(model_id, {}).get(device)
        return dict(cell) if cell else {"status": "unsupported", "reason": "Not in the placement matrix"}

    def selectable(self, model_id: str, device: str) -> bool:
        status = self.placement(model_id, device)["status"]
        return status in SELECTABLE or (self.allow_experimental and status == "to_verify")


class SettingsStore:
    def __init__(self, config_dir: Path, db: Database, catalog: Catalog, default_devices: dict | None = None):
        self.defaults: dict = _load_yaml(config_dir / "settings.default.yaml")
        # Per-device defaults detected by `make prereq` (DEFAULT_<STAGE>_DEVICE in .env).
        for stage, device in (default_devices or {}).items():
            if stage in STAGES and device:
                self.defaults["devices"][stage] = device.upper()
        self.db = db
        self.catalog = catalog

    def current(self) -> dict:
        return _merge(self.defaults, self.db.get_json("settings", {}))

    def limits(self) -> dict:
        limits = dict(self.current()["limits"])
        if limits.get("max_total_pages") in (None, 0):
            # Heuristic: FAISS + chunk text stay small, ingestion time dominates.
            limits["max_total_pages"] = 10000 if _mem_total_gb() >= 24 else 5000
        return limits

    def validate(self, settings: dict) -> None:
        for stage in STAGES:
            model_id = settings["models"].get(stage)
            model = self.catalog.model(model_id)
            if not model or model["stage"] != stage:
                raise SettingsError("model_not_allowed", f"{model_id!r} is not an approved {stage} model")
            if not self.catalog.installed(model_id):
                raise SettingsError(
                    "model_not_installed",
                    f"{model_id} is not installed on this device. Run `EXTRA_MODELS={model_id} make prereq` to add it",
                )
            device = settings["devices"].get(stage)
            if device not in DEVICES:
                raise SettingsError("unknown_device", f"Unknown device {device!r} for {stage}")
            if not self.catalog.selectable(model_id, device):
                cell = self.catalog.placement(model_id, device)
                raise SettingsError(
                    "placement_not_allowed",
                    f"{model_id} on {device} is {cell['status']}: {cell.get('reason', '')}".strip(),
                )
            if not self.catalog.installed(model_id, device):
                raise SettingsError(
                    "model_not_installed",
                    f"The {device} export of {model_id} is not installed. Run `make prereq` on this device to add it",
                )
        if settings.get("language") not in LANGUAGES:
            raise SettingsError("unknown_language", f"Unsupported language {settings.get('language')!r}")
        llm = self.catalog.model(settings["models"]["llm"])
        langs = llm.get("languages")
        if langs and settings["language"] not in langs:
            raise SettingsError(
                "language_not_supported",
                f"{llm['id']} supports answers in {', '.join(langs)} only",
            )
        max_tokens = settings.get("max_tokens")
        if not isinstance(max_tokens, int) or not 64 <= max_tokens <= 4096:
            raise SettingsError("invalid_max_tokens", "max_tokens must be an integer between 64 and 4096")
        score = settings.get("min_relevance")
        if not isinstance(score, (int, float)) or not 0 <= score <= 1:
            raise SettingsError("invalid_min_relevance", "min_relevance must be between 0 and 1")
        for key in LIMIT_KEYS:
            value = settings["limits"].get(key)
            if value is None and key == "max_total_pages":
                continue
            if not isinstance(value, int) or value <= 0:
                raise SettingsError("invalid_limit", f"{key} must be a positive integer")

    def preview(self, patch: dict) -> tuple[dict, bool]:
        """Returns the merged settings for `patch` and whether chatqna must restart."""
        unknown = set(patch) - set(self.defaults)
        if unknown:
            raise SettingsError("unknown_setting", f"Unknown settings: {', '.join(sorted(unknown))}")
        current = self.current()
        merged = _merge(current, patch)
        self.validate(merged)
        restart = any(merged.get(k) != current.get(k) for k in RESTART_KEYS)
        return merged, restart

    def save(self, merged: dict) -> None:
        overrides = {k: v for k, v in merged.items() if v != self.defaults.get(k)}
        self.db.set_json("settings", overrides)
