# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!System telemetry for the HUD strip: CPU %, iGPU busy %, package temperature, battery.

Sampled at 1 Hz in a background thread with a short history so sparklines are
populated the moment the page loads. All sources are procfs/sysfs reads.
"""

from __future__ import annotations

import glob
import logging
import os
import threading
import time
from collections import deque

from handheld.ui.battery import battery_status

log = logging.getLogger(__name__)

HISTORY = 60
PERIOD_S = 1.0
_lock = threading.Lock()
_thread: threading.Thread | None = None
_hist = {k: deque(maxlen=HISTORY) for k in ("cpu", "gpu", "temp", "battery")}
_latest: dict = {}
_prev_cpu: tuple[int, int] | None = None
_prev_gpu: tuple[float, int] | None = None


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def read_cpu_times(stat_path: str = "/proc/stat") -> tuple[int, int] | None:
    """!(busy_jiffies, total_jiffies) from the aggregate ``cpu`` line."""
    line = _read(stat_path)
    if not line:
        return None
    first = line.splitlines()[0].split()
    if len(first) < 5 or first[0] != "cpu":
        return None
    vals = [int(v) for v in first[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)  # idle + iowait
    total = sum(vals)
    return total - idle, total


def cpu_percent(now: tuple[int, int] | None, prev: tuple[int, int] | None) -> float | None:
    if now is None or prev is None:
        return None
    dbusy, dtotal = now[0] - prev[0], now[1] - prev[1]
    if dtotal <= 0:
        return None
    return max(0.0, min(100.0, 100.0 * dbusy / dtotal))


def find_gpu_idle_file() -> str | None:
    """!xe driver GT idle residency counter (ms); None on other GPUs."""
    hits = sorted(glob.glob("/sys/class/drm/card*/device/tile*/gt*/gtidle/idle_residency_ms"))
    return hits[0] if hits else None


def gpu_percent(
    idle_ms_now: int | None, t_now: float, prev: tuple[float, int] | None
) -> float | None:
    if idle_ms_now is None or prev is None:
        return None
    dt_ms = (t_now - prev[0]) * 1000.0
    if dt_ms <= 0:
        return None
    idle_frac = (idle_ms_now - prev[1]) / dt_ms
    return max(0.0, min(100.0, 100.0 * (1.0 - idle_frac)))


def find_package_temp_file() -> str | None:
    """!CPU package temperature input: coretemp 'Package id 0', else x86_pkg_temp zone."""
    for hw in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        if _read(os.path.join(hw, "name")) != "coretemp":
            continue
        for label in sorted(glob.glob(os.path.join(hw, "temp*_label"))):
            if (_read(label) or "").startswith("Package id"):
                return label.replace("_label", "_input")
    for zone in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        if _read(os.path.join(zone, "type")) in ("x86_pkg_temp", "TCPU"):
            return os.path.join(zone, "temp")
    return None


def read_temp_c(path: str | None) -> float | None:
    raw = _read(path) if path else None
    try:
        return int(raw) / 1000.0 if raw else None
    except ValueError:
        return None


class _Sources:
    def __init__(self) -> None:
        self.gpu_idle = find_gpu_idle_file()
        self.temp = find_package_temp_file()


def _sample(src: _Sources) -> None:
    global _prev_cpu, _prev_gpu
    now = time.monotonic()
    cpu_now = read_cpu_times()
    cpu = cpu_percent(cpu_now, _prev_cpu)
    _prev_cpu = cpu_now

    gpu = None
    if src.gpu_idle:
        raw = _read(src.gpu_idle)
        idle_ms = int(raw) if raw and raw.isdigit() else None
        gpu = gpu_percent(idle_ms, now, _prev_gpu)
        if idle_ms is not None:
            _prev_gpu = (now, idle_ms)

    temp = read_temp_c(src.temp)
    bat = battery_status()
    bat_pct = bat["percent"] if bat and bat.get("present") else None

    with _lock:
        for key, val in (("cpu", cpu), ("gpu", gpu), ("temp", temp), ("battery", bat_pct)):
            if val is not None:
                _hist[key].append(round(float(val), 1))
        _latest.update(
            {
                "cpu": cpu,
                "gpu": gpu,
                "temp": temp,
                "battery": bat,
                "gpu_available": src.gpu_idle is not None,
                "temp_available": src.temp is not None,
            }
        )


def _run() -> None:
    src = _Sources()
    log.info("telemetry: gpu=%s temp=%s", src.gpu_idle or "n/a", src.temp or "n/a")
    while True:
        try:
            _sample(src)
        except Exception:
            log.debug("telemetry sample failed", exc_info=True)
        time.sleep(PERIOD_S)


def ensure_running() -> None:
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return
        _thread = threading.Thread(target=_run, daemon=True, name="telemetry")
        _thread.start()


def snapshot() -> dict:
    """!Latest values plus per-metric history for the HUD sparklines."""
    ensure_running()
    with _lock:
        out = dict(_latest)
        out["history"] = {k: list(v) for k, v in _hist.items()}
    return out
