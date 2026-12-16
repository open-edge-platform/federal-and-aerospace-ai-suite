# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Tests for event-driven Scenescape scene-link lifecycle handling."""

import os
import threading
from types import SimpleNamespace

import pytest


@pytest.fixture
def js_bridge():
  pytest.importorskip("PySide6.QtWidgets")
  from handheld.ui.window import JsBridge
  return JsBridge


class _Signal:
  def __init__(self):
    self.calls = []

  def emit(self, *args):
    self.calls.append(args)


def test_deleted_scene_link_is_cleared(monkeypatch, js_bridge):
  stored_link = {
    "scene_uid": "dead-scene",
    "scene_name": "Deleted Scene",
    "camera_id": "handheld-01",
  }
  saved_links = []
  monkeypatch.setattr(
    "handheld.app_settings.load_app_settings",
    lambda: dict(stored_link),
  )
  monkeypatch.setattr(
    "handheld.app_settings.save_app_settings",
    lambda *args: saved_links.append(args),
  )

  link_signal = _Signal()
  bridge = SimpleNamespace(
    _clear_scene_update_subscription=lambda: None,
    _s2_health_lock=threading.Lock(),
    _s2_health={},
    _s2_health_last_check=0.0,
    sceneLinkChanged=link_signal,
  )

  js_bridge._clear_deleted_scene_link(bridge, "dead-scene")

  assert len(saved_links) == 1
  assert saved_links[0][0]["scene_uid"] == ""
  assert saved_links[0][0]["scene_name"] == ""
  assert saved_links[0][0]["camera_id"] == "handheld-01"
  assert link_signal.calls == [("", "")]
  assert bridge._s2_health["linked"] is False
  assert bridge._s2_health["error"] == "Linked scene was deleted on Scenescape"


def test_deleted_scene_link_does_not_clear_a_newer_link(monkeypatch, js_bridge):
  saved_links = []
  monkeypatch.setattr(
    "handheld.app_settings.load_app_settings",
    lambda: {"scene_uid": "new-scene", "camera_id": "handheld-01"},
  )
  monkeypatch.setattr(
    "handheld.app_settings.save_app_settings",
    lambda *args: saved_links.append(args),
  )

  bridge = SimpleNamespace(
    _clear_scene_update_subscription=lambda: None,
    _s2_health_lock=threading.Lock(),
    _s2_health={},
    _s2_health_last_check=0.0,
    sceneLinkChanged=_Signal(),
  )

  js_bridge._clear_deleted_scene_link(bridge, "old-scene")

  assert saved_links == []
  assert bridge.sceneLinkChanged.calls == []


def test_scene_client_gives_map_uploads_a_longer_timeout(monkeypatch):
  monkeypatch.delenv("SCENESCAPE_UPLOAD_TIMEOUT_S", raising=False)
  monkeypatch.delenv("SCENESCAPE_HTTP_TIMEOUT_S", raising=False)
  from handheld.sensor_agent.scene_client import SceneClient

  client = SceneClient("https://example.invalid", ca_cert=False)
  assert client._http_timeout_s == 12
  assert client._upload_timeout_s == 120


def test_mapping_bundle_upload_uses_size_based_timeout(tmp_path, monkeypatch):
  monkeypatch.delenv("SCENESCAPE_UPLOAD_TIMEOUT_S", raising=False)
  monkeypatch.delenv("SCENESCAPE_HTTP_TIMEOUT_S", raising=False)
  from handheld.sensor_agent.scene_client import SceneClient

  bundle = tmp_path / "mapping.zip"
  bundle.write_bytes(b"zip")
  real_getsize = os.path.getsize
  monkeypatch.setattr(
    "os.path.getsize",
    lambda path: 400 * 1024 * 1024 if path == str(bundle) else real_getsize(path),
  )
  captured = {}

  class _Resp:
    status_code = 200
    text = ""

  client = SceneClient("https://example.invalid", ca_cert=False)

  def _request(method, url, **kwargs):
    captured["method"] = method
    captured["url"] = url
    captured["timeout"] = kwargs.get("timeout")
    return _Resp()

  client._session.request = _request
  client.upload_mapping_bundle("scene-1", str(bundle), contributor="handheld-01")

  timeout = captured["timeout"]
  assert captured["method"] == "PUT"
  assert isinstance(timeout, (int, float))
  assert timeout >= 860
  assert "/mapping-artifacts/" in captured["url"]


def test_scene_link_confirmed_deleted_requires_missing_list_entry(js_bridge):
  present = SimpleNamespace(list_scenes=lambda: [{"uid": "still-here"}])
  bridge = SimpleNamespace()
  assert js_bridge._scene_link_confirmed_deleted(bridge, present, "still-here") is False
  assert js_bridge._scene_link_confirmed_deleted(bridge, present, "gone") is True


def test_scene_link_kept_when_scene_list_cannot_be_fetched(js_bridge):
  def _boom():
    raise RuntimeError("manager down")

  client = SimpleNamespace(list_scenes=_boom)
  bridge = SimpleNamespace()
  assert js_bridge._scene_link_confirmed_deleted(bridge, client, "maybe-gone") is False
