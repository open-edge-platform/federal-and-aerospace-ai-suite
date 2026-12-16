# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Scenescape connection configuration backed by App Settings."""

import logging

from handheld.app_settings import load_app_settings
from handheld.tls_util import ca_cert_path, skip_tls_verify

log = logging.getLogger(__name__)


def load_scenescape_config() -> dict | None:
    """!Return App Settings config, or None if no Scenescape URL is configured."""
    cfg = load_app_settings()
    if not cfg.get("url"):
        return None
    return cfg


def build_scene_client(cfg: dict):
    """!Construct an authenticated SceneClient from config, or None."""
    from handheld.sensor_agent.scene_client import SceneClient

    if skip_tls_verify(cfg):
        ca: str | bool = False
    else:
        ca = ca_cert_path(cfg) or True
    client = SceneClient(cfg["url"], ca_cert=ca)
    if cfg.get("api_token"):
        client.login_with_token(cfg["api_token"])
    elif cfg.get("username") and cfg.get("password"):
        client.login(cfg["username"], cfg["password"])
    else:
        log.warning("App Settings has no credentials — upload disabled")
        return None
    return client
