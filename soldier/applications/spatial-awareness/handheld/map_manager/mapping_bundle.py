# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Build/extract the shared mapping-session bundle (SLAM DB + baseline).

This bundle carries the raw local SLAM artifacts (database, baseline point
cloud, metadata) uploaded as a per-method mapping artifact. A second handheld
can pull that artifact and cache it locally — the same files a single handheld
reloads on restart — instead of starting a fresh map. The renderable
``baseline.glb`` is the scene mesh and is not packed into the zip.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile

from handheld.map_manager import config

log = logging.getLogger(__name__)

_MANIFEST_NAME = "manifest.json"

# mapping_bundle.zip is the archive itself — never a member (would nest).


def _bundle_members() -> list[tuple[str, str, bool]]:
    """!(archive member name, source path, required-to-build-a-bundle)."""
    return [
        ("rtabmap.db", config.RTABMAP_DB, True),
        ("baseline_points.bin", config.BASELINE_POINTS, False),
        ("baseline_colors.bin", config.BASELINE_COLORS, False),
        ("baseline_meta.json", config.BASELINE_META, False),
        ("map_colors.json", config.MAP_COLORS, False),
    ]


def _extract_targets() -> dict[str, str]:
    # Only these exact names are ever written to disk, guarding against zip-slip
    # from a malicious or corrupt downloaded bundle.
    return {name: path for name, path, _required in _bundle_members()}


# Recalled-map geometry that must not linger from a previous local map when
# the incoming bundle omits them.  map_colors.json is a UI overlay palette,
# not per-point RGB, so it is left in place if the archive has no copy.
_CLEAR_IF_ABSENT = frozenset(
    {
        "baseline_points.bin",
        "baseline_colors.bin",
        "baseline_meta.json",
    }
)


def unusable_map_error(detail: str, *, shared: bool) -> str:
    """!Status text for a map that must not be installed or uploaded."""
    kind = "shared map" if shared else "local map"
    return f"{kind} is not reusable: {detail}"


def validate_rtabmap_db(db_path: str, *, integrity: bool = True) -> tuple[bool, str]:
    """!Check that an RTAB-Map database is usable for resume/relocalization.

    @param integrity  Run ``PRAGMA integrity_check`` (slow on multi-hundred-MB
                      databases). Local Send Map uses ``integrity=False`` after a
                      clean RTAB-Map shutdown; recalled bundles keep the full check.
    """
    try:
        uri = f"file:{os.path.abspath(db_path)}?mode=ro"
        with sqlite3.connect(uri, uri=True) as db:
            if integrity:
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    return False, "SQLite integrity check failed"
            nodes = _table_count(db, "Node")
            words = _table_count(db, "Word")
            features = _table_count(db, "Feature")
    except (OSError, sqlite3.Error) as exc:
        return False, f"RTAB-Map database check failed: {exc}"
    if nodes == 0:
        return False, "RTAB-Map database contains no nodes"
    # Vocabulary may still be in Feature after a clean stop, before Word is filled.
    if words == 0 and features == 0:
        return False, "RTAB-Map database contains no visual words"
    if words == 0:
        return True, f"{nodes} nodes, {features} features"
    return True, f"{nodes} nodes, {words} visual words"


def _table_count(db: sqlite3.Connection, table: str) -> int:
    try:
        return int(db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    except sqlite3.Error:
        return 0


def validate_bundle(zip_path: str) -> tuple[bool, str]:
    """!Validate the required SLAM database inside a bundle."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
            if "rtabmap.db" not in names:
                return False, "bundle has no rtabmap.db"
            with tempfile.TemporaryDirectory(prefix="handheld_bundle_check_") as tmp:
                db_path = os.path.join(tmp, "rtabmap.db")
                with zf.open("rtabmap.db") as src, open(db_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                return validate_rtabmap_db(db_path)
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        return False, f"mapping bundle check failed: {exc}"


def _snapshot_sqlite(src_path: str, dest_path: str) -> bool:
    """!Copy a possibly-live SQLite DB via the backup API. False if not SQLite."""
    try:
        src = sqlite3.connect(f"file:{os.path.abspath(src_path)}?mode=ro", uri=True)
        dst = sqlite3.connect(dest_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return True
    except sqlite3.Error:
        return False


def _zip_member(zf: zipfile.ZipFile, member_name: str, src_path: str) -> None:
    """!Add *src_path* to *zf*. Snapshot rtabmap.db so a live SLAM file is consistent."""
    compress = zipfile.ZIP_STORED if member_name == "rtabmap.db" else zipfile.ZIP_DEFLATED
    if member_name != "rtabmap.db":
        zf.write(src_path, member_name, compress_type=compress)
        return
    fd, tmp = tempfile.mkstemp(suffix=".db", prefix="handheld_rtabmap_snap_")
    os.close(fd)
    try:
        if not _snapshot_sqlite(src_path, tmp):
            shutil.copy2(src_path, tmp)
        zf.write(tmp, member_name, compress_type=compress)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def build_bundle(dest_zip_path: str, *, camera_id: str = "") -> bool:
    """!Package the local SLAM DB + baseline artifacts into a zip at *dest_zip_path*.

    @param camera_id  Contributing handheld's camera id, recorded in the manifest.
    @return True if a bundle was written; False if the active backend's database is missing.
    """
    required = [path for _name, path, is_required in _bundle_members() if is_required]
    if not required or not all(os.path.isfile(path) for path in required):
        log.warning("mapping_bundle: required SLAM database missing — nothing to bundle")
        return False

    manifest = {
        "version": 1,
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "contributor": camera_id,
        "members": [],
    }

    # Store the SLAM DB uncompressed. sqlite files barely shrink under DEFLATE,
    # and compressing a ~1 GB database blocks Send Map for minutes with no UI
    # progress. Smaller JSON/bin members still deflate.
    with zipfile.ZipFile(dest_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for member_name, src_path, required in _bundle_members():
            if os.path.isfile(src_path):
                _zip_member(zf, member_name, src_path)
                manifest["members"].append(member_name)
            elif required:
                log.warning("mapping_bundle: required file missing: %s", src_path)
                return False
        zf.writestr(_MANIFEST_NAME, json.dumps(manifest, indent=2))

    return True


def write_local_bundle(*, camera_id: str = "") -> tuple[bool, str]:
    """!Write the mapping-session zip next to the baseline so Send Map can PUT it.

    Call after rtabmap.db has been flushed (clean SLAM stop), or as a pre-stop
    snapshot of the on-disk DB. A new zip that has no visual words will not
    replace an existing zip that does — Scenescape rejects Word-empty bundles.

    @return (ok, path_or_error)
    """
    config.ensure_map_dir()
    dest = config.MAPPING_BUNDLE_ZIP
    fd, tmp_zip = tempfile.mkstemp(suffix=".zip", prefix="handheld_bundle_", dir=config.MAP_DIR)
    os.close(fd)
    try:
        if not build_bundle(tmp_zip, camera_id=camera_id):
            return False, "no local SLAM database to bundle — map locally first"
        valid, detail = validate_bundle(tmp_zip)
        if not valid:
            return False, detail
        new_has_words = "visual words" in detail
        if os.path.isfile(dest) and not new_has_words:
            old_valid, old_detail = validate_bundle(dest)
            if old_valid and "visual words" in old_detail:
                log.warning(
                    "New mapping dump has no visual words (%s) — keeping previous bundle (%s)",
                    detail,
                    old_detail,
                )
                return True, dest
        os.replace(tmp_zip, dest)
        tmp_zip = ""
        size_mb = os.path.getsize(dest) / (1024 * 1024)
        log.info("Wrote local mapping bundle %.1f MB → %s (%s)", size_mb, dest, detail)
        return True, dest
    finally:
        if tmp_zip:
            try:
                os.remove(tmp_zip)
            except OSError:
                pass


_MIN_GLB_BYTES = 128


def saved_mesh_ready() -> bool:
    """!True when a local baseline.glb from Save / Process scan is ready to PUT."""
    return (
        os.path.isfile(config.BASELINE_GLB)
        and os.path.getsize(config.BASELINE_GLB) >= _MIN_GLB_BYTES
    )


def saved_bundle_ready(zip_path: str | None = None) -> bool:
    """!True when mapping_bundle.zip looks like a reusable archive (no rebuild).

    Checks that the file is a zip containing the active backend's database.
    Full validation already ran when the zip was written at Save time.
    """
    path = zip_path or config.MAPPING_BUNDLE_ZIP
    if not os.path.isfile(path) or os.path.getsize(path) < 64:
        return False
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            return "rtabmap.db" in names
    except zipfile.BadZipFile:
        return False


def resolve_local_bundle(*, camera_id: str = "") -> tuple[bool, str]:
    """!Return the zip written at Save time, or an error if it is not on disk.

    Does not rebuild. Send Map should PUT this file as-is.
    @return (ok, path_or_error)
    """
    dest = config.MAPPING_BUNDLE_ZIP
    if saved_bundle_ready(dest):
        log.info("Reusing local mapping bundle %s", dest)
        return True, dest
    return False, "no saved mapping bundle — save the map locally first"


def read_manifest(zip_path: str) -> dict:
    """!Return the manifest dict from a bundle zip, or {} if absent/unreadable."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            with zf.open(_MANIFEST_NAME) as fh:
                return json.load(fh)
    except (KeyError, OSError, ValueError):
        return {}


def extract_bundle(zip_path: str) -> list[str]:
    """!Extract a downloaded mapping bundle into the local map data directories.

    Only known member names (see ``_extract_targets``) are extracted; unexpected
    archive entries are ignored. Existing local files at the destination paths
    are overwritten — callers are responsible for confirming it's safe to do so
    (e.g. SLAM is not actively running). When the archive contains the required
    ``rtabmap.db``, geometry members missing from the zip are deleted locally so
    a previous map's colours/mesh cannot linger. Archives without ``rtabmap.db``
    do not delete local files. The UI overlay palette ``map_colors.json`` is
    never deleted on absence.

    @return list of destination paths written.
    """
    config.ensure_map_dir()
    os.makedirs(config.DATA_ROOT, exist_ok=True)

    members = _bundle_members()
    required_names = [name for name, _path, is_required in members if is_required]
    written: list[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        installing = all(name in names for name in required_names)
        for member_name, dest_path in _extract_targets().items():
            if member_name not in names:
                if installing and member_name in _CLEAR_IF_ABSENT:
                    try:
                        os.remove(dest_path)
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        log.warning("mapping_bundle: failed removing stale %s: %s", dest_path, exc)
                continue
            with zf.open(member_name) as src, open(dest_path, "wb") as dst:
                dst.write(src.read())
            written.append(dest_path)

    log.info("mapping_bundle: extracted %d file(s): %s", len(written), ", ".join(written))
    return written
