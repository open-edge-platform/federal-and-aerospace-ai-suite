# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Round-trip and safety tests for the shared mapping-session bundle."""

import importlib.util
import sqlite3
import sys
import types
import zipfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _ensure_pkg(name: str, path: Path):
  if name not in sys.modules:
    pkg = types.ModuleType(name)
    pkg.__path__ = [str(path)]
    pkg.__package__ = name
    sys.modules[name] = pkg
  return sys.modules[name]


def _load_module(relpath: str, modname: str):
  existing = sys.modules.get(modname)
  if existing is not None and getattr(existing, "__file__", None):
    return existing
  path = _ROOT / relpath
  spec = importlib.util.spec_from_file_location(modname, path)
  mod = importlib.util.module_from_spec(spec)
  sys.modules[modname] = mod
  spec.loader.exec_module(mod)
  return mod


def _load_bundle_modules():
  existing = sys.modules.get("handheld.map_manager")
  if existing is not None and getattr(existing, "__file__", None):
    from handheld.map_manager import config as cfg
    from handheld.map_manager import mapping_bundle as mb
    return cfg, mb
  _ensure_pkg("handheld", _ROOT / "handheld")
  _ensure_pkg("handheld.map_manager", _ROOT / "handheld" / "map_manager")
  cfg = _load_module("handheld/map_manager/config.py", "handheld.map_manager.config")
  mb = _load_module(
    "handheld/map_manager/mapping_bundle.py",
    "handheld.map_manager.mapping_bundle",
  )
  return cfg, mb


config, mapping_bundle = _load_bundle_modules()


def _write_rtabmap_db(path, *, nodes=2, words=4):
  with sqlite3.connect(path) as db:
    db.execute("CREATE TABLE Node (id INTEGER PRIMARY KEY)")
    db.execute("CREATE TABLE Word (id INTEGER PRIMARY KEY)")
    db.executemany("INSERT INTO Node (id) VALUES (?)", [(i,) for i in range(1, nodes + 1)])
    db.executemany("INSERT INTO Word (id) VALUES (?)", [(i,) for i in range(1, words + 1)])
    db.commit()


def _write_bundle(zip_path, db_path):
  with zipfile.ZipFile(zip_path, "w") as zf:
    zf.write(db_path, "rtabmap.db")


def _patch_paths(monkeypatch, tmp_path):
  map_dir = tmp_path / "map"
  data_root = tmp_path / "data"
  monkeypatch.setattr(config, "MAP_DIR", str(map_dir))
  monkeypatch.setattr(config, "DATA_ROOT", str(data_root))
  monkeypatch.setattr(config, "RTABMAP_DB", str(data_root / "rtabmap.db"))
  monkeypatch.setattr(config, "BASELINE_POINTS", str(map_dir / "baseline_points.bin"))
  monkeypatch.setattr(config, "BASELINE_COLORS", str(map_dir / "baseline_colors.bin"))
  monkeypatch.setattr(config, "BASELINE_META", str(map_dir / "baseline_meta.json"))
  monkeypatch.setattr(config, "BASELINE_GLB", str(map_dir / "baseline.glb"))
  monkeypatch.setattr(config, "MAP_COLORS", str(map_dir / "map_colors.json"))
  monkeypatch.setattr(config, "MAPPING_BUNDLE_ZIP", str(map_dir / "mapping_bundle.zip"))
  map_dir.mkdir(parents=True, exist_ok=True)
  data_root.mkdir(parents=True, exist_ok=True)
  return map_dir, data_root


def test_build_bundle_requires_rtabmap_db(tmp_path, monkeypatch):
  _patch_paths(monkeypatch, tmp_path)
  ok = mapping_bundle.build_bundle(str(tmp_path / "out.zip"), camera_id="handheld-01")
  assert ok is False


def test_build_and_extract_round_trip(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  (data_root / "rtabmap.db").write_bytes(b"fake-rtabmap-db")
  (map_dir / "baseline_points.bin").write_bytes(b"fake-points")
  (map_dir / "baseline_colors.bin").write_bytes(b"fake-colors")
  (map_dir / "baseline_meta.json").write_text("{}")

  bundle_path = tmp_path / "bundle.zip"
  assert mapping_bundle.build_bundle(str(bundle_path), camera_id="handheld-01") is True
  with zipfile.ZipFile(bundle_path) as zf:
    assert zf.getinfo("rtabmap.db").compress_type == zipfile.ZIP_STORED

  manifest = mapping_bundle.read_manifest(str(bundle_path))
  assert manifest["contributor"] == "handheld-01"
  assert "rtabmap.db" in manifest["members"]
  assert "baseline_colors.bin" in manifest["members"]
  assert "baseline.glb" not in manifest["members"]

  # Simulate a second handheld: wipe local files, then extract.
  (data_root / "rtabmap.db").unlink()
  (map_dir / "baseline_points.bin").unlink()
  (map_dir / "baseline_colors.bin").unlink()
  written = mapping_bundle.extract_bundle(str(bundle_path))

  assert str(config.RTABMAP_DB) in written
  assert str(config.BASELINE_COLORS) in written
  assert (data_root / "rtabmap.db").read_bytes() == b"fake-rtabmap-db"
  assert (map_dir / "baseline_points.bin").read_bytes() == b"fake-points"
  assert (map_dir / "baseline_colors.bin").read_bytes() == b"fake-colors"


def test_extract_bundle_ignores_unknown_entries(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  (data_root / "rtabmap.db").write_bytes(b"keep-db")
  (map_dir / "baseline.glb").write_bytes(b"keep-mesh")
  (map_dir / "baseline_colors.bin").write_bytes(b"keep-colors")
  bundle_path = tmp_path / "malicious.zip"
  with zipfile.ZipFile(bundle_path, "w") as zf:
    zf.writestr("../../etc/passwd", "not today")
    zf.writestr("manifest.json", "{}")

  written = mapping_bundle.extract_bundle(str(bundle_path))

  assert written == []
  assert not (tmp_path.parent.parent / "etc" / "passwd").exists()
  assert (data_root / "rtabmap.db").read_bytes() == b"keep-db"
  assert (map_dir / "baseline.glb").read_bytes() == b"keep-mesh"
  assert (map_dir / "baseline_colors.bin").read_bytes() == b"keep-colors"


def test_extract_bundle_drops_stale_optional_members(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  (data_root / "rtabmap.db").write_bytes(b"old-db")
  (map_dir / "baseline_colors.bin").write_bytes(b"old-room-colors")
  (map_dir / "baseline_points.bin").write_bytes(b"old-points")
  (map_dir / "map_colors.json").write_text('{"baseline": "#ff0000"}')

  bundle_path = tmp_path / "bundle.zip"
  with zipfile.ZipFile(bundle_path, "w") as zf:
    zf.writestr("rtabmap.db", b"new-db")
    zf.writestr("baseline_points.bin", b"new-points")

  written = mapping_bundle.extract_bundle(str(bundle_path))

  assert str(config.RTABMAP_DB) in written
  assert (data_root / "rtabmap.db").read_bytes() == b"new-db"
  assert (map_dir / "baseline_points.bin").read_bytes() == b"new-points"
  assert not (map_dir / "baseline_colors.bin").exists()
  assert (map_dir / "map_colors.json").read_text() == '{"baseline": "#ff0000"}'


def test_validate_rtabmap_db_accepts_nodes_and_words(tmp_path):
  db_path = tmp_path / "rtabmap.db"
  _write_rtabmap_db(db_path, nodes=3, words=5)
  ok, detail = mapping_bundle.validate_rtabmap_db(str(db_path))
  assert ok is True
  assert "3 nodes" in detail
  assert "5 visual words" in detail


def test_validate_rtabmap_db_rejects_empty_nodes(tmp_path):
  db_path = tmp_path / "rtabmap.db"
  _write_rtabmap_db(db_path, nodes=0, words=4)
  ok, detail = mapping_bundle.validate_rtabmap_db(str(db_path))
  assert ok is False
  assert "no nodes" in detail


def test_validate_rtabmap_db_rejects_empty_words(tmp_path):
  db_path = tmp_path / "rtabmap.db"
  _write_rtabmap_db(db_path, nodes=2, words=0)
  ok, detail = mapping_bundle.validate_rtabmap_db(str(db_path))
  assert ok is False
  assert "no visual words" in detail


def test_validate_rtabmap_db_rejects_garbage_file(tmp_path):
  db_path = tmp_path / "rtabmap.db"
  db_path.write_bytes(b"not-a-sqlite-database")
  ok, detail = mapping_bundle.validate_rtabmap_db(str(db_path))
  assert ok is False
  assert "RTAB-Map database check failed" in detail


def test_validate_rtabmap_db_skip_integrity_still_requires_nodes(tmp_path, monkeypatch):
  db_path = tmp_path / "rtabmap.db"
  _write_rtabmap_db(db_path)

  real_connect = mapping_bundle.sqlite3.connect

  class _Conn:
    def __init__(self, inner):
      self._inner = inner

    def __enter__(self):
      return self

    def __exit__(self, *exc):
      return self._inner.__exit__(*exc)

    def execute(self, sql, *args, **kwargs):
      if "integrity_check" in str(sql).lower():
        raise AssertionError("integrity_check must not run when integrity=False")
      return self._inner.execute(sql, *args, **kwargs)

  monkeypatch.setattr(
    mapping_bundle.sqlite3,
    "connect",
    lambda *a, **k: _Conn(real_connect(*a, **k)),
  )
  ok, detail = mapping_bundle.validate_rtabmap_db(str(db_path), integrity=False)
  assert ok is True
  assert "nodes" in detail


def test_validate_rtabmap_db_rejects_integrity_failure(tmp_path, monkeypatch):
  db_path = tmp_path / "rtabmap.db"
  _write_rtabmap_db(db_path)

  real_connect = mapping_bundle.sqlite3.connect

  class _Conn:
    def __init__(self, inner):
      self._inner = inner

    def __enter__(self):
      return self

    def __exit__(self, *exc):
      return self._inner.__exit__(*exc)

    def execute(self, sql, *args, **kwargs):
      if "integrity_check" in str(sql).lower():
        class _Row:
          def fetchone(self):
            return ("*** in database disk image is malformed",)
        return _Row()
      return self._inner.execute(sql, *args, **kwargs)

  monkeypatch.setattr(
    mapping_bundle.sqlite3,
    "connect",
    lambda *a, **k: _Conn(real_connect(*a, **k)),
  )
  ok, detail = mapping_bundle.validate_rtabmap_db(str(db_path))
  assert ok is False
  assert detail == "SQLite integrity check failed"


def test_extract_preserves_required_db_when_absent_from_zip(tmp_path, monkeypatch):
  _map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  (data_root / "rtabmap.db").write_bytes(b"keep-local-db")
  bundle_path = tmp_path / "no-db.zip"
  with zipfile.ZipFile(bundle_path, "w") as zf:
    zf.writestr("baseline_points.bin", b"new-points")

  written = mapping_bundle.extract_bundle(str(bundle_path))

  assert str(config.RTABMAP_DB) not in written
  assert (data_root / "rtabmap.db").read_bytes() == b"keep-local-db"


def test_validate_bundle_requires_rtabmap_db(tmp_path):
  bundle_path = tmp_path / "bundle.zip"
  with zipfile.ZipFile(bundle_path, "w") as zf:
    zf.writestr("manifest.json", "{}")
  ok, detail = mapping_bundle.validate_bundle(str(bundle_path))
  assert ok is False
  assert "no rtabmap.db" in detail


def test_validate_bundle_accepts_reusable_db(tmp_path):
  db_path = tmp_path / "rtabmap.db"
  bundle_path = tmp_path / "bundle.zip"
  _write_rtabmap_db(db_path)
  _write_bundle(bundle_path, db_path)
  ok, detail = mapping_bundle.validate_bundle(str(bundle_path))
  assert ok is True
  assert "nodes" in detail


def test_validate_bundle_rejects_empty_vocabulary(tmp_path):
  db_path = tmp_path / "rtabmap.db"
  bundle_path = tmp_path / "bundle.zip"
  _write_rtabmap_db(db_path, nodes=2, words=0)
  _write_bundle(bundle_path, db_path)
  ok, detail = mapping_bundle.validate_bundle(str(bundle_path))
  assert ok is False
  assert "no visual words" in detail


def test_unusable_map_error_text():
  assert mapping_bundle.unusable_map_error("no visual words", shared=True) == (
    "shared map is not reusable: no visual words"
  )
  assert mapping_bundle.unusable_map_error("no nodes", shared=False) == (
    "local map is not reusable: no nodes"
  )


def _make_rtabmap_db(path, *, words=True, features=False):
  db = sqlite3.connect(path)
  db.execute("CREATE TABLE Node (id INTEGER PRIMARY KEY)")
  db.execute("CREATE TABLE Word (id INTEGER PRIMARY KEY)")
  db.execute("CREATE TABLE Feature (id INTEGER PRIMARY KEY)")
  db.execute("INSERT INTO Node VALUES (1)")
  if words:
    db.execute("INSERT INTO Word VALUES (1)")
  if features:
    db.execute("INSERT INTO Feature VALUES (1)")
  db.commit()
  db.close()


def test_write_local_bundle_saves_reusable_zip(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  _make_rtabmap_db(data_root / "rtabmap.db")
  (map_dir / "baseline.glb").write_bytes(b"fake-glb")

  ok, dest = mapping_bundle.write_local_bundle(camera_id="handheld-01")
  assert ok is True
  assert dest == config.MAPPING_BUNDLE_ZIP
  assert (map_dir / "mapping_bundle.zip").is_file()

  names = zipfile.ZipFile(dest).namelist()
  assert "rtabmap.db" in names
  assert "baseline.glb" not in names  # the mesh travels via the scene's map field
  assert "mapping_bundle.zip" not in names
  valid, detail = mapping_bundle.validate_bundle(dest)
  assert valid, detail


def test_write_local_bundle_does_not_nest_existing_zip(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  _make_rtabmap_db(data_root / "rtabmap.db")
  (map_dir / "mapping_bundle.zip").write_bytes(b"stale-zip")

  ok, dest = mapping_bundle.write_local_bundle(camera_id="handheld-01")
  assert ok is True
  names = zipfile.ZipFile(dest).namelist()
  assert "mapping_bundle.zip" not in names
  assert names.count("rtabmap.db") == 1


def test_write_local_bundle_rejects_empty_db(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  db = sqlite3.connect(data_root / "rtabmap.db")
  db.execute("CREATE TABLE Node (id INTEGER PRIMARY KEY)")
  db.execute("CREATE TABLE Word (id INTEGER PRIMARY KEY)")
  db.commit()
  db.close()

  ok, detail = mapping_bundle.write_local_bundle(camera_id="handheld-01")
  assert ok is False
  assert "no nodes" in detail
  assert not (map_dir / "mapping_bundle.zip").exists()


def test_resolve_local_bundle_reuses_saved_zip(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  _make_rtabmap_db(data_root / "rtabmap.db")
  ok, dest = mapping_bundle.write_local_bundle(camera_id="handheld-01")
  assert ok is True
  mtime = (map_dir / "mapping_bundle.zip").stat().st_mtime_ns

  ok, reused = mapping_bundle.resolve_local_bundle(camera_id="handheld-01")
  assert ok is True
  assert reused == dest
  assert (map_dir / "mapping_bundle.zip").stat().st_mtime_ns == mtime


def test_saved_mesh_and_bundle_ready(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  assert mapping_bundle.saved_mesh_ready() is False
  assert mapping_bundle.saved_bundle_ready() is False

  (map_dir / "baseline.glb").write_bytes(b"x" * 200)
  assert mapping_bundle.saved_mesh_ready() is True

  _make_rtabmap_db(data_root / "rtabmap.db")
  ok, dest = mapping_bundle.write_local_bundle(camera_id="handheld-01")
  assert ok is True
  assert mapping_bundle.saved_bundle_ready(dest) is True

  (map_dir / "mapping_bundle.zip").write_bytes(b"not-a-zip")
  assert mapping_bundle.saved_bundle_ready() is False


def test_resolve_local_bundle_does_not_rebuild(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  _make_rtabmap_db(data_root / "rtabmap.db")
  (map_dir / "mapping_bundle.zip").write_bytes(b"not-a-zip")

  ok, detail = mapping_bundle.resolve_local_bundle(camera_id="handheld-01")
  assert ok is False
  assert "save the map locally first" in detail


def test_validate_rtabmap_db_accepts_features_without_words(tmp_path):
  db_path = tmp_path / "rtabmap.db"
  db = sqlite3.connect(db_path)
  db.execute("CREATE TABLE Node (id INTEGER PRIMARY KEY)")
  db.execute("CREATE TABLE Word (id INTEGER PRIMARY KEY)")
  db.execute("CREATE TABLE Feature (id INTEGER PRIMARY KEY)")
  db.execute("INSERT INTO Node VALUES (1)")
  db.execute("INSERT INTO Feature VALUES (1)")
  db.commit()
  db.close()

  valid, detail = mapping_bundle.validate_rtabmap_db(str(db_path))
  assert valid is True
  assert "features" in detail


def test_write_local_bundle_keeps_zip_that_has_visual_words(tmp_path, monkeypatch):
  map_dir, data_root = _patch_paths(monkeypatch, tmp_path)
  _make_rtabmap_db(data_root / "rtabmap.db", words=True)
  ok, dest = mapping_bundle.write_local_bundle(camera_id="handheld-01")
  assert ok is True
  mtime = (map_dir / "mapping_bundle.zip").stat().st_mtime_ns

  (data_root / "rtabmap.db").unlink()
  _make_rtabmap_db(data_root / "rtabmap.db", words=False, features=True)
  ok, kept = mapping_bundle.write_local_bundle(camera_id="handheld-01")
  assert ok is True
  assert kept == dest
  assert (map_dir / "mapping_bundle.zip").stat().st_mtime_ns == mtime
  valid, detail = mapping_bundle.validate_bundle(dest)
  assert valid and "visual words" in detail
