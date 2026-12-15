# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Platform metrics from the stock metrics-manager.

The poller reads `GET /api/v1/metrics/latest` at 1 Hz (the only query endpoint
that returns data on metrics-manager 2026.3.0) and normalizes the series into a
fixed panel schema. Every value is either a number or null with a reason in
`na`, so the UI never shows a silent zero:

* `not_reported`  the series does not exist (collector missing on this host)
* `unavailable`   the collector reports its -1 sentinel (e.g. NPU power)
* `stale`         the newest sample is older than STALE_S
* `no_data`       metrics-manager is unreachable
"""

from __future__ import annotations

import asyncio
import collections
import logging
import time
from collections.abc import Iterable
from typing import Any

import httpx

from .events import Broadcaster

log = logging.getLogger("docassist.metrics")

STALE_S = 5.0
HISTORY = 300
GPU_ENGINES = ("ccs", "bcs")
ALIASES = {
    "cpu_power": ("powerstat_package_current_power_consumption_watts", "powerstat_package_current_power_consumption"),
}


def _value(series: dict) -> float | None:
    fields = series.get("fields") or {}
    value = fields.get("value")
    if value is None and len(fields) == 1:
        value = next(iter(fields.values()))
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class _Index:
    def __init__(self, series: Iterable[dict], now_ns: int):
        self.now_ns = now_ns
        self.by_name: dict[str, list[dict]] = collections.defaultdict(list)
        for s in series:
            if isinstance(s, dict) and s.get("name"):
                self.by_name[s["name"]].append(s)

    def find(self, name: str, **tags: str) -> dict | None:
        for s in self.by_name.get(name, []):
            t = s.get("tags") or {}
            if all(t.get(k) == v for k, v in tags.items()):
                return s
        return None

    def prefix(self, name: str, tag: str, prefix: str) -> dict | None:
        for s in self.by_name.get(name, []):
            if str((s.get("tags") or {}).get(tag, "")).startswith(prefix):
                return s
        return None


class Normalizer:
    def __init__(self, now: float | None = None):
        self.now = now if now is not None else time.time()
        self.na: dict[str, str] = {}

    def read(
        self, key: str, series: dict | None, scale: float = 1.0, digits: int = 1, sentinel: bool = False
    ) -> float | None:
        if series is None:
            self.na[key] = "not_reported"
            return None
        ts = series.get("timestamp")
        if isinstance(ts, (int, float)) and ts > 0:
            age = self.now - (ts / 1e9 if ts > 1e12 else ts)
            if age > STALE_S:
                self.na[key] = "stale"
                return None
        value = _value(series)
        if value is None:
            self.na[key] = "not_reported"
            return None
        if sentinel and value < 0:
            self.na[key] = "unavailable"
            return None
        return round(value * scale, digits)


def normalize(payload: dict | None, now: float | None = None) -> dict:
    now = now if now is not None else time.time()
    n = Normalizer(now)
    if payload is None:
        snapshot = empty_snapshot(now)
        snapshot["na"] = {"all": "no_data"}
        return snapshot
    idx = _Index((payload.get("metrics") or {}).values(), int(now * 1e9))

    user = n.read("cpu.user", idx.find("cpu_usage_user"))
    system = n.read("cpu.system", idx.find("cpu_usage_system"))
    idle = n.read("cpu.idle", idx.find("cpu_usage_idle"))
    cpu_power = None
    for name in ALIASES["cpu_power"]:
        if idx.find(name):
            cpu_power = n.read("cpu.power_w", idx.find(name))
            break
    else:
        # The GPU plugin reports package power on Intel GPUs; RAPL (intel_powerstat) may be absent.
        cpu_power = n.read("cpu.power_w", idx.find("gpu_power_power_w", type="pkg_cur_power"))
    cpu = {
        "user": user,
        "system": system,
        "idle": idle,
        "overall": round(100.0 - idle, 1) if idle is not None else None,
        "freq_mhz": n.read("cpu.freq_mhz", idx.find("cpu_frequency_avg_frequency_hz"), scale=1e-6, digits=0),
        "temp_c": n.read("cpu.temp_c", idx.prefix("temp_temp", "sensor", "coretemp_package_id_")),
        "power_w": cpu_power,
    }
    if cpu["overall"] is None:
        n.na["cpu.overall"] = n.na.get("cpu.idle", "not_reported")

    engines: dict[str, float | None] = {}
    for engine in GPU_ENGINES:
        series = idx.find("gpu_engine_usage_usage", engine=engine)
        if series is not None:
            engines[engine] = n.read(f"gpu.engines.{engine}", series)
    present = [v for v in engines.values() if v is not None]
    gpu_power = idx.find("gpu_power_power_w", type="gpu_cur_power")
    gpu = {
        "engines": engines,
        "overall": max(present) if present else None,
        "overall_method": "max_engine",
        "freq_mhz": n.read(
            "gpu.freq_mhz", idx.find("gpu_frequency_cur_freq_hz", type="cur_freq"), scale=1e-6, digits=0
        ),
        "power_w": n.read("gpu.power_w", gpu_power),
    }
    if not present:
        n.na["gpu.overall"] = "not_reported" if not engines else "stale"

    npu = {
        "utilization": n.read("npu.utilization", idx.find("npu_utilization"), sentinel=True),
        "freq_mhz": n.read("npu.freq_mhz", idx.find("npu_frequency_hz"), scale=1e-6, digits=0, sentinel=True),
        "power_w": n.read("npu.power_w", idx.find("npu_power_w"), digits=2, sentinel=True),
        "temp_c": n.read("npu.temp_c", idx.find("npu_temperature_c"), sentinel=True),
        "bandwidth_gbps": n.read(
            "npu.bandwidth_gbps", idx.find("npu_bandwidth_bytes_per_second"), scale=1e-9, digits=2, sentinel=True
        ),
        "memory_mb": n.read("npu.memory_mb", idx.find("npu_memory_bytes"), scale=1 / 2**20, digits=0, sentinel=True),
    }

    used = n.read("memory.used_gb", idx.find("mem_used"), scale=1 / 2**30, digits=2)
    total = n.read("memory.total_gb", idx.find("mem_total"), scale=1 / 2**30, digits=2)
    memory = {
        "used_gb": used,
        "total_gb": total,
        "used_pct": n.read("memory.used_pct", idx.find("mem_used_percent")),
        "bandwidth_gbps": None,
    }
    n.na["memory.bandwidth_gbps"] = "not_reported"

    battery = {
        "capacity_pct": n.read("battery.capacity_pct", idx.find("battery_capacity_pct"), digits=0),
        "power_w": n.read("battery.power_w", idx.find("battery_power_w"), digits=2),
    }
    throttle = {
        "package": n.read("throttle.package", idx.find("thermal_throttle_package_count"), digits=0),
        "core_max": n.read("throttle.core_max", idx.find("thermal_throttle_core_count_max"), digits=0),
    }
    return {
        "ts": now,
        "source": "metrics-manager",
        "series": sum(len(v) for v in idx.by_name.values()),
        "cpu": cpu,
        "gpu": gpu,
        "npu": npu,
        "memory": memory,
        "battery": battery,
        "throttle": throttle,
        "na": n.na,
    }


def empty_snapshot(now: float) -> dict:
    return {
        "ts": now,
        "source": "metrics-manager",
        "series": 0,
        "cpu": {k: None for k in ("user", "system", "idle", "overall", "freq_mhz", "temp_c", "power_w")},
        "gpu": {"engines": {}, "overall": None, "overall_method": "max_engine", "freq_mhz": None, "power_w": None},
        "npu": {k: None for k in ("utilization", "freq_mhz", "power_w", "temp_c", "bandwidth_gbps", "memory_mb")},
        "memory": {"used_gb": None, "total_gb": None, "used_pct": None, "bandwidth_gbps": None},
        "battery": {"capacity_pct": None, "power_w": None},
        "throttle": {"package": None, "core_max": None},
        "na": {},
    }


class MetricsService:
    def __init__(
        self,
        base_url: str,
        host: str,
        poll_s: float,
        bus: Broadcaster,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._client = httpx.AsyncClient(base_url=base_url, timeout=3.0, transport=transport, trust_env=False)
        self.host = host
        self.poll_s = poll_s
        self.bus = bus
        self.latest: dict = normalize(None)
        self.history: collections.deque = collections.deque(maxlen=HISTORY)
        self.last_kpi: dict | None = None
        self.reachable = False
        self._task: asyncio.Task | None = None

    async def poll_once(self) -> dict:
        try:
            resp = await self._client.get("/api/v1/metrics/latest")
            resp.raise_for_status()
            payload = resp.json()
            self.reachable = True
        except (httpx.HTTPError, ValueError):
            payload = None
            self.reachable = False
        self.latest = normalize(payload)
        self.latest["kpi"] = self.last_kpi
        self.history.append(self.latest)
        return self.latest

    async def _run(self) -> None:
        while True:
            started = time.monotonic()
            # Poll only while someone watches, plus a slow heartbeat for /prereq and /status.
            if self.bus.subscriber_count or not self.history or time.time() - self.latest["ts"] > 10:
                snapshot = await self.poll_once()
                self.bus.publish("metrics", snapshot)
            await asyncio.sleep(max(0.05, self.poll_s - (time.monotonic() - started)))

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="metrics-poller")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        await self._client.aclose()

    async def series_names(self) -> list[str] | None:
        try:
            resp = await self._client.get("/api/v1/metrics/latest")
            resp.raise_for_status()
            return sorted({v.get("name") for v in resp.json().get("metrics", {}).values() if v.get("name")})
        except (httpx.HTTPError, ValueError):
            return None

    async def push_kpi(self, fields: dict[str, Any], tags: dict[str, str]) -> bool:
        """Pushes app KPIs (IDs and numbers only, never text) so they share the platform time base."""
        self.last_kpi = {"fields": fields, "tags": tags, "ts": time.time()}
        clean = {k: float(v) for k, v in fields.items() if isinstance(v, (int, float))}
        body = {
            "metrics": [
                {"name": "docassist", "fields": clean, "tags": {**tags, "host": self.host}, "timestamp": time.time_ns()}
            ]
        }
        try:
            resp = await self._client.post("/api/v1/metrics", json=body)
            return resp.status_code in (200, 202)
        except httpx.HTTPError:
            return False
