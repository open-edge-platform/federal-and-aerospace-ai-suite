# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Document library: originals on disk, state in SQLite, index in chatqna-core.

chatqna-core keys documents by file name, so every document is uploaded as
`<doc_id>__<name>`. chatqna-core saves its FAISS index to disk (INDEX_DIR), so a
restart keeps it; the library re-ingests the originals chatqna-core does not list
when it becomes ready (first start, embedding model or settings change, ephemeral
mode, crash mid-save). Ingestion is sequential: chatqna embeds synchronously
inside its event loop, so parallel uploads would only queue there.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from .clients import ChatqnaClient, ChatqnaError
from .db import Database
from .events import Broadcaster
from .limits import LimitError, check_file_size, check_library_limits, inspect_file, safe_filename
from .settings import SettingsStore

log = logging.getLogger("docassist.library")

PUBLIC_FIELDS = (
    "id",
    "name",
    "kind",
    "bytes",
    "pages",
    "pages_estimated",
    "status",
    "error",
    "demo",
    "created_at",
    "indexed_at",
    "index_seconds",
)


class ChatqnaGate:
    """Coordinates access to chatqna-core between ingestion, questions and restarts."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.ready = asyncio.Event()
        self.state = "starting"  # starting | ready | switching | benchmarking | down
        self.busy_with: dict | None = None
        self.on_change: Callable[[str], None] | None = None

    def set_state(self, state: str) -> None:
        changed = state != self.state
        self.state = state
        if state == "ready":
            self.ready.set()
        else:
            self.ready.clear()
        if changed and self.on_change:
            self.on_change(state)


def public(doc: dict) -> dict:
    out = {k: doc.get(k) for k in PUBLIC_FIELDS}
    out["pages_estimated"] = bool(out["pages_estimated"])
    out["demo"] = bool(out["demo"])
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class Library:
    def __init__(
        self,
        originals_dir: Path,
        db: Database,
        chatqna: ChatqnaClient,
        settings: SettingsStore,
        gate: ChatqnaGate,
        bus: Broadcaster,
    ):
        self.originals_dir = originals_dir
        self.tmp_dir = originals_dir.parent / "tmp"
        self.db = db
        self.chatqna = chatqna
        self.settings = settings
        self.gate = gate
        self.bus = bus
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._pending: set[str] = set()
        self._worker: asyncio.Task | None = None
        self._cleanups: set[asyncio.Task] = set()
        self.idle = asyncio.Event()
        self.idle.set()
        self._add_lock = asyncio.Lock()

    # state ------------------------------------------------------------------
    def documents(self) -> list[dict]:
        return [public(d) for d in self.db.list_documents()]

    def summary(self) -> dict:
        docs = self.db.list_documents()
        counts: dict[str, int] = {}
        for d in docs:
            counts[d["status"]] = counts.get(d["status"], 0) + 1
        busy = self.gate.busy_with
        return {
            "documents": len(docs),
            "pages": sum(d["pages"] for d in docs if d["status"] != "failed"),
            "indexed_pages": sum(d["pages"] for d in docs if d["status"] == "indexed"),
            "by_status": counts,
            "queue": len(self._pending),
            "indexing": public(self.db.get_document(busy["doc_id"]) or {})
            | {"eta_s": busy["eta_s"], "started_at": busy["started_at"]}
            if busy
            else None,
            "limits": self.settings.limits(),
        }

    def original_path(self, doc: dict) -> Path:
        return self.originals_dir / doc["id"] / doc["stored_name"].split("__", 1)[1]

    def _publish(self, doc_id: str) -> None:
        doc = self.db.get_document(doc_id)
        self.bus.publish("document", public(doc) if doc else {"id": doc_id, "status": "deleted"})
        self.bus.publish("library", self.summary())

    def seconds_per_page(self) -> float:
        return float(self.db.get_json("ingest_seconds_per_page", 0.5))

    # add / delete -------------------------------------------------------------
    def new_tmp_path(self) -> Path:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        return self.tmp_dir / f"upload-{secrets.token_hex(8)}"

    def _store(self, tmp_path: Path, filename: str, demo: bool) -> str:
        """Validates a received file and stores the original. Consumes `tmp_path`."""
        try:
            name = safe_filename(filename)
            limits = self.settings.limits()
            size = tmp_path.stat().st_size
            check_file_size(size, limits)
            info = inspect_file(tmp_path, name)
            digest = sha256_file(tmp_path)
            existing = self.db.find_by_sha(digest)
            if existing:
                raise LimitError("duplicate", "This document is already in the library", existing_id=existing["id"])
            docs = [d for d in self.db.list_documents() if d["status"] != "failed"]
            check_library_limits(info, limits, len(docs), sum(d["pages"] for d in docs))
            doc_id = secrets.token_hex(6)
            target = self.originals_dir / doc_id / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp_path), target)
            self.db.add_document(
                {
                    "id": doc_id,
                    "name": name,
                    "stored_name": f"{doc_id}__{name}",
                    "kind": info.kind,
                    "sha256": digest,
                    "bytes": size,
                    "pages": info.pages,
                    "pages_estimated": int(info.pages_estimated),
                    "status": "queued",
                    "demo": int(demo),
                }
            )
        finally:
            tmp_path.unlink(missing_ok=True)
        log.info("document queued id=%s kind=%s pages=%d", doc_id, info.kind, info.pages)
        return doc_id

    async def add_file(self, tmp_path: Path, filename: str, demo: bool = False) -> dict:
        """Validates (in a worker thread), stores and queues a file. Raises LimitError."""
        async with self._add_lock:
            doc_id = await asyncio.to_thread(self._store, tmp_path, filename, demo)
        self._enqueue(doc_id)
        self._publish(doc_id)
        return public(self.db.get_document(doc_id))

    def retry(self, doc_id: str) -> dict | None:
        doc = self.db.get_document(doc_id)
        if not doc:
            return None
        if doc["status"] == "failed":
            self.db.update_document(doc_id, status="queued", error=None)
            self._enqueue(doc_id)
            self._publish(doc_id)
        return public(self.db.get_document(doc_id))

    async def delete(self, doc_id: str) -> bool:
        """Removes a document at once; dropping it from chatqna's index waits for any running upload."""
        doc = self.db.get_document(doc_id)
        if not doc:
            return False
        self.db.delete_document(doc_id)
        self._pending.discard(doc_id)
        shutil.rmtree(self.originals_dir / doc_id, ignore_errors=True)
        if doc["status"] == "indexed":
            self._cleanup(self.chatqna.delete(doc["stored_name"]))
        log.info("document deleted id=%s", doc_id)
        self._publish(doc_id)
        return True

    async def purge(self) -> None:
        """Removes every document from chatqna, disk and SQLite."""
        self.db.delete_all_documents()
        self._pending.clear()
        shutil.rmtree(self.originals_dir, ignore_errors=True)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        self.originals_dir.mkdir(parents=True, exist_ok=True)
        self._cleanup(self.chatqna.delete_all())
        log.info("library purged")
        self.bus.publish("library", self.summary())

    def _cleanup(self, call) -> None:
        async def run() -> None:
            async with self.gate.lock:
                if self.gate.state != "ready":
                    call.close()
                    return  # the next reconcile drops orphans
                try:
                    await call
                except (ChatqnaError, httpx.HTTPError):
                    log.warning("chatqna index cleanup failed; the next reconcile retries")

        task = asyncio.create_task(run())
        self._cleanups.add(task)
        task.add_done_callback(self._cleanups.discard)

    # indexing ----------------------------------------------------------------
    def _enqueue(self, doc_id: str) -> None:
        if doc_id not in self._pending:
            self._pending.add(doc_id)
            self.idle.clear()
            self._queue.put_nowait(doc_id)

    async def reconcile(self) -> None:
        """Aligns chatqna's index with the library (run whenever chatqna became ready)."""
        async with self.gate.lock:
            indexed = set(await self.chatqna.list_documents())
            known = set()
            for doc in self.db.list_documents():
                known.add(doc["stored_name"])
                if doc["stored_name"] in indexed:
                    if doc["status"] != "indexed":
                        self.db.update_document(doc["id"], status="indexed", error=None)
                elif doc["status"] != "failed" or doc["error"] == "interrupted":
                    self.db.update_document(doc["id"], status="queued", error=None)
                    self._enqueue(doc["id"])
            for orphan in indexed - known:
                await self.chatqna.delete(orphan)
        if not self._pending:
            self.idle.set()
        self.bus.publish("library", self.summary())

    def start(self) -> None:
        if self._worker is None:
            self._worker = asyncio.create_task(self._run(), name="library-worker")

    async def stop(self) -> None:
        if self._worker:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
            self._worker = None

    async def _run(self) -> None:
        while True:
            doc_id = await self._queue.get()
            try:
                await self._index(doc_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("indexing failed id=%s", doc_id)
            finally:
                if self._queue.empty() and not self._pending:
                    self.idle.set()
                    self.bus.publish("library", self.summary())

    async def _index(self, doc_id: str) -> None:
        await self.gate.ready.wait()
        doc = self.db.get_document(doc_id)
        if doc_id not in self._pending or not doc or doc["status"] != "queued":
            self._pending.discard(doc_id)
            return
        async with self.gate.lock:
            if not self.gate.ready.is_set():
                # chatqna went away while we waited for the lock; the next reconcile re-queues.
                self._pending.discard(doc_id)
                return
            eta = round(doc["pages"] * self.seconds_per_page())
            self.gate.busy_with = {"doc_id": doc_id, "started_at": time.time(), "eta_s": eta}
            self.db.update_document(doc_id, status="indexing", error=None)
            self._publish(doc_id)
            t0 = time.monotonic()
            status, error = "indexed", None
            try:
                await self.chatqna.upload(doc["stored_name"], self.original_path(doc))
            except ChatqnaError as exc:
                status, error = "failed", _ingest_error(str(exc))
            except httpx.HTTPError:
                status, error = "failed", "interrupted"
            finally:
                self.gate.busy_with = None
            elapsed = time.monotonic() - t0
            self._pending.discard(doc_id)
            if not self.db.get_document(doc_id):
                if status == "indexed":
                    # Deleted while uploading: drop what chatqna just indexed.
                    try:
                        await self.chatqna.delete(doc["stored_name"])
                    except (ChatqnaError, httpx.HTTPError):
                        log.warning("could not drop deleted document id=%s; the next reconcile retries", doc_id)
                log.info("document deleted during indexing id=%s", doc_id)
                return
            if status == "indexed":
                self.db.update_document(
                    doc_id, status="indexed", indexed_at=time.time(), index_seconds=round(elapsed, 2)
                )
                rate = elapsed / max(doc["pages"], 1)
                prev = self.seconds_per_page()
                self.db.set_json("ingest_seconds_per_page", round(0.7 * prev + 0.3 * rate, 4))
                log.info("document indexed id=%s seconds=%.1f", doc_id, elapsed)
            else:
                self.db.update_document(doc_id, status="failed", error=error)
                log.warning("document failed id=%s reason=%s", doc_id, error)
        self._publish(doc_id)


def _ingest_error(detail: str) -> str:
    if "No text data" in detail:
        return "no_text_layer"
    if "Invalid file format" in detail:
        return "unsupported_format"
    return "ingest_failed"
