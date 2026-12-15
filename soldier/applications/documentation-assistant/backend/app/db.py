# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""SQLite store for settings, the document library and ingestion state.

Chat history is never stored.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    stored_name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    pages INTEGER NOT NULL,
    pages_estimated INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    error TEXT,
    demo INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    indexed_at REAL,
    index_seconds REAL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS benchmark_runs (
    id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    finished_at REAL,
    status TEXT NOT NULL,
    preset TEXT NOT NULL,
    data TEXT NOT NULL,
    error TEXT
);
CREATE TABLE IF NOT EXISTS benchmark_jobs (
    run_id TEXT NOT NULL REFERENCES benchmark_runs(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    stage TEXT NOT NULL,
    model TEXT NOT NULL,
    device TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    metrics TEXT NOT NULL DEFAULT '{}',
    samples TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (run_id, idx)
);
"""

DOC_FIELDS = (
    "id",
    "name",
    "stored_name",
    "kind",
    "sha256",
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


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        self._conn.close()

    def _exec(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    # key/value
    def get_json(self, key: str, default: Any = None) -> Any:
        rows = self._exec("SELECT value FROM kv WHERE key = ?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set_json(self, key: str, value: Any) -> None:
        self._exec(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )

    # documents
    def add_document(self, doc: dict) -> None:
        doc = {**doc}
        doc.setdefault("created_at", time.time())
        doc.setdefault("status", "queued")
        cols = [c for c in DOC_FIELDS if c in doc]
        # nosec B608 here and below: column names come from the *_FIELDS allowlists; values are bound.
        self._exec(
            f"INSERT INTO documents ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",  # nosec B608
            tuple(doc[c] for c in cols),
        )

    def update_document(self, doc_id: str, **fields: Any) -> None:
        if not fields:
            return
        unknown = set(fields) - set(DOC_FIELDS)
        if unknown:
            raise ValueError(f"unknown document fields: {sorted(unknown)}")
        assignments = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE documents SET {assignments} WHERE id = ?", (*fields.values(), doc_id))  # nosec B608

    def get_document(self, doc_id: str) -> dict | None:
        rows = self._exec("SELECT * FROM documents WHERE id = ?", (doc_id,))
        return dict(rows[0]) if rows else None

    def find_by_sha(self, sha256: str) -> dict | None:
        rows = self._exec("SELECT * FROM documents WHERE sha256 = ?", (sha256,))
        return dict(rows[0]) if rows else None

    def find_by_stored_name(self, stored_name: str) -> dict | None:
        rows = self._exec("SELECT * FROM documents WHERE stored_name = ?", (stored_name,))
        return dict(rows[0]) if rows else None

    def list_documents(self) -> list[dict]:
        return [dict(r) for r in self._exec("SELECT * FROM documents ORDER BY created_at")]

    def delete_document(self, doc_id: str) -> None:
        self._exec("DELETE FROM documents WHERE id = ?", (doc_id,))

    def delete_all_documents(self) -> None:
        self._exec("DELETE FROM documents")

    # benchmarks (IDs, settings and timings only, never question or answer text)
    def add_benchmark_run(self, run: dict, jobs: list[dict]) -> None:
        self._exec(
            "INSERT INTO benchmark_runs (id, created_at, status, preset, data) VALUES (?, ?, ?, ?, ?)",
            (run["id"], run["created_at"], run["status"], run["preset"], json.dumps(run["data"])),
        )
        for job in jobs:
            self._exec(
                "INSERT INTO benchmark_jobs (run_id, idx, stage, model, device, status, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run["id"], job["idx"], job["stage"], job["model"], job["device"], job["status"], job.get("error")),
            )

    def update_benchmark_run(self, run_id: str, **fields: Any) -> None:
        unknown = set(fields) - {"status", "finished_at", "error", "data"}
        if unknown:
            raise ValueError(f"unknown benchmark run fields: {sorted(unknown)}")
        if "data" in fields:
            fields["data"] = json.dumps(fields["data"])
        assignments = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE benchmark_runs SET {assignments} WHERE id = ?", (*fields.values(), run_id))  # nosec B608

    def update_benchmark_job(self, run_id: str, idx: int, **fields: Any) -> None:
        unknown = set(fields) - {"status", "error", "metrics", "samples"}
        if unknown:
            raise ValueError(f"unknown benchmark job fields: {sorted(unknown)}")
        for key in ("metrics", "samples"):
            if key in fields:
                fields[key] = json.dumps(fields[key])
        assignments = ", ".join(f"{k} = ?" for k in fields)
        sql = f"UPDATE benchmark_jobs SET {assignments} WHERE run_id = ? AND idx = ?"  # nosec B608
        self._exec(sql, (*fields.values(), run_id, idx))

    @staticmethod
    def _run(row: sqlite3.Row) -> dict:
        out = dict(row)
        out["data"] = json.loads(out["data"])
        return out

    def get_benchmark_run(self, run_id: str) -> dict | None:
        rows = self._exec("SELECT * FROM benchmark_runs WHERE id = ?", (run_id,))
        return self._run(rows[0]) if rows else None

    def list_benchmark_runs(self) -> list[dict]:
        return [self._run(r) for r in self._exec("SELECT * FROM benchmark_runs ORDER BY created_at DESC")]

    def benchmark_jobs(self, run_id: str) -> list[dict]:
        rows = self._exec("SELECT * FROM benchmark_jobs WHERE run_id = ? ORDER BY idx", (run_id,))
        out = []
        for r in rows:
            job = dict(r)
            job["metrics"] = json.loads(job["metrics"])
            job["samples"] = json.loads(job["samples"])
            out.append(job)
        return out

    def delete_benchmark_run(self, run_id: str) -> None:
        self._exec("DELETE FROM benchmark_runs WHERE id = ?", (run_id,))
