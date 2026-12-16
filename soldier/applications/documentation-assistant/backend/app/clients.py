# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""HTTP clients for chatqna-core and the restricted Docker socket proxy."""

from __future__ import annotations

import mimetypes
from collections.abc import AsyncIterator
from pathlib import Path

import httpx

from .sse import SSEEvent, SSEParser


class ChatqnaError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        return str(body.get("detail", body))
    except ValueError:
        return resp.text[:300]


class ChatqnaClient:
    """Thin client for the stock chatqna-core REST API (routes served at the root)."""

    def __init__(
        self, base_url: str, ingest_timeout_s: float = 3600, transport: httpx.AsyncBaseTransport | None = None
    ):
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(30.0, read=600.0),
            transport=transport,
            trust_env=False,
        )
        self.ingest_timeout_s = ingest_timeout_s

    async def aclose(self) -> None:
        await self._client.aclose()

    async def health(self, timeout: float = 3.0) -> bool:
        try:
            resp = await self._client.get("/health", timeout=timeout)
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def devices(self) -> list[str]:
        resp = await self._client.get("/devices", timeout=10.0)
        if resp.status_code != 200:
            raise ChatqnaError(_detail(resp), resp.status_code)
        return list(resp.json().get("devices", []))

    async def model(self) -> str | None:
        resp = await self._client.get("/model", timeout=10.0)
        return resp.json().get("llm_model") if resp.status_code == 200 else None

    async def list_documents(self) -> list[str]:
        resp = await self._client.get("/documents", timeout=60.0)
        if resp.status_code != 200:
            raise ChatqnaError(_detail(resp), resp.status_code)
        return list(resp.json().get("metadata", {}).get("documents", []))

    async def upload(self, stored_name: str, path: Path) -> None:
        mime = mimetypes.guess_type(stored_name)[0] or "application/octet-stream"
        with path.open("rb") as f:
            resp = await self._client.post(
                "/documents",
                files=[("files", (stored_name, f, mime))],
                timeout=httpx.Timeout(60.0, read=self.ingest_timeout_s),
            )
        if resp.status_code != 200:
            raise ChatqnaError(_detail(resp), resp.status_code)

    async def delete(self, stored_name: str) -> None:
        resp = await self._client.delete(
            "/documents", params={"document": stored_name, "delete_all": "false"}, timeout=120.0
        )
        if resp.status_code not in (200, 204, 404):
            raise ChatqnaError(_detail(resp), resp.status_code)

    async def delete_all(self) -> None:
        resp = await self._client.delete("/documents", params={"delete_all": "true"}, timeout=120.0)
        if resp.status_code not in (200, 204, 404):
            raise ChatqnaError(_detail(resp), resp.status_code)

    async def chat_stream(self, question: str) -> AsyncIterator[SSEEvent]:
        """Streams SSE events from `/chat` (token `message` events, then `sources`)."""
        async with self._client.stream("POST", "/chat", json={"input": question, "stream": True}) as resp:
            if resp.status_code != 200:
                await resp.aread()
                raise ChatqnaError(_detail(resp), resp.status_code)
            parser = SSEParser()
            async for text in resp.aiter_text():
                for event in parser.feed(text):
                    yield event
            for event in parser.close():
                yield event


class DockerProxyClient:
    """Client for the socket-proxy sidecar, which only allows inspect and restart of chatqna."""

    def __init__(self, base_url: str, container: str, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(base_url=base_url, timeout=30.0, transport=transport, trust_env=False)
        self.container = container

    async def aclose(self) -> None:
        await self._client.aclose()

    async def inspect(self) -> dict:
        resp = await self._client.get(f"/containers/{self.container}/json")
        resp.raise_for_status()
        state = resp.json().get("State", {})
        return {
            "status": state.get("Status"),
            "running": state.get("Running"),
            "restarting": state.get("Restarting"),
            "exit_code": state.get("ExitCode"),
            "started_at": state.get("StartedAt"),
            "oom_killed": state.get("OOMKilled"),
            "error": state.get("Error") or None,
        }

    async def restart(self, timeout_s: int = 20) -> None:
        resp = await self._client.post(
            f"/containers/{self.container}/restart", params={"t": str(timeout_s)}, timeout=timeout_s + 60
        )
        if resp.status_code not in (204, 200):
            raise RuntimeError(f"restart failed: HTTP {resp.status_code} {resp.text[:200]}")
