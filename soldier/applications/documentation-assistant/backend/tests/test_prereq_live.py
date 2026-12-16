# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import json
import time

import pytest

from app import prereq_live


class FakeChatqna:
    def __init__(self, healthy):
        self.healthy = healthy

    async def health(self):
        return self.healthy

    async def devices(self):
        return ["CPU"]


class FakeDocker:
    async def inspect(self):
        return {"status": "running"}


class FakeMetrics:
    async def series_names(self):
        return list(prereq_live.REQUIRED_SERIES)


def run(tmp_path, *, healthy, gate, indexing, host=None):
    report = tmp_path / "prereq-host.json"
    if host is not None:
        report.write_text(json.dumps(host))
    return asyncio.run(
        prereq_live.container_checks(
            data_dir=tmp_path,
            model_cache=tmp_path,
            chatqna=FakeChatqna(healthy),
            docker=FakeDocker(),
            metrics=FakeMetrics(),
            gate_state=gate,
            host_report=report,
            indexing=indexing,
        )
    )


def chatqna_check(rep):
    return next(c for c in rep["checks"] if c["id"] == "chatqna")


@pytest.mark.parametrize(
    "healthy,gate,indexing,status",
    [
        (True, "ready", False, "ok"),
        (False, "ready", True, "warn"),  # busy embedding: /health times out, not a failure
        (False, "switching", False, "warn"),
        (False, "ready", False, "fail"),
        (False, "down", True, "fail"),
    ],
)
def test_chatqna_check_states(tmp_path, healthy, gate, indexing, status):
    assert chatqna_check(run(tmp_path, healthy=healthy, gate=gate, indexing=indexing))["status"] == status


def test_selected_device_not_seen_warns(tmp_path):
    rep = asyncio.run(
        prereq_live.container_checks(
            data_dir=tmp_path,
            model_cache=tmp_path,
            chatqna=FakeChatqna(True),
            docker=FakeDocker(),
            metrics=FakeMetrics(),
            gate_state="ready",
            host_report=tmp_path / "none.json",
            selected_devices={"llm": "CPU", "embedding": "NPU", "reranker": "CPU"},
        )
    )
    check = next(c for c in rep["checks"] if c["id"] == "openvino_devices")
    assert check["status"] == "warn" and "embedding on NPU" in check["detail"] and "llm" not in check["detail"]


def test_host_report_is_merged_and_stale_report_warns(tmp_path):
    host = {
        "generated_at": time.time() - 90 * 86400,
        "checks": [
            {"id": "docker", "title": "Docker Engine", "status": "ok", "detail": "29", "fix": "", "blocking": True}
        ],
    }
    rep = run(tmp_path, healthy=True, gate="ready", indexing=False, host=host)
    by_id = {c["id"]: c for c in rep["checks"]}
    assert by_id["docker"]["context"] == "host"
    assert by_id["host_report"]["status"] == "warn"
