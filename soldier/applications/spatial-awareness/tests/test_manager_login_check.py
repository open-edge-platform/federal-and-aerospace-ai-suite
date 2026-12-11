# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""The edit form's login check links a scene by exact name on managers without QR pairing."""

import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6.QtWidgets")

from handheld.ui import window as window_mod  # noqa: E402


class _Client:
  scenes = []
  fail_login = ""

  def __init__(self, url, ca_cert=True):
    self.url = url

  def login(self, username, password):
    if self.fail_login:
      raise RuntimeError(self.fail_login)

  def list_scenes(self):
    return list(self.scenes)


def _verify(monkeypatch, fields, scenes, fail_login=""):
  _Client.scenes = scenes
  _Client.fail_login = fail_login
  # Other tests stub the handheld.sensor_agent package; inject the module directly.
  monkeypatch.setitem(
    sys.modules, "handheld.sensor_agent.scene_client", SimpleNamespace(SceneClient=_Client))
  bridge = SimpleNamespace(_is_auth_failure=window_mod.JsBridge._is_auth_failure)
  return window_mod.JsBridge._verify_manager_login_blocking(bridge, fields)


FIELDS = {"url": "https://m", "username": "admin", "password": "pw", "scene_name": "hh"}


def test_login_check_resolves_scene_uid_by_name(monkeypatch):
  result = _verify(monkeypatch, FIELDS, [
    {"uid": "u-other", "name": "Office"},
    {"uid": "u-hh", "name": "HH"},
  ])
  assert result == {"ok": True, "scene_uid": "u-hh", "scene_name": "HH"}


def test_login_check_without_match_is_still_ok(monkeypatch):
  assert _verify(monkeypatch, FIELDS, [{"uid": "u1", "name": "Office"}]) == {"ok": True}


def test_login_check_rejects_ambiguous_names(monkeypatch):
  result = _verify(monkeypatch, FIELDS, [
    {"uid": "u1", "name": "hh"}, {"uid": "u2", "name": "hh"},
  ])
  assert result["ok"] is False
  assert "Multiple scenes" in result["error"]


def test_login_check_reports_auth_failure_before_lookup(monkeypatch):
  result = _verify(monkeypatch, FIELDS, [{"uid": "u-hh", "name": "hh"}], fail_login="login failed (401): bad")
  assert result == {"ok": False, "error": "Incorrect password", "auth_failed": True}


def test_login_check_recognizes_scenescape_400_incorrect_username_password(monkeypatch):
  result = _verify(
    monkeypatch,
    FIELDS,
    [],
    fail_login='Scenescape login failed (400): {"non_field_errors":["Incorrect Username/Password. "]}',
  )
  assert result == {"ok": False, "error": "Incorrect password", "auth_failed": True}
