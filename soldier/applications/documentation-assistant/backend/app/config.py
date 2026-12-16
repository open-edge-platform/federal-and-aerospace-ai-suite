# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Runtime configuration of the backend (paths and service URLs), read from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class AppConfig:
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", "/data")))
    config_dir: Path = field(default_factory=lambda: Path(_env("CONFIG_DIR", "/config")))
    chatqna_config_dir: Path = field(default_factory=lambda: Path(_env("CHATQNA_CONFIG_DIR", "/chatqna-config")))
    model_cache_dir: Path = field(default_factory=lambda: Path(_env("MODEL_CACHE_DIR", "/models")))
    demo_dir: Path = field(default_factory=lambda: Path(_env("DEMO_DIR", "/demo")))
    eval_dir: Path = field(default_factory=lambda: Path(_env("EVAL_DIR", "/eval")))
    compose_file: Path = field(default_factory=lambda: Path(_env("COMPOSE_FILE_PATH", "/compose/compose.yaml")))
    host_report: Path = field(default_factory=lambda: Path(_env("HOST_REPORT", "/host/prereq-host.json")))
    chatqna_url: str = field(default_factory=lambda: _env("CHATQNA_URL", "http://chatqna:8888"))
    chatqna_container: str = field(default_factory=lambda: _env("CHATQNA_CONTAINER", "doc-assistant-chatqna"))
    docker_proxy_url: str = field(default_factory=lambda: _env("DOCKER_PROXY_URL", "http://socket-proxy:2375"))
    metrics_url: str = field(default_factory=lambda: _env("METRICS_URL", "http://metrics-manager:9090"))
    metrics_host: str = field(default_factory=lambda: _env("METRICS_MANAGER_HOSTNAME", "doc-assistant"))
    metrics_poll_s: float = field(default_factory=lambda: float(_env("METRICS_POLL_S", "1.0")))
    default_llm_device: str = field(default_factory=lambda: _env("DEFAULT_LLM_DEVICE", ""))
    default_embedding_device: str = field(default_factory=lambda: _env("DEFAULT_EMBEDDING_DEVICE", ""))
    default_reranker_device: str = field(default_factory=lambda: _env("DEFAULT_RERANKER_DEVICE", ""))
    ephemeral: bool = field(default_factory=lambda: _env("EPHEMERAL", "0") in ("1", "true", "yes"))
    allow_experimental: bool = field(
        default_factory=lambda: _env("ALLOW_EXPERIMENTAL_PLACEMENTS", "0") in ("1", "true")
    )
    chatqna_ready_timeout_s: float = field(default_factory=lambda: float(_env("CHATQNA_READY_TIMEOUT_S", "3600")))
    ingest_timeout_s: float = field(default_factory=lambda: float(_env("INGEST_TIMEOUT_S", "3600")))
    allowed_hosts: frozenset[str] = field(
        default_factory=lambda: frozenset(h.strip().lower() for h in _env("ALLOWED_HOSTS", "").split(",") if h.strip())
    )

    @property
    def default_devices(self) -> dict:
        """Per-stage default devices detected by `make prereq`; empty values keep settings.default.yaml."""
        return {
            "llm": self.default_llm_device,
            "embedding": self.default_embedding_device,
            "reranker": self.default_reranker_device,
        }

    @property
    def originals_dir(self) -> Path:
        return self.data_dir / "originals"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.sqlite3"


def load_config() -> AppConfig:
    return AppConfig()
