# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Opening a scene whose linked uid vanished from the manager re-resolves it by name."""

import sys
from types import SimpleNamespace

import pytest

from test_push_linked_scene import scenescape_sync


class _Client:
  def __init__(self, scenes, missing=("old-uid",)):
    self._scenes = scenes
    self._missing = set(missing)
    self.created = []

  def get_scene(self, uid):
    if uid in self._missing:
      raise RuntimeError("404 Client Error: Not Found for url: /api/v1/scene/" + uid)
    return {"uid": uid}

  def list_scenes(self):
    return list(self._scenes)

  def get_or_create_camera(self, **kw):
    self.created.append(kw)
    return kw["sensor_id"]


def _patch_persistence(monkeypatch):
  app = {"scene_uid": "old-uid", "scene_name": "hh", "active_scene_id": "card-1"}
  cards = {"card-1": {"id": "card-1", "scene_uid": "old-uid", "scene_name": "hh"}}
  settings_mod = SimpleNamespace(load_app_settings=lambda: dict(app), save_app_settings=lambda cfg: app.update(cfg))
  library_mod = SimpleNamespace(get_scene=lambda sid: cards.get(sid), upsert_scene=lambda c: cards.__setitem__(c["id"], dict(c)) or c)
  monkeypatch.setitem(sys.modules, "handheld.app_settings", settings_mod)
  monkeypatch.setitem(sys.modules, "handheld.map_manager.scene_library", library_mod)
  return app, cards


def test_stale_uid_is_relinked_by_exact_name(monkeypatch):
  app, cards = _patch_persistence(monkeypatch)
  client = _Client([{"uid": "u-office", "name": "Office"}, {"uid": "u-hh", "name": "HH"}])
  settings = {"scene_uid": "old-uid", "scene_name": "hh"}

  assert scenescape_sync.relink_stale_scene_uid(client, settings) == "u-hh"
  assert settings["scene_uid"] == "u-hh"
  assert app["scene_uid"] == "u-hh"
  assert cards["card-1"]["scene_uid"] == "u-hh"


def test_live_uid_is_kept_without_lookup(monkeypatch):
  _patch_persistence(monkeypatch)
  client = _Client([], missing=())
  client.list_scenes = lambda: pytest.fail("no lookup needed")
  assert scenescape_sync.relink_stale_scene_uid(client, {"scene_uid": "u-live", "scene_name": "hh"}) == "u-live"


@pytest.mark.parametrize("scenes,fragment", [
  ([{"uid": "u1", "name": "Office"}], "no scene named 'hh'"),
  ([{"uid": "u1", "name": "hh"}, {"uid": "u2", "name": "HH"}], "several scenes named 'hh'"),
])
def test_relink_refuses_ambiguous_or_missing_names(monkeypatch, scenes, fragment):
  _patch_persistence(monkeypatch)
  with pytest.raises(RuntimeError, match=fragment):
    scenescape_sync.relink_stale_scene_uid(_Client(scenes), {"scene_uid": "old-uid", "scene_name": "hh"})


def test_other_errors_propagate(monkeypatch):
  _patch_persistence(monkeypatch)
  client = _Client([])
  client.get_scene = lambda uid: (_ for _ in ()).throw(RuntimeError("500 Server Error"))
  with pytest.raises(RuntimeError, match="500"):
    scenescape_sync.relink_stale_scene_uid(client, {"scene_uid": "old-uid", "scene_name": "hh"})


def test_register_uses_relinked_uid(monkeypatch):
  _patch_persistence(monkeypatch)
  client = _Client([{"uid": "u-hh", "name": "hh"}])
  monkeypatch.setattr(scenescape_sync, "build_scene_client", lambda cfg: client)
  monkeypatch.setattr(scenescape_sync, "_intrinsics_dict", lambda: None)
  scenescape_sync.register_open_scene_camera({"scene_uid": "old-uid", "scene_name": "hh", "camera_id": "handheld-01"})
  assert client.created[0]["scene_uid"] == "u-hh"
