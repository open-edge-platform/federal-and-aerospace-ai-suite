# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Benchmark runs: model x device sweeps through chatqna-core, persisted in SQLite.

Each job restarts chatqna with one placement (other stages stay at the saved settings),
indexes the committed 12-page corpus (config/benchmark) instead of the library, and replays
fixed questions from eval/questions.jsonl. The saved settings and the library are restored
once at the end. Only IDs, settings and timings are stored.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import time
import uuid
from pathlib import Path

import yaml

from .ask import timing_metrics
from .clients import ChatqnaClient
from .db import Database
from .events import Broadcaster
from .library import ChatqnaGate, sha256_file
from .metrics import MetricsService
from .settings import DEVICES, STAGES, Catalog, SettingsError, SettingsStore
from .switcher import Switcher, base_devices, public_error
from .tokens import TokenCounter

log = logging.getLogger("docassist.benchmark")

PRESETS = {
    "quick": {"warmup": 0, "reps": 1},
    "standard": {"warmup": 1, "reps": 3},
}
# The corpus questions are English.
LANGUAGE = "en"
STORED_NAME = "benchmark__corpus.pdf"
MAX_JOBS = 60
SAMPLE_S = 1.0
ACTIVE = ("queued", "running", "restoring")


class BenchmarkError(Exception):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class BenchCorpus:
    def __init__(self, config_dir: Path):
        self.meta = yaml.safe_load((config_dir / "benchmark" / "corpus.yaml").read_text(encoding="utf-8"))
        self.path = config_dir / "benchmark" / self.meta["file"]
        self.questions = {
            preset: [(q["id"], q["question"]) for q in items] for preset, items in self.meta["questions"].items()
        }

    def verify(self) -> None:
        if not self.path.is_file() or sha256_file(self.path) != self.meta["sha256"]:
            raise BenchmarkError(
                "corpus_mismatch", "The benchmark corpus does not match config/benchmark/corpus.yaml", 500
            )

    def info(self) -> dict:
        return {
            "file": self.meta["file"],
            "sha256": self.meta["sha256"],
            "pages": self.meta["pages"],
            "source": self.meta["source"]["title"],
            "source_pages": self.meta["source"]["pages"],
            "license": self.meta["license"],
        }


def percentile(values: list[float], pct: float) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    k = (len(values) - 1) * pct / 100
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def mean(values: list) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _r(value: float | None, digits: int = 1) -> float | None:
    return round(value, digits) if value is not None else None


def aggregate(samples: list[dict]) -> dict:
    col = lambda key: [s.get(key) for s in samples]  # noqa: E731
    methods = {s.get("token_count_method") for s in samples} - {None}
    return {
        "samples": len(samples),
        "ttft_p50_ms": _r(percentile(col("ttft_ms"), 50)),
        "ttft_p95_ms": _r(percentile(col("ttft_ms"), 95)),
        "tpot_p50_ms": _r(percentile(col("tpot_ms"), 50), 2),
        "tokens_per_s_mean": _r(mean(col("tokens_per_s")), 2),
        "e2e_p50_ms": _r(percentile(col("e2e_ms"), 50)),
        "e2e_p95_ms": _r(percentile(col("e2e_ms"), 95)),
        "completion_tokens_mean": _r(mean(col("completion_tokens"))),
        "token_count_method": methods.pop() if len(methods) == 1 else ("mixed" if methods else None),
    }


def platform_summary(snapshots: list[dict]) -> dict:
    def pick(group: str, key: str) -> list:
        return [(s.get(group) or {}).get(key) for s in snapshots]

    peak = [v for v in pick("memory", "used_gb") if v is not None]
    return {
        "cpu_util_pct": _r(mean(pick("cpu", "overall"))),
        "gpu_util_pct": _r(mean(pick("gpu", "overall"))),
        "npu_util_pct": _r(mean(pick("npu", "utilization"))),
        "cpu_power_w": _r(mean(pick("cpu", "power_w")), 2),
        "gpu_power_w": _r(mean(pick("gpu", "power_w")), 2),
        "npu_power_w": _r(mean(pick("npu", "power_w")), 2),
        "mem_peak_gb": _r(max(peak), 2) if peak else None,
        "platform_samples": len(snapshots),
    }


class BenchmarkRunner:
    def __init__(
        self,
        *,
        db: Database,
        bus: Broadcaster,
        settings: SettingsStore,
        catalog: Catalog,
        switcher: Switcher,
        chatqna: ChatqnaClient,
        gate: ChatqnaGate,
        metrics: MetricsService | None,
        tokens: TokenCounter,
        corpus: BenchCorpus,
        version: str,
    ):
        self.db = db
        self.bus = bus
        self.settings = settings
        self.catalog = catalog
        self.switcher = switcher
        self.chatqna = chatqna
        self.gate = gate
        self.metrics = metrics
        self.tokens = tokens
        self.corpus = corpus
        self.version = version
        self.sample_s = SAMPLE_S
        self.active_id: str | None = None
        self._cancel = asyncio.Event()
        self._task: asyncio.Task | None = None

    # queries -----------------------------------------------------------------------
    def options(self) -> dict:
        current = self.settings.current()
        available = base_devices(self.switcher.devices) if self.switcher.devices else None
        stages = []
        for stage in STAGES:
            models = []
            for m in self.catalog.models_for(stage):
                devices = []
                for device in DEVICES:
                    cell = self.catalog.placement(m["id"], device)
                    present = available is None or device in available
                    installed = self.catalog.installed(m["id"], device)
                    devices.append(
                        {
                            "device": device,
                            "status": cell["status"],
                            "reason": cell.get("reason"),
                            "present": present,
                            "installed": installed,
                            "selectable": self.catalog.selectable(m["id"], device) and present and installed,
                        }
                    )
                models.append(
                    {
                        "id": m["id"],
                        "params": m["params"],
                        "installed": self.catalog.installed(m["id"]),
                        "devices": devices,
                    }
                )
            stages.append(
                {
                    "stage": stage,
                    "current": {"model": current["models"][stage], "device": current["devices"][stage]},
                    "models": models,
                }
            )
        presets = {name: {**p, "questions": len(self.corpus.questions[name])} for name, p in PRESETS.items()}
        return {
            "stages": stages,
            "presets": presets,
            "corpus": self.corpus.info(),
            "active": self.active_id,
            "max_jobs": MAX_JOBS,
        }

    def summary(self, run: dict, jobs: list[dict] | None = None, samples: bool = False) -> dict:
        jobs = self.db.benchmark_jobs(run["id"]) if jobs is None else jobs
        out = {k: run[k] for k in ("id", "created_at", "finished_at", "status", "preset", "error")}
        out.update(run["data"])
        out["jobs"] = [{k: v for k, v in j.items() if k != "run_id" and (samples or k != "samples")} for j in jobs]
        return out

    def get(self, run_id: str, samples: bool = False) -> dict | None:
        run = self.db.get_benchmark_run(run_id)
        return self.summary(run, samples=samples) if run else None

    def list(self) -> list[dict]:
        out = []
        for run in self.db.list_benchmark_runs():
            jobs = self.db.benchmark_jobs(run["id"])
            counts: dict[str, int] = {}
            for j in jobs:
                counts[j["status"]] = counts.get(j["status"], 0) + 1
            item = {k: run[k] for k in ("id", "created_at", "finished_at", "status", "preset", "error")}
            item.update(
                {
                    "stages": sorted({j["stage"] for j in jobs}, key=STAGES.index),
                    "jobs": len(jobs),
                    "by_status": counts,
                    "progress": run["data"].get("progress"),
                }
            )
            out.append(item)
        return out

    def delete(self, run_id: str) -> bool:
        run = self.db.get_benchmark_run(run_id)
        if not run:
            return False
        if run["status"] in ACTIVE:
            raise BenchmarkError("benchmark_running", "Cancel the run before deleting it", 409)
        self.db.delete_benchmark_run(run_id)
        return True

    def recover(self) -> None:
        """Marks runs that a backend restart interrupted as failed."""
        for run in self.db.list_benchmark_runs():
            if run["status"] in ACTIVE:
                for job in self.db.benchmark_jobs(run["id"]):
                    if job["status"] in ("pending", "running"):
                        self.db.update_benchmark_job(run["id"], job["idx"], status="cancelled", error="interrupted")
                data = run["data"] | {"progress": {**run["data"].get("progress", {}), "phase": "done", "current": None}}
                self.db.update_benchmark_run(
                    run["id"], status="failed", error="interrupted", finished_at=time.time(), data=data
                )

    # planning ------------------------------------------------------------------------
    def _merged(self, baseline: dict, stage: str, model: str, device: str) -> dict:
        merged = copy.deepcopy(baseline)
        merged["models"][stage] = model
        merged["devices"][stage] = device
        merged["language"] = LANGUAGE
        return merged

    def plan(self, selection: dict) -> list[dict]:
        if not isinstance(selection, dict) or not selection:
            raise BenchmarkError("empty_selection", "Select at least one model and one device")
        unknown = set(selection) - set(STAGES)
        if unknown:
            raise BenchmarkError("unknown_stage", f"Unknown stages: {', '.join(sorted(unknown))}")
        baseline = self.settings.current()
        available = base_devices(self.switcher.devices) if self.switcher.devices else None
        jobs: list[dict] = []
        for stage in STAGES:
            choice = selection.get(stage)
            if not choice:
                continue
            models, devices = choice.get("models") or [], choice.get("devices") or []
            if not models or not devices:
                raise BenchmarkError("incomplete_stage", f"Select at least one model and one device for {stage}")
            allowed = {m["id"] for m in self.catalog.models_for(stage)}
            for model in models:
                if model not in allowed:
                    raise BenchmarkError("model_not_allowed", f"{model!r} is not an approved {stage} model")
            for device in devices:
                if device not in DEVICES:
                    raise BenchmarkError("unknown_device", f"Unknown device {device!r}")
            for model in dict.fromkeys(models):
                for device in dict.fromkeys(devices):
                    job = {
                        "idx": len(jobs),
                        "stage": stage,
                        "model": model,
                        "device": device,
                        "status": "pending",
                        "error": None,
                    }
                    if available is not None and device not in available:
                        job.update(status="skipped", error=f"{device} is not available on this device")
                    else:
                        try:
                            self.settings.validate(self._merged(baseline, stage, model, device))
                        except SettingsError as exc:
                            job.update(status="skipped", error=exc.message)
                    jobs.append(job)
        if not jobs:
            raise BenchmarkError("empty_selection", "Select at least one model and one device")
        if len(jobs) > MAX_JOBS:
            raise BenchmarkError("too_many_jobs", f"At most {MAX_JOBS} model/device combinations per run")
        if not any(j["status"] == "pending" for j in jobs):
            raise BenchmarkError("nothing_to_run", "None of the selected combinations can run on this device")
        return jobs

    # running -------------------------------------------------------------------------
    async def start(self, selection: dict, preset: str) -> dict:
        if preset not in PRESETS:
            raise BenchmarkError("unknown_preset", f"Unknown preset {preset!r}")
        if self.active_id:
            raise BenchmarkError("benchmark_running", "A benchmark is already running", 409)
        if self.switcher.busy:
            raise BenchmarkError("switching", "Settings are being applied; try again when the pipeline is ready", 409)
        self.corpus.verify()
        jobs = self.plan(selection)
        await self.switcher.begin_benchmark()
        current = self.settings.current()
        run_id = uuid.uuid4().hex
        pending = sum(1 for j in jobs if j["status"] == "pending")
        run = {
            "id": run_id,
            "created_at": time.time(),
            "status": "running",
            "preset": preset,
            "data": {
                "selection": selection,
                "baseline": {
                    "models": current["models"],
                    "devices": current["devices"],
                    "language": current["language"],
                    "max_tokens": current["max_tokens"],
                },
                "language": LANGUAGE,
                "workload": {**PRESETS[preset], "questions": [qid for qid, _ in self.corpus.questions[preset]]},
                "corpus": self.corpus.info(),
                "devices_available": list(self.switcher.devices),
                "version": self.version,
                "progress": {"done": 0, "total": pending, "current": None, "phase": "starting"},
            },
        }
        self.db.add_benchmark_run(run, jobs)
        self.active_id = run_id
        self._cancel.clear()
        self._publish(run_id)
        self._task = asyncio.create_task(self._run(run_id), name=f"benchmark-{run_id}")
        log.info("benchmark started id=%s preset=%s jobs=%d", run_id, preset, pending)
        return self.get(run_id)

    def cancel(self, run_id: str) -> bool:
        if self.active_id != run_id:
            return False
        self._cancel.set()
        self._progress(run_id, phase="cancelling")
        return True

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    def _publish(self, run_id: str) -> None:
        run = self.db.get_benchmark_run(run_id)
        if run:
            self.bus.publish("benchmark", self.summary(run))

    def _progress(self, run_id: str, **fields) -> None:
        run = self.db.get_benchmark_run(run_id)
        data = run["data"]
        data["progress"] = {**data["progress"], **fields}
        self.db.update_benchmark_run(run_id, data=data)
        self._publish(run_id)

    async def _run(self, run_id: str) -> None:
        status, error = "done", None
        try:
            run = self.db.get_benchmark_run(run_id)
            done = 0
            for job in self.db.benchmark_jobs(run_id):
                if job["status"] != "pending":
                    continue
                if self._cancel.is_set():
                    self.db.update_benchmark_job(run_id, job["idx"], status="cancelled")
                    continue
                self._progress(run_id, current=job["idx"], phase="loading")
                await self._job(run, job)
                done += 1
                self._progress(run_id, done=done)
            jobs = self.db.benchmark_jobs(run_id)
            if self._cancel.is_set():
                status = "cancelled"
            elif not any(j["status"] == "ok" for j in jobs):
                status, error = "failed", "No combination completed"
        except asyncio.CancelledError:
            # Backend shutdown: the next start restores the saved chatqna config.
            self._finish(run_id, "failed", "interrupted")
            raise
        except Exception as exc:
            log.exception("benchmark failed id=%s", run_id)
            status, error = "failed", public_error(exc)
        self._progress(run_id, current=None, phase="restoring")
        self.db.update_benchmark_run(run_id, status="restoring")
        try:
            await self.switcher.end_benchmark()
        finally:
            self._finish(run_id, status, error)

    def _finish(self, run_id: str, status: str, error: str | None) -> None:
        for job in self.db.benchmark_jobs(run_id):
            if job["status"] in ("pending", "running"):
                self.db.update_benchmark_job(run_id, job["idx"], status="cancelled", error=error)
        run = self.db.get_benchmark_run(run_id)
        data = run["data"] | {"progress": {**run["data"]["progress"], "current": None, "phase": "done"}}
        self.db.update_benchmark_run(run_id, status=status, error=error, finished_at=time.time(), data=data)
        self.active_id = None
        self._publish(run_id)
        log.info("benchmark finished id=%s status=%s", run_id, status)

    async def _job(self, run: dict, job: dict) -> None:
        run_id, idx = run["id"], job["idx"]
        preset = PRESETS[run["preset"]]
        questions = self.corpus.questions[run["preset"]]
        baseline = self.settings.current()
        merged = self._merged(baseline, job["stage"], job["model"], job["device"])
        self.db.update_benchmark_job(run_id, idx, status="running")
        self._publish(run_id)
        try:
            load_s = await self.switcher.benchmark_load(merged)
        except Exception as exc:
            log.warning("benchmark job %d: chatqna did not start: %s", idx, exc)
            self.db.update_benchmark_job(
                run_id, idx, status="failed", error=f"chatqna did not start: {public_error(exc)}"
            )
            return
        snapshots: list[dict] = []
        await self._take(snapshots)
        sampler = asyncio.create_task(self._sample(snapshots))
        samples: list[dict] = []
        status, error, index_s = "ok", None, None
        try:
            async with self.gate.lock:
                self._progress(run_id, phase="indexing")
                t0 = time.monotonic()
                await self.chatqna.upload(STORED_NAME, self.corpus.path)
                index_s = time.monotonic() - t0
                self._progress(run_id, phase="asking")
                for _ in range(preset["warmup"]):
                    await self._ask(questions[0][1], merged["models"]["llm"])
                for rep in range(1, preset["reps"] + 1):
                    for qid, question in questions:
                        if self._cancel.is_set():
                            break
                        samples.append(
                            {"question": qid, "rep": rep, **await self._ask(question, merged["models"]["llm"])}
                        )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("benchmark job %d failed: %s", idx, type(exc).__name__)
            status, error = "failed", public_error(exc)
        finally:
            sampler.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sampler
        if status == "ok" and not samples:
            status, error = "cancelled", None
        pages = self.corpus.meta["pages"]
        metrics = {
            "load_s": _r(load_s),
            "index_s": _r(index_s, 2),
            "pages_per_s": _r(pages / index_s, 2) if index_s else None,
            **aggregate(samples),
            **platform_summary(snapshots),
        }
        self.db.update_benchmark_job(run_id, idx, status=status, error=error, metrics=metrics, samples=samples)

    async def _ask(self, question: str, llm_model: str) -> dict:
        t0 = time.monotonic()
        t_first = t_last = None
        text = ""
        async with contextlib.aclosing(self.chatqna.chat_stream(question)) as events:
            async for event in events:
                if event.event != "message" or not event.data:
                    continue
                now = time.monotonic()
                if t_first is None and event.data.strip():
                    t_first = now
                t_last = now
                text += event.data
        t_end = time.monotonic()
        tokens, method = self.tokens.count(llm_model, text)
        return {**timing_metrics(tokens, t0, t_first, t_last or t_end, t_end), "token_count_method": method}

    async def _take(self, out: list[dict]) -> None:
        if self.metrics is None:
            return
        snapshot = await self.metrics.poll_once()
        if not (snapshot.get("na") or {}).get("all"):
            out.append(snapshot)

    async def _sample(self, out: list[dict]) -> None:
        while True:
            await asyncio.sleep(self.sample_s)
            await self._take(out)
