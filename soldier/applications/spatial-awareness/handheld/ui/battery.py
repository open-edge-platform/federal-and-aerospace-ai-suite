# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Battery state from sysfs for the in-app indicator.

GNOME's own indicator is hidden while the app is fullscreen, so the HUD draws
one from ``/sys/class/power_supply``. Desktops without a battery report None.
"""

from __future__ import annotations

import logging
import os
import time

log = logging.getLogger(__name__)

POWER_SUPPLY_ROOT = "/sys/class/power_supply"
_CACHE_S = 10.0
_LOW_PCT = 15
_CRITICAL_PCT = 5

_cache: tuple[float, dict | None] = (0.0, None)
_warned: set[str] = set()


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _read_int(path: str) -> int | None:
    raw = _read(path)
    try:
        return int(raw) if raw not in (None, "") else None
    except ValueError:
        return None


def find_battery(root: str = POWER_SUPPLY_ROOT) -> str | None:
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return None
    for name in names:
        if _read(os.path.join(root, name, "type")) == "Battery":
            return os.path.join(root, name)
    return None


def read_battery(root: str = POWER_SUPPLY_ROOT) -> dict | None:
    """!``{percent, state, minutes_left, present}`` or None without a battery."""
    path = find_battery(root)
    if path is None:
        return None
    present = _read_int(os.path.join(path, "present"))
    if present == 0:
        return {"percent": 0, "state": "unknown", "minutes_left": None, "present": False}
    percent = _read_int(os.path.join(path, "capacity"))
    raw_state = (_read(os.path.join(path, "status")) or "").lower()
    state = {
        "charging": "charging",
        "discharging": "discharging",
        "full": "full",
        "not charging": "full",
    }.get(raw_state, "unknown")

    minutes = None
    if state == "discharging":
        # Prefer the kernel's estimate; otherwise charge / current, both in µ-units.
        secs = _read_int(os.path.join(path, "time_to_empty_now"))
        if secs:
            minutes = max(0, secs // 60)
        else:
            charge = _read_int(os.path.join(path, "charge_now"))
            current = _read_int(os.path.join(path, "current_now"))
            if charge is None or current is None:
                energy = _read_int(os.path.join(path, "energy_now"))
                power = _read_int(os.path.join(path, "power_now"))
                charge, current = energy, power
            if charge and current and current > 0:
                minutes = int(charge / current * 60)
    return {
        "percent": max(0, min(100, percent if percent is not None else 0)),
        "state": state,
        "minutes_left": minutes,
        "present": True,
    }


def battery_status() -> dict | None:
    """!Cached :func:`read_battery` plus one-shot low-battery notices."""
    global _cache
    now = time.monotonic()
    ts, cached = _cache
    if now - ts < _CACHE_S:
        return cached
    info = read_battery()
    _cache = (now, info)
    _notify_low(info)
    return info


def _notify_low(info: dict | None) -> None:
    if not info or not info.get("present") or info.get("state") != "discharging":
        if info and info.get("state") in ("charging", "full"):
            _warned.clear()
        return
    pct = info["percent"]
    try:
        from handheld.ui.notify import user_notice
    except Exception:  # pragma: no cover - UI not loaded in tests
        return
    if pct <= _CRITICAL_PCT and "critical" not in _warned:
        _warned.update({"critical", "low"})
        user_notice(
            f"Battery critical ({pct}%) — plug in now; the map autosaves when mapping stops",
            "error",
        )
    elif pct <= _LOW_PCT and "low" not in _warned:
        _warned.add("low")
        user_notice(f"Battery low ({pct}%)", "warning")
