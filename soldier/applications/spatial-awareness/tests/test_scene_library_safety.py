# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""The scene library must never lose entries to a bad read or a racing write."""

import json
import os
import sys
import threading
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

from handheld import app_settings  # noqa: E402
from handheld.map_manager import config, scene_library as lib  # noqa: E402


@pytest.fixture
def root(tmp_path, monkeypatch):
  monkeypatch.setattr(config, "DATA_ROOT", str(tmp_path))
  monkeypatch.setattr(config, "MAPS_ROOT", str(tmp_path / "maps"))
  monkeypatch.setattr(config, "SCENE_LIBRARY_PATH", str(tmp_path / "scene_library.json"))
  monkeypatch.setattr(app_settings, "APP_SETTINGS_PATH", str(tmp_path / "app_settings.json"))
  monkeypatch.setattr(lib, "APP_SETTINGS_PATH", str(tmp_path / "app_settings.json"), raising=False)
  return tmp_path


def _write(root, scenes):
  (root / "scene_library.json").write_text(json.dumps({"version": 1, "scenes": scenes}))


def test_upsert_refuses_to_clobber_an_unreadable_library(root):
  _write(root, [{"id": "a", "scene_name": "A"}, {"id": "b", "scene_name": "B"}])
  lib.upsert_scene({"id": "a", "scene_name": "A2"})  # creates .bak of the 2-scene file
  (root / "scene_library.json").write_text("{ truncated")
  with pytest.raises(lib.LibraryUnreadable):
    # .bak now holds the post-upsert file; corrupt it too to force the strict path
    os.remove(root / "scene_library.json.bak")
    lib.upsert_scene({"scene_name": "new"})
  # Reader path degrades to [] but the bad file is left in place for recovery.
  assert lib.load_library() == []
  assert (root / "scene_library.json").read_text() == "{ truncated"


def test_corrupt_library_restores_from_backup(root):
  _write(root, [{"id": "a", "scene_name": "A"}])
  lib.upsert_scene({"id": "b", "scene_name": "B"})  # .bak = [a], main = [a, b]
  lib.upsert_scene({"id": "c", "scene_name": "C"})  # .bak = [a, b], main = [a, b, c]
  (root / "scene_library.json").write_text("")
  ids = [s["id"] for s in lib.load_library()]
  assert ids == ["a", "b"]
  # and the main file has been rewritten from the backup
  assert [s["id"] for s in json.loads((root / "scene_library.json").read_text())["scenes"]] == ["a", "b"]


def test_missing_library_with_backup_is_restored_not_migrated(root):
  _write(root, [{"id": "a", "scene_name": "A"}])
  lib.upsert_scene({"id": "b", "scene_name": "B"})
  os.remove(root / "scene_library.json")
  assert [s["id"] for s in lib.load_library()] == ["a"]
  assert not any(s["scene_name"] == "handheld-01" for s in lib.load_library())


def test_concurrent_upserts_keep_every_scene(root):
  _write(root, [])
  errors = []

  def worker(i):
    try:
      lib.upsert_scene({"id": f"s{i:02d}", "scene_name": f"S{i}"})
    except Exception as exc:  # noqa: BLE001
      errors.append(exc)

  threads = [threading.Thread(target=worker, args=(i,)) for i in range(24)]
  for t in threads:
    t.start()
  for t in threads:
    t.join()
  assert not errors
  assert sorted(s["id"] for s in lib.load_library()) == [f"s{i:02d}" for i in range(24)]
  assert not [p for p in os.listdir(root) if p.endswith(".tmp")]


def test_app_settings_survive_corrupt_file_via_backup(root):
  app_settings.save_app_settings({"url": "https://a", "username": "u", "active_scene_id": "x"})
  app_settings.save_app_settings({"url": "https://b", "username": "u", "active_scene_id": "x"})
  (root / "app_settings.json").write_text("{ nope")
  cfg = app_settings.load_app_settings()
  assert cfg["url"] == "https://a" and cfg["active_scene_id"] == "x"
  assert not [p for p in os.listdir(root) if p.endswith(".tmp")]
