# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Delete Map removes the scene archive and leftover global databases."""

from pathlib import Path

from handheld.map_manager.map_wipe import wipe_scene_files


def test_wipe_removes_scene_scan_and_legacy_database(tmp_path):
  data = tmp_path / "data"
  scene = data / "maps" / "scene-a"
  other = data / "maps" / "scene-b"
  scene.mkdir(parents=True)
  other.mkdir(parents=True)
  (scene / "rtabmap.db").write_bytes(b"scene-db")
  (scene / "rtabmap.db-wal").write_bytes(b"wal")
  (scene / "baseline.glb").write_bytes(b"mesh")
  (scene / "contributor.glb").write_bytes(b"contrib")
  (scene / "mapping_bundle.zip").write_bytes(b"zip")
  (scene / "session_map.bin").write_bytes(b"pts")
  (scene / "map_colors.json").write_text("{}\n", encoding="utf-8")
  nested = scene / "tmp"
  nested.mkdir()
  (nested / "handheld_bundle_x.zip").write_bytes(b"tmp")
  (other / "rtabmap.db").write_bytes(b"keep-other-scene")
  (data / "rtabmap.db").write_bytes(b"legacy")
  (data / "rtabmap.db.corrupt-20260922T000000Z").write_bytes(b"quarantine")
  (data / "rtabmap.db-shm").write_bytes(b"shm")
  (data / "app_settings.json").write_text("{}\n", encoding="utf-8")
  (data / "map").mkdir()
  (data / "map" / "map_colors.json").write_text("{}\n", encoding="utf-8")

  failed = wipe_scene_files(str(scene), str(data))

  assert failed == []
  assert sorted(p.name for p in scene.iterdir()) == ["map_colors.json"]
  assert (other / "rtabmap.db").read_bytes() == b"keep-other-scene"
  assert not (data / "rtabmap.db").exists()
  assert not (data / "rtabmap.db.corrupt-20260922T000000Z").exists()
  assert not (data / "rtabmap.db-shm").exists()
  assert (data / "app_settings.json").is_file()
  assert (data / "map" / "map_colors.json").is_file()


def test_wipe_missing_directories_is_a_noop():
  missing = Path("/tmp/scenescape-wipe-does-not-exist")
  assert wipe_scene_files(str(missing / "map"), str(missing)) == []


def test_sessions_follow_the_active_scene(tmp_path, monkeypatch):
  """Keyframe sessions are per scene; clearing one scene leaves the other's."""
  from handheld.map_manager import config
  monkeypatch.setattr(config, "DATA_ROOT", str(tmp_path))
  monkeypatch.setattr(config, "MAPS_ROOT", str(tmp_path / "maps"))
  config.set_active_scene("a")
  assert config.SESSIONS_DIR == str(tmp_path / "maps" / "a" / "sessions")
  config.set_active_scene("b")
  assert config.SESSIONS_DIR == str(tmp_path / "maps" / "b" / "sessions")
  config.set_active_scene(None)
