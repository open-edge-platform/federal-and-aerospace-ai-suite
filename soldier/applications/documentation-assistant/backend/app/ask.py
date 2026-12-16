# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Ask pipeline: streams chatqna-core's answer and returns the structured, cited answer.

SSE events sent to the UI:
  status  {"state": "waiting_for_index", "doc_name", "eta_s"} while a document is being embedded
  token   {"text"}   streamed answer text (raw, [Sx] markers included)
  answer  the structured answer (steps, citations, metrics, grounding)
  error   {"code", "message"}
  done    {}
Question and answer text are never logged or stored.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator

from . import answer as ans
from .clients import ChatqnaClient, ChatqnaError
from .db import Database
from .library import ChatqnaGate
from .metrics import MetricsService
from .settings import SettingsStore
from .sse import encode
from .tokens import TokenCounter

log = logging.getLogger("docassist.ask")

MAX_QUESTION_CHARS = 2000
# How long a question waits for the first document of an empty index.
INDEX_WAIT_S = 1800
PENDING = ("queued", "indexing")


class AskService:
    def __init__(
        self,
        chatqna: ChatqnaClient,
        gate: ChatqnaGate,
        db: Database,
        settings: SettingsStore,
        metrics: MetricsService | None,
        tokens: TokenCounter,
    ):
        self.chatqna = chatqna
        self.gate = gate
        self.db = db
        self.settings = settings
        self.metrics = metrics
        self.tokens = tokens
        self.poll_s = 1.0
        self.status_every_s = 5.0

    def _refusal(self, reason: str, texts: dict, language: str, devices: dict) -> str:
        return encode(
            "answer",
            {
                "answer_id": None,
                "language": language,
                "mode": "sop",
                "grounded": False,
                "refusal_reason": reason,
                "steps": [],
                "citations": [],
                "suggestions": [],
                "figures": [],
                "summary": texts.get(language, texts["en"]),
                "metrics": {"devices": devices},
            },
        )

    def _waiting(self, pending: list[dict]) -> str:
        busy = self.gate.busy_with
        if busy:
            doc = self.db.get_document(busy["doc_id"]) or {}
            remaining = max(0, round(busy["eta_s"] - (time.time() - busy["started_at"])))
        else:
            doc = pending[0] if pending else {}
            remaining = round(doc.get("pages", 0) * float(self.db.get_json("ingest_seconds_per_page", 0.5)))
        return encode("status", {"state": "waiting_for_index", "doc_name": doc.get("name"), "eta_s": remaining})

    async def _wait_for_first_index(self, docs: list[dict]) -> AsyncIterator[str | dict]:
        """Yields status frames until a document is indexed; yields the indexed map last (empty: give up)."""
        deadline = time.monotonic() + INDEX_WAIT_S
        last_status = None
        while True:
            indexed = {d["stored_name"]: d for d in docs if d["status"] == "indexed"}
            pending = [d for d in docs if d["status"] in PENDING]
            if indexed or not pending or time.monotonic() > deadline:
                yield indexed
                return
            if last_status is None or time.monotonic() - last_status >= self.status_every_s:
                last_status = time.monotonic()
                yield self._waiting(pending)
            await asyncio.sleep(self.poll_s)
            docs = self.db.list_documents()

    async def stream(self, question: str) -> AsyncIterator[str]:
        settings = self.settings.current()
        language = settings["language"]
        devices = dict(settings["devices"])
        min_relevance = float(settings["min_relevance"])
        question = ans.normalize_question(question)
        if ans.classify_question(question):
            yield self._refusal("not_a_question", ans.NOT_A_QUESTION_TEXT, language, devices)
            yield encode("done", {})
            return

        indexed: dict = {}
        async for item in self._wait_for_first_index(self.db.list_documents()):
            if isinstance(item, dict):
                indexed = item
            else:
                yield item
        if not indexed:
            yield self._refusal("no_documents", ans.EMPTY_LIBRARY_TEXT, language, devices)
            yield encode("done", {})
            return

        if self.gate.lock.locked() and self.gate.busy_with:
            yield self._waiting([])

        async with self.gate.lock:
            if not self.gate.ready.is_set():
                yield encode("error", {"code": "chatqna_unavailable", "message": "The answer service is restarting"})
                yield encode("done", {})
                return
            yield encode("status", {"state": "retrieving"})
            t0 = time.monotonic()
            t_first = t_last = None
            text, sources, held = "", [], ""
            try:
                # Leaving the loop early closes the upstream request, which stops generation in chatqna.
                async with contextlib.aclosing(self.chatqna.chat_stream(question)) as events:
                    async for event in events:
                        if event.event == "sources":
                            sources = _sources(event.data)
                            if not text and _below_threshold(sources, min_relevance):
                                break
                            continue
                        if event.event != "message" or not event.data:
                            continue
                        now = time.monotonic()
                        if t_first is None and event.data.strip():
                            t_first = now
                        t_last = now
                        text += event.data
                        if ans.could_become_not_found(text):
                            held += event.data
                            continue
                        if not ans.is_not_found(text):
                            yield encode("token", {"text": held + event.data})
                        held = ""
                        if "\n" in event.data and ans.step_count(text) > ans.MAX_STEPS:
                            break
            except ChatqnaError as exc:
                log.warning("chatqna chat failed status=%s", exc.status)
                yield encode("error", {"code": "chatqna_error", "message": "The answer service returned an error"})
                yield encode("done", {})
                return
            except Exception as exc:  # connection dropped (restart, crash)
                log.warning("chatqna chat interrupted: %s", type(exc).__name__)
                yield encode("error", {"code": "chatqna_unavailable", "message": "The answer service is not reachable"})
                yield encode("done", {})
                return
            t_end = time.monotonic()

        metrics = self._metrics(settings, text, t0, t_first, t_last or t_end, t_end)
        result = ans.assemble(
            text=text,
            sources=sources,
            docs_by_stored_name=indexed,
            language=language,
            min_relevance=min_relevance,
            metrics=metrics,
            devices=devices,
        )
        log.info(
            "answered grounded=%s reason=%s sources=%d ttft_ms=%s tokens=%s",
            result["grounded"],
            result["refusal_reason"],
            len(sources),
            metrics["ttft_ms"],
            metrics["completion_tokens"],
        )
        yield encode("answer", result)
        yield encode("done", {})
        if self.metrics:
            await self.metrics.push_kpi(
                {
                    k: metrics[k]
                    for k in ("ttft_ms", "tpot_ms", "tokens_per_s", "e2e_ms", "completion_tokens")
                    if metrics.get(k) is not None
                }
                | {"grounded": 1 if result["grounded"] else 0},
                {
                    "stage": "ask",
                    "model": settings["models"]["llm"],
                    "device": devices["llm"],
                    "profile": settings.get("profile", "default"),
                    "tokens": metrics["token_count_method"],
                },
            )

    def _metrics(
        self, settings: dict, text: str, t0: float, t_first: float | None, t_last: float, t_end: float
    ) -> dict:
        tokens, method = self.tokens.count(settings["models"]["llm"], text)
        return {
            **timing_metrics(tokens, t0, t_first, t_last, t_end),
            "prompt_tokens": None,
            "token_count_method": method,
            "ttft_includes": "retrieval+rerank+prefill",
        }


def timing_metrics(tokens: int, t0: float, t_first: float | None, t_last: float, t_end: float) -> dict:
    """TTFT/TPOT/tokens-per-second/E2E from monotonic timestamps of a streamed answer."""
    ttft = (t_first - t0) * 1000 if t_first is not None else None
    decode_s = (t_last - t_first) if t_first is not None else 0
    tpot = decode_s * 1000 / (tokens - 1) if tokens > 1 and decode_s > 0 else None
    return {
        "ttft_ms": round(ttft, 1) if ttft is not None else None,
        "tpot_ms": round(tpot, 2) if tpot is not None else None,
        "tokens_per_s": round((tokens - 1) / decode_s, 2) if tokens > 1 and decode_s > 0 else None,
        "e2e_ms": round((t_end - t0) * 1000, 1),
        "completion_tokens": tokens,
    }


def _sources(data: str) -> list[dict]:
    try:
        body = json.loads(data)
    except ValueError:
        return []
    sources = body.get("sources", []) if isinstance(body, dict) else []
    return [s for s in sources if isinstance(s, dict) and isinstance(s.get("id"), str)]


def _below_threshold(sources: list[dict], min_relevance: float) -> bool:
    """True when no source can ground an answer (the answer would be refused anyway)."""
    scores = [s["relevance_score"] for s in sources if isinstance(s.get("relevance_score"), (int, float))]
    return not sources or (bool(scores) and max(scores) < min_relevance)
