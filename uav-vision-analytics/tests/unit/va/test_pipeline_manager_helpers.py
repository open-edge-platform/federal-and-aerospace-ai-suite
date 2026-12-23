# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-07: the small helpers of the pipeline manager: stream probe, stop wait, arm messages."""
import subprocess

import pytest
import requests

from lib import va

m = va.manager()


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    monkeypatch.setattr(m, "RTSP_PROBE_RETRIES", 2)


def completed(code, out=b""):
    return subprocess.CompletedProcess([], code, stdout=out, stderr=b"")


def test_a_stream_with_a_video_track_is_available(monkeypatch):
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: completed(0, b"codec_type=video\n"))
    assert m.rtsp_available("rtsp://h/x") is True


def test_a_stream_is_retried_and_then_reported_missing(monkeypatch):
    calls = []
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: calls.append(1) or completed(1))
    assert m.rtsp_available("rtsp://h/x") is False and len(calls) == 2


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("ffprobe", 1), FileNotFoundError("ffprobe")])
def test_a_probe_that_cannot_run_counts_as_unavailable(monkeypatch, error):
    def boom(*a, **k):
        raise error

    monkeypatch.setattr(m.subprocess, "run", boom)
    assert m.rtsp_available("rtsp://h/x") is False


def test_a_probe_that_succeeds_without_a_video_track_is_unavailable(monkeypatch):
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: completed(0, b"nothing"))
    assert m.rtsp_available("rtsp://h/x") is False


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.mark.parametrize("reply,expected", [(Reply(200, {"state": "ABORTED"}), True), (Reply(404), True),
                                            (Reply(200, {"state": "COMPLETED"}), True), (Reply(200, {"state": "ERROR"}), True)])
def test_a_stopped_instance_is_reported_stopped(monkeypatch, reply, expected):
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: reply)
    assert m._wait_until_stopped("i") is expected


def test_an_instance_that_keeps_running_times_out(monkeypatch):
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: Reply(200, {"state": "RUNNING"}))
    ticks = iter(range(0, 1000, 100))
    monkeypatch.setattr(m.time, "time", lambda: next(ticks))
    assert m._wait_until_stopped("i") is False


def test_a_status_call_that_fails_is_retried_until_the_deadline(monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(m.requests, "get", down)
    ticks = iter(range(0, 1000, 100))
    monkeypatch.setattr(m.time, "time", lambda: next(ticks))
    assert m._wait_until_stopped("i") is False


def test_delete_never_raises(monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(m.requests, "delete", down)
    m._delete("i")


@pytest.mark.parametrize("payload,expected", [(b'{"armed": true}', True), (b'{"armed": false}', False), (b'{"armed": 0}', False),
                                              (b'{"other": 1}', None), (b"[1]", None), (b"nope", None), (None, None)])
def test_arm_messages_are_read_or_ignored(payload, expected):
    assert m.armed_from_payload(payload) is expected
