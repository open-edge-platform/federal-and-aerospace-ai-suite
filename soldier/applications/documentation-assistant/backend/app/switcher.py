# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Pipeline switching: Settings → chatqna config → restart → health → reindex.

chatqna-core reads its YAML config only at start, so every model, device,
language or max-token change restarts the container through the restricted
socket proxy. On failure the previous config is restored and chatqna is
restarted again (auto-revert). The watcher also notices restarts that the app
did not ask for (crash, `docker restart`) and re-ingests the library.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from . import chatqna_config as cc
from .clients import ChatqnaClient, DockerProxyClient
from .events import Broadcaster
from .library import ChatqnaGate, Library
from .metrics import MetricsService
from .settings import STAGES, Catalog, SettingsError, SettingsStore

log = logging.getLogger("docassist.switch")

SWITCH_TIMEOUT_S = 1200
# reverted: the switch failed and the previous settings run again; failed: the revert failed too.
PHASES = (
    "idle",
    "validating",
    "writing_config",
    "restarting",
    "loading_models",
    "reindexing",
    "ready",
    "reverting",
    "reverted",
    "failed",
    "benchmarking",
)
DONE_PHASES = ("idle", "ready", "reverted", "failed")


class SwitchBusy(RuntimeError):
    pass


class ChatqnaStartError(RuntimeError):
    pass


def public_error(exc: Exception) -> str:
    """Error text safe for clients: app messages as is, other exceptions only by type."""
    if isinstance(exc, (SettingsError, SwitchBusy, ChatqnaStartError)):
        return str(exc)
    return type(exc).__name__


def base_devices(devices: list[str]) -> set[str]:
    return {d.split(".")[0].upper() for d in devices}


class Switcher:
    def __init__(
        self,
        *,
        chatqna_config_dir,
        settings: SettingsStore,
        catalog: Catalog,
        prompts: dict,
        chatqna: ChatqnaClient,
        docker: DockerProxyClient,
        gate: ChatqnaGate,
        library: Library,
        bus: Broadcaster,
        metrics: MetricsService | None,
        db,
        ready_timeout_s: float,
    ):
        self.chatqna_config_dir = chatqna_config_dir
        self.settings = settings
        self.catalog = catalog
        self.prompts = prompts
        self.chatqna = chatqna
        self.docker = docker
        self.gate = gate
        self.library = library
        self.bus = bus
        self.metrics = metrics
        self.db = db
        self.ready_timeout_s = ready_timeout_s
        self.switch_timeout_s = SWITCH_TIMEOUT_S
        self.health_interval_s = 2.0
        self.state: dict = {"phase": "idle", "error": None, "started_at": None, "finished_at": None}
        self.devices: list[str] = []
        self._task: asyncio.Task | None = None
        self._watcher: asyncio.Task | None = None
        self._known_start: str | None = None

    # public -----------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.state["phase"] not in DONE_PHASES

    def rendered(self, settings: dict | None = None, persist_index: bool = True) -> str:
        return cc.render_config(settings or self.settings.current(), self.catalog, self.prompts, persist_index)

    async def apply(self, patch: dict) -> dict:
        """Validates `patch`; saves it directly or starts a background switch. Returns the new state."""
        if self.busy:
            raise SwitchBusy("A pipeline change is already in progress")
        merged, restart = self.settings.preview(patch)
        if restart:
            await self._check_devices(merged)
        if not restart:
            self.settings.save(merged)
            if self.state["phase"] != "idle":
                # A later successful save supersedes the outcome of the last switch.
                self._set(phase="idle", error=None)
            return {"restart": False, "state": self.state}
        self._set(
            phase="validating",
            error=None,
            started_at=time.time(),
            finished_at=None,
            target={"models": merged["models"], "devices": merged["devices"], "language": merged["language"]},
        )
        self._task = asyncio.create_task(self._switch(merged), name="pipeline-switch")
        return {"restart": True, "state": self.state}

    async def start(self) -> None:
        """Called once at backend start: make sure chatqna runs with the rendered config."""
        text = self.rendered()
        on_disk = cc.read_config(self.chatqna_config_dir)
        if on_disk != text:
            cc.write_config(self.chatqna_config_dir, text)
            if on_disk is not None:
                log.info("chatqna config out of date; restarting chatqna")
                try:
                    await self.docker.restart()
                except (httpx.HTTPError, RuntimeError):
                    log.warning("could not restart chatqna; it will pick up the config on its next start")
        self._watcher = asyncio.create_task(self._watch(), name="chatqna-watcher")

    async def stop(self) -> None:
        for task in (self._task, self._watcher):
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    async def _started_at(self) -> str | None:
        try:
            return (await self.docker.inspect()).get("started_at")
        except Exception:
            return None

    def history(self) -> list[dict]:
        return self.db.get_json("switch_history", [])

    # benchmark mode ---------------------------------------------------------------
    # Settings are never saved while benchmarking, so `current()` stays the configuration to restore.
    async def begin_benchmark(self) -> None:
        if self.busy:
            raise SwitchBusy("A pipeline change is already in progress")
        try:
            self.devices = await self.chatqna.devices()
        except Exception:
            pass
        self._set(phase="benchmarking", error=None, started_at=time.time(), finished_at=None, target=None)
        self.gate.set_state("benchmarking")

    async def benchmark_load(self, merged: dict) -> float:
        """Restarts chatqna with `merged` and an empty in-memory index; returns the load time."""
        started = time.monotonic()
        cc.write_config(self.chatqna_config_dir, self.rendered(merged, persist_index=False))
        try:
            await self._restart_and_wait(self.switch_timeout_s)
        finally:
            self._set(phase="benchmarking")
        return time.monotonic() - started

    async def end_benchmark(self) -> None:
        """Restores the saved settings and their saved index, then re-ingests what is missing."""
        try:
            cc.write_config(self.chatqna_config_dir, self.rendered())
            await self._restart_and_wait(self.ready_timeout_s)
            self.gate.set_state("ready")
            self._set(phase="reindexing")
            await self.library.reconcile()
            self._set(phase="ready", finished_at=time.time())
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the watcher keeps trying to bring chatqna back
            log.error("restore after benchmark failed: %s", exc)
            self.gate.set_state("down")
            self._set(phase="failed", error=public_error(exc), finished_at=time.time())

    # internals ------------------------------------------------------------------
    def _set(self, **fields) -> None:
        self.state = {**self.state, **fields}
        self.bus.publish("switch", self.state)

    async def _check_devices(self, merged: dict) -> None:
        try:
            self.devices = await self.chatqna.devices()
        except Exception:
            return  # chatqna not reachable: the matrix check already ran; the restart will tell.
        available = base_devices(self.devices)
        for stage in STAGES:
            device = merged["devices"][stage]
            if device not in available:
                raise SettingsError(
                    "device_not_available",
                    f"{device} is not available on this device (found: {', '.join(sorted(available)) or 'none'})",
                )

    async def _restart_and_wait(self, timeout_s: float) -> None:
        self._set(phase="restarting")
        await self.docker.restart()
        restarted_at = time.monotonic()
        first = await self.docker.inspect()
        self._set(phase="loading_models")
        while time.monotonic() - restarted_at < timeout_s:
            if await self.chatqna.health():
                self._known_start = await self._started_at()
                return
            info = await self.docker.inspect()
            if info["status"] in ("exited", "dead") or info["started_at"] != first["started_at"] or info["oom_killed"]:
                raise ChatqnaStartError(
                    "chatqna exited while loading models" + (" (out of memory)" if info["oom_killed"] else "")
                )
            await asyncio.sleep(self.health_interval_s)
        raise ChatqnaStartError("chatqna did not become healthy in time")

    async def _switch(self, merged: dict) -> None:
        previous_text = cc.read_config(self.chatqna_config_dir)
        started = time.monotonic()
        self.gate.set_state("switching")
        try:
            self._set(phase="writing_config")
            cc.write_config(self.chatqna_config_dir, self.rendered(merged))
            await self._restart_and_wait(self.switch_timeout_s)
            load_s = time.monotonic() - started
            self.settings.save(merged)
            self._set(phase="reindexing")
            self.gate.set_state("ready")
            await self.library.reconcile()
            await self.library.idle.wait()
            total_s = time.monotonic() - started
            self._record(merged, load_s, total_s, ok=True)
            self._set(
                phase="ready", finished_at=time.time(), load_s=round(load_s, 1), reindex_s=round(total_s - load_s, 1)
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("switch failed: %s", exc)
            error = public_error(exc)
            self._set(phase="reverting", error=error)
            self.gate.set_state("switching")
            phase = "reverted"
            try:
                if previous_text is not None:
                    cc.write_config(self.chatqna_config_dir, previous_text)
                await self._restart_and_wait(self.ready_timeout_s)
                self.gate.set_state("ready")
                await self.library.reconcile()
            except Exception as exc2:  # chatqna stays down; the watcher keeps trying.
                log.error("revert failed: %s", exc2)
                self.gate.set_state("down")
                phase = "failed"
            self._record(merged, None, time.monotonic() - started, ok=False, error=error)
            self._set(phase=phase, finished_at=time.time())

    def _record(self, merged: dict, load_s: float | None, total_s: float, ok: bool, error: str | None = None) -> None:
        entry = {
            "ts": time.time(),
            "ok": ok,
            "error": error,
            "models": merged["models"],
            "devices": merged["devices"],
            "language": merged["language"],
            "load_s": round(load_s, 1) if load_s is not None else None,
            "total_s": round(total_s, 1),
        }
        history = (self.history() + [entry])[-50:]
        self.db.set_json("switch_history", history)
        if self.metrics and ok:
            asyncio.create_task(
                self.metrics.push_kpi(
                    {"switch_s": load_s, "switch_total_s": total_s},
                    {
                        "stage": "switch",
                        "model": merged["models"]["llm"],
                        "device": merged["devices"]["llm"],
                        "profile": merged.get("profile", "default"),
                    },
                )
            )

    async def _watch(self) -> None:
        """Tracks chatqna health outside of switches and re-ingests after unplanned restarts."""
        failures = 0
        waited = 0.0
        while True:
            if self.busy:
                await asyncio.sleep(1.0)
                continue
            healthy = await self.chatqna.health()
            if self.gate.state in ("starting", "down"):
                if healthy:
                    try:
                        self.devices = await self.chatqna.devices()
                    except Exception:
                        self.devices = []
                    self._known_start = await self._started_at()
                    self.gate.set_state("ready")
                    try:
                        await self.library.reconcile()
                    except Exception:
                        log.exception("reconcile failed")
                        self.gate.set_state("down")
                    failures = 0
                else:
                    waited += self.health_interval_s
                    if self.gate.state == "starting" and waited > self.ready_timeout_s:
                        self.gate.set_state("down")
                await asyncio.sleep(self.health_interval_s)
                continue
            started_at = await self._started_at()
            if started_at and self._known_start and started_at != self._known_start:
                log.warning("chatqna was restarted outside the app; re-ingesting the library")
                self._known_start = started_at
                self.gate.set_state("down")
                continue
            self._known_start = started_at or self._known_start
            if healthy or self.gate.busy_with:
                # chatqna blocks its event loop while it embeds a document; that is not a failure.
                failures = 0
            else:
                failures += 1
                if failures >= 3:
                    log.warning("chatqna unhealthy; waiting for it to come back")
                    self.gate.set_state("down")
            await asyncio.sleep(5.0)
