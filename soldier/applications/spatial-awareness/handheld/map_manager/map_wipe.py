# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Remove every on-disk scan artifact so Delete Map is a clean slate."""

import logging
import os
import shutil

log = logging.getLogger(__name__)

# Viewer palette, not scan geometry. A cleared scene keeps the user's colors.
_KEEP_IN_MAP_DIR = frozenset({"map_colors.json"})


def _legacy_database(name: str) -> bool:
    return name == "rtabmap.db" or name.startswith("rtabmap.db.") or name.startswith("rtabmap.db-")


def _remove(path: str, failed: list) -> None:
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        log.warning("Could not remove map artifact %s: %s", path, exc)
        failed.append(path)


def wipe_map_directory(map_dir: str) -> list:
    """!Delete the active scene archive. Leaves ``map_colors.json`` in place."""
    failed = []
    if not map_dir or not os.path.isdir(map_dir):
        return failed
    for name in os.listdir(map_dir):
        if name in _KEEP_IN_MAP_DIR:
            continue
        _remove(os.path.join(map_dir, name), failed)
    return failed


def wipe_legacy_databases(data_root: str) -> list:
    """!Delete the pre-scene ``rtabmap.db`` and its quarantine copies.

    Those files sit next to ``maps/`` and are not any scene's archive. A clear
    that only deletes ``maps/<id>/rtabmap.db`` leaves the old scan on disk.
    """
    failed = []
    if not data_root or not os.path.isdir(data_root):
        return failed
    for name in os.listdir(data_root):
        if not _legacy_database(name):
            continue
        path = os.path.join(data_root, name)
        if os.path.isdir(path):
            continue
        _remove(path, failed)
    return failed


def wipe_scene_files(map_dir: str, data_root: str) -> list:
    """!Scene archive plus leftover global databases. Returns paths that remain."""
    failed = []
    failed.extend(wipe_map_directory(map_dir))
    failed.extend(wipe_legacy_databases(data_root))
    return failed
