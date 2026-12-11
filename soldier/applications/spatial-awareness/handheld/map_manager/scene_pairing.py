# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Compact scene pairing URI helpers (manager / iOS ``s2://`` parity).

QR payload schema (no password, UID, or MQTT)::

  s2://?u=<host>&a=<username>&s=<fingerprint>&n=<scene_name>

Fingerprint = ``SHA256(scene_name).hex[:2]`` + ``uuid_without_dashes.lower[:6]``.
"""

from __future__ import annotations

from hashlib import sha256
from urllib.parse import parse_qs, unquote, urlencode


def fingerprint(name: str, uid: str) -> str:
    name_hex = sha256(str(name).encode("utf-8")).hexdigest()[:2]
    uid_hex = str(uid).replace("-", "").lower()[:6]
    return name_hex + uid_hex


def pairing_uri(host: str, username: str, name: str, uid: str) -> str:
    query = urlencode(
        {
            "u": host,
            "a": username,
            "s": fingerprint(name, uid),
            "n": str(name),
        },
        safe=".:",
    )
    return f"s2://?{query}"


def matches(name: str, uid: str, key: str) -> bool:
    return fingerprint(name, uid) == str(key).strip().lower()


def manager_url(host: str) -> str:
    host = str(host or "").strip()
    if not host:
        return ""
    if "://" in host:
        return host
    return f"https://{host}"


def parse(raw: str) -> dict | None:
    """!Parse an ``s2://`` pairing URI into host/username/key/name fields."""
    trimmed = str(raw or "").strip()
    if not trimmed.lower().startswith("s2:"):
        return None
    qmark = trimmed.find("?")
    if qmark < 0:
        return None
    query = trimmed[qmark + 1 :]
    values: dict[str, str] = {}
    for key, vals in parse_qs(query, keep_blank_values=False).items():
        if not vals:
            continue
        values[key] = unquote(vals[0])
    host = (values.get("u") or "").strip()
    username = (values.get("a") or "").strip()
    key = (values.get("s") or "").strip().lower()
    scene_name = (values.get("n") or "").strip()
    if not host or not username or len(key) < 8 or not scene_name:
        return None
    return {
        "host": host,
        "username": username,
        "key": key,
        "scene_name": scene_name,
        "manager_url": manager_url(host),
        "display_name": scene_name,
    }
