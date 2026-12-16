# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for compact scene pairing URIs (iOS / manager parity)."""

from hashlib import sha256
from urllib.parse import parse_qs, urlparse

from handheld.map_manager.scene_pairing import (
  fingerprint,
  manager_url,
  matches,
  pairing_uri,
  parse,
)


def test_fingerprint_uses_name_hash_and_uuid_prefix():
  uid = "731fa7e9-c602-486c-874a-843acd6cf3ec"
  name = "iPhoneTest"
  expected = sha256(name.encode("utf-8")).hexdigest()[:2] + "731fa7"
  assert fingerprint(name, uid) == expected
  assert matches(name, uid, expected)
  assert not matches("other", uid, expected)
  assert not matches(name, uid, "deadbeef")


def test_pairing_uri_includes_scene_name_omits_password():
  uri = pairing_uri(
    "10.0.0.35", "admin", "iPhoneTest", "731fa7e9-c602-486c-874a-843acd6cf3ec"
  )
  assert uri.startswith("s2://?")
  qs = parse_qs(urlparse(uri).query)
  assert qs["u"] == ["10.0.0.35"]
  assert qs["a"] == ["admin"]
  assert qs["n"] == ["iPhoneTest"]
  assert "s" in qs
  assert "password" not in uri


def test_parse_accepts_s2_uri_with_name():
  uri = pairing_uri(
    "10.0.0.35", "admin", "iPhoneTest", "731fa7e9-c602-486c-874a-843acd6cf3ec"
  )
  parsed = parse(uri)
  assert parsed is not None
  assert parsed["host"] == "10.0.0.35"
  assert parsed["username"] == "admin"
  assert parsed["scene_name"] == "iPhoneTest"
  assert parsed["display_name"] == "iPhoneTest"
  assert len(parsed["key"]) >= 8
  assert parsed["manager_url"] == "https://10.0.0.35"


def test_parse_rejects_uri_without_name():
  assert parse("s2://?u=10.0.0.35&a=admin&s=aabb731fa7") is None
  assert parse("s2://?u=10.0.0.35&a=admin&s=aabb731fa7&n=") is None


def test_parse_rejects_junk():
  assert parse("") is None
  assert parse("https://example.com") is None
  assert parse("s2://?u=host&a=user&s=short&n=Lab") is None
  assert parse("s2://?u=&a=admin&s=aabb731fa7&n=Lab") is None


def test_manager_url_adds_https():
  assert manager_url("10.0.0.35") == "https://10.0.0.35"
  assert manager_url("https://example.com") == "https://example.com"
