# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Handheld map manager — RTAB cloud preview, baseline cache, floor cal, save.

MapManager is imported lazily so modules like ``config`` and ``mapping_bundle``
can be tested without pulling in ROS (``rclpy``).
"""

from __future__ import annotations

__all__ = ["MapManager", "get_manager"]


def __getattr__(name: str):
    if name in ("MapManager", "get_manager"):
        from handheld.map_manager.map_manager import MapManager, get_manager

        globals()["MapManager"] = MapManager
        globals()["get_manager"] = get_manager
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
