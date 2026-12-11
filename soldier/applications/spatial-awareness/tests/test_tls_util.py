# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from handheld.tls_util import is_loopback_url, skip_tls_verify


def test_loopback_urls():
  assert is_loopback_url("https://localhost")
  assert is_loopback_url("https://127.0.0.1:8444/v1")
  assert not is_loopback_url("https://192.168.1.10")


def test_skip_tls_default_on_loopback_without_ca():
  assert skip_tls_verify({"url": "https://localhost"})
  assert skip_tls_verify({"url": "https://127.0.0.1:8444/v1"})


def test_skip_tls_explicit_false():
  assert not skip_tls_verify({"url": "https://localhost", "skip_tls": False, "ca_cert": "/missing.pem"})


def test_skip_tls_explicit_true():
  assert skip_tls_verify({"url": "https://example.com", "skip_tls": True})
