# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!TLS defaults for handheld ↔ Scenescape EN."""

from __future__ import annotations

import os
from urllib.parse import urlparse

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def is_loopback_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in _LOOPBACK_HOSTS


def ca_cert_path(cfg: dict) -> str | None:
    """!Return an on-disk CA path from *cfg*, or None."""
    raw = cfg.get("ca_cert")
    if not raw:
        return None
    path = os.path.expanduser(str(raw))
    return path if os.path.isfile(path) else None


def skip_tls_verify(cfg: dict, url: str | None = None) -> bool:
    """!True when REST/MQTT should use TLS without certificate verification.

    Explicit ``skip_tls: true`` wins.  Otherwise loopback URLs skip verification
    when no usable ``ca_cert`` is configured.
    """
    if cfg.get("skip_tls"):
        return True
    if cfg.get("skip_tls") is False:
        return False
    target = url or str(cfg.get("url") or "")
    if not target:
        return False
    if is_loopback_url(target) and ca_cert_path(cfg) is None:
        return True
    return False
