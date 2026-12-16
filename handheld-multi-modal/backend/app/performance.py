# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Rolling, process-local performance KPIs for the Panel.

Time to alert, time to spoken answer, per-camera frame rates,
approximate answer speed, peak memory and the Handheld's own view of
service calls (speech recognition, speech synthesis, first words). Every store is bounded and every
call is a few dictionary operations under one lock, so recording never slows
ingest, inference or playback. Values are described, never judged: there are
no targets and no pass/fail. A value shows from the first sample; the 95th
percentile only from P95_MIN_SAMPLES, because below that it is just the maximum.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque

VERSION = 1
WINDOW_SECONDS = 300.0
FPS_WINDOW_SECONDS = 5.0
OFFLINE_SECONDS = 5.0
MAX_SAMPLES = 2000
# Nearest-rank p95 of fewer than 20 samples is the largest sample.
P95_MIN_SAMPLES = 20
MAX_CAMERAS = 64
VOICE_STAGES = ("hear", "think", "speak")
VOICE_OUTCOMES = ("spoken", "blocked", "failed")


def _number(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return float(value) if math.isfinite(value) else None
        except OverflowError:
            return None
    return None


def _percentile(ordered: list[float], q: float) -> float:
    """Nearest-rank percentile of an already sorted list."""
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


class Window:
    """Samples from the last `seconds`, at most `size` of them."""

    def __init__(self, seconds: float = WINDOW_SECONDS, size: int = MAX_SAMPLES):
        self.seconds = seconds
        self.samples: deque = deque(maxlen=size)

    def add(self, value: float, now: float) -> None:
        self.samples.append((now, value))

    def values(self, now: float) -> list[float]:
        while self.samples and self.samples[0][0] < now - self.seconds:
            self.samples.popleft()
        return [value for _, value in self.samples]


def _status(count: int) -> str:
    return "info" if count else "no_data"


def summary(values: list[float], digits: int = 3) -> dict:
    """Last, p50, p95 (nearest rank) and count. Status is no_data or info; p95
    is None until there are P95_MIN_SAMPLES samples."""
    if not values:
        return {"last": None, "p50": None, "p95": None, "count": 0, "status": "no_data"}
    ordered = sorted(values)
    return {"last": round(values[-1], digits), "p50": round(_percentile(ordered, 50), digits),
            "p95": (round(_percentile(ordered, 95), digits)
                    if len(values) >= P95_MIN_SAMPLES else None), "count": len(values),
            "status": _status(len(values))}


def _handheld(values: dict, unit: str) -> dict:
    """A summary labelled as measured by the Handheld."""
    return {**values, "unit": unit, "source": "handheld"}


class Camera:
    def __init__(self):
        self.session = None
        self.counts: deque = deque(maxlen=MAX_SAMPLES)
        self.last = None


class Performance:
    def __init__(self, clock=time.monotonic, wall=time.time):
        self.clock, self.wall = clock, wall
        self.lock = threading.Lock()
        self.cameras: dict[str, Camera] = {}
        self.alert = Window()
        self.voice = Window()
        self.stages = {name: Window() for name in VOICE_STAGES}
        self.ack = Window()
        self.untimed = Window()
        self.words_per_second = Window()
        self.first_words = Window()
        # Handheld-observed service calls: successful end-to-end durations only.
        self.asr_seconds, self.asr_rtfx = Window(), Window()
        self.tts_seconds, self.tts_rtf = Window(), Window()
        self.memory = Window()
        self.memory_sampled = self.memory_now = None

    # -- recording ---------------------------------------------------------
    def frame(self, stream_id: str, context: dict) -> None:
        """One published observation. The pipeline's frame counter is cumulative
        per tracking session, so a lost MQTT message never breaks the rate."""
        now = self.clock()
        frames, produced = context.get("frame_sequence"), _number(context.get("observed_at"))
        if (not isinstance(frames, int) or isinstance(frames, bool) or frames < 0
                or _number(frames) is None or produced is None):
            return
        with self.lock:
            camera = self.cameras.get(stream_id)
            if camera is None:
                if len(self.cameras) >= MAX_CAMERAS:
                    # Removed cameras are never reused; drop the longest-silent one.
                    del self.cameras[min(self.cameras, key=lambda key: self.cameras[key].last or 0)]
                camera = self.cameras[stream_id] = Camera()
            session = context.get("tracking_session_id")
            previous = camera.counts[-1] if camera.counts else None
            if camera.session == session and previous and frames == previous[1]:
                return  # A redelivered observation is not a new frame.
            if camera.session != session or (previous and (
                    frames < previous[1] or not 0 <= produced - previous[0] <= FPS_WINDOW_SECONDS)):
                # A restarted pipeline counts from zero again; after a long gap
                # (or a clock step) the rate is measured afresh.
                camera.session = session
                camera.counts.clear()
            # On the producer's clock (observed_at, stamped as the frame is
            # processed), so messages delivered in a burst do not read as speed.
            camera.counts.append((produced, frames))
            while len(camera.counts) > 1 and camera.counts[1][0] <= produced - FPS_WINDOW_SECONDS:
                camera.counts.popleft()
            camera.last = now

    def alert_raised(self, seconds: float) -> None:
        """The object's first published detection to the alert being created."""
        if _number(seconds) is not None and 0 <= seconds < 3600:
            with self.lock:
                self.alert.add(seconds, self.clock())

    def voice_turn(self, outcome: str, spoken_answer_seconds: float | None = None,
                   stages: dict | None = None, ack_seconds: float | None = None) -> None:
        """Browser-measured: recorded-question upload to first answer playback."""
        now = self.clock()
        with self.lock:
            if outcome != "spoken" or spoken_answer_seconds is None:
                self.untimed.add(outcome, now)
                return
            self.voice.add(spoken_answer_seconds, now)
            for name, value in (stages or {}).items():
                if name in self.stages:
                    self.stages[name].add(value, now)
            if ack_seconds is not None:
                self.ack.add(ack_seconds, now)

    def answer_streamed(self, first_text_seconds: float, generation_seconds: float,
                        text: str) -> None:
        """Approximate speed from streamed text. Text chunks are not tokens, so
        this is reported as approximate words per second, never as tokens."""
        now = self.clock()
        words = len(text.split())
        streaming = generation_seconds - first_text_seconds
        with self.lock:
            if first_text_seconds > 0:
                self.first_words.add(first_text_seconds, now)
            if words >= 5 and streaming >= 0.2:
                self.words_per_second.add(words / streaming, now)

    def asr_call(self, seconds: float, audio_seconds: float) -> None:
        """One successful transcription as the Backend saw it: request time
        (includes queue wait and loopback) and the speed factor over real time."""
        self._service_call(self.asr_seconds, self.asr_rtfx, seconds, audio_seconds,
                           lambda: audio_seconds / seconds)

    def tts_call(self, seconds: float, audio_seconds: float) -> None:
        """One successful synthesis (not a cache hit). SpeechT5 returns the whole
        WAV, so request time is also the time to first audio."""
        self._service_call(self.tts_seconds, self.tts_rtf, seconds, audio_seconds,
                           lambda: seconds / audio_seconds)

    def _service_call(self, request_window: Window, ratio_window: Window, seconds, audio_seconds,
                      ratio) -> None:
        seconds, audio_seconds = _number(seconds), _number(audio_seconds)
        if seconds is None or audio_seconds is None or seconds <= 0 or audio_seconds <= 0:
            return
        now = self.clock()
        with self.lock:
            request_window.add(seconds, now)
            ratio_window.add(ratio(), now)

    def telemetry_polled(self, telemetry: dict | None) -> None:
        """Called by the telemetry poller after every poll, so the memory peak
        does not depend on a client reading the Performance view."""
        now, current = self.clock(), None
        for metric in (telemetry or {}).get("metrics") or []:
            if metric.get("id") == "memory_used_percent" and metric.get("state") == "ok":
                current = _number(metric.get("value"))
                sampled = metric.get("sampled_utc")
        with self.lock:
            self.memory_now = current
            if current is not None and sampled != self.memory_sampled:
                self.memory_sampled = sampled
                self.memory.add(current, now)

    # -- reading -----------------------------------------------------------
    def _camera(self, camera: Camera | None, now: float) -> dict:
        if camera is None or camera.last is None:
            return {"health": "no_data"}
        first, last = camera.counts[0], camera.counts[-1]
        span = last[0] - first[0]
        # Frames the pipeline processed, from the counter it already publishes.
        processed = round((last[1] - first[1]) / span, 1) if span >= 1.0 else None
        if now - camera.last > OFFLINE_SECONDS:
            return {"health": "offline", "processed_fps": None}
        return {"health": "starting" if processed is None else "live", "processed_fps": processed}

    def snapshot(self, stream_ids: list[str] | None = None) -> dict:
        now = self.clock()
        with self.lock:
            memory_now = self.memory_now
            ids = list(self.cameras) if stream_ids is None else list(stream_ids)
            cameras = {stream_id: self._camera(self.cameras.get(stream_id), now) for stream_id in ids}
            alert = summary(self.alert.values(now))
            voice = summary(self.voice.values(now))
            stages = {name: summary(window.values(now))["p50"]
                      for name, window in self.stages.items()}
            ack = summary(self.ack.values(now))["p50"]
            untimed = len(self.untimed.values(now))
            speed = summary(self.words_per_second.values(now), digits=1)
            first_words = summary(self.first_words.values(now))
            asr = summary(self.asr_seconds.values(now)), summary(self.asr_rtfx.values(now), 2)
            tts = summary(self.tts_seconds.values(now)), summary(self.tts_rtf.values(now), 2)
            memory_values = self.memory.values(now)
        live = sum(c["health"] == "live" for c in cameras.values())
        return {
            "version": VERSION, "window_seconds": WINDOW_SECONDS, "generated_at": self.wall(),
            "kpis": {
                "time_to_alert": {**alert, "unit": "s"},
                "spoken_answer": {**voice, "unit": "s", "stages": stages,
                                  "acknowledged_p50": ack, "untimed": untimed},
                "cameras": {"live": live, "total": len(cameras)},
                "answer_speed": {**speed, "unit": "words/s", "approximate": True},
                # last: last known reading; now: the latest poll's (None when unavailable).
                "memory": {"last": memory_values[-1] if memory_values else None, "now": memory_now,
                           "peak": max(memory_values) if memory_values else None,
                           "count": len(memory_values), "unit": "%",
                           "status": _status(len(memory_values))},
                # Observed by the Handheld, so they include queue wait and loopback.
                # They stay the tile headlines; service series only add Details.
                "services": {
                    "chat": {"first_words": _handheld(first_words, "s")},
                    "asr": {"request_seconds": _handheld(asr[0], "s"),
                            "rtfx": _handheld(asr[1], "x")},
                    "tts": {"request_seconds": _handheld(tts[0], "s"),
                            "rtf": _handheld(tts[1], "ratio")},
                },
            },
            "cameras": cameras,
        }


MAX_MARK_MS = 120_000


def parse_voice_mark(body) -> dict:
    """Validate a browser voice-turn mark; returns voice_turn() keyword arguments.

    {"kind": "voice_turn", "outcome": "spoken"|"blocked"|"failed",
     "spoken_answer_ms": int, "ack_ms": int, "stages": {stage: int}}
    Durations are whole milliseconds on the browser's monotonic clock.
    """
    def duration(value, name):
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= MAX_MARK_MS:
            raise ValueError(f"{name} must be whole milliseconds from 0 to {MAX_MARK_MS}")
        return value / 1000

    if (not isinstance(body, dict) or body.get("kind") != "voice_turn"
            or set(body) - {"kind", "outcome", "spoken_answer_ms", "ack_ms", "stages"}):
        raise ValueError("provide kind voice_turn with outcome and optional timings only")
    outcome = body.get("outcome")
    if outcome not in VOICE_OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(VOICE_OUTCOMES)}")
    if outcome != "spoken":
        if set(body) - {"kind", "outcome"}:
            raise ValueError("only a spoken turn carries timings")
        return {"outcome": outcome}
    stages = body.get("stages", {})
    if not isinstance(stages, dict) or set(stages) - set(VOICE_STAGES):
        raise ValueError(f"stages may only name {', '.join(VOICE_STAGES)}")
    return {"outcome": outcome,
            "spoken_answer_seconds": duration(body.get("spoken_answer_ms"), "spoken_answer_ms"),
            "stages": {name: duration(value, name) for name, value in stages.items()},
            "ack_seconds": duration(body["ack_ms"], "ack_ms") if "ack_ms" in body else None}
