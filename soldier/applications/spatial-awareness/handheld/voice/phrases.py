# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Fixed voice-command phrases mapped to UI intents (no LLM)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_PUNCT = re.compile(r"[^\w\s]+", re.UNICODE)


@dataclass(frozen=True)
class VoiceCommand:
    """!One intent and the spoken phrases that trigger it."""

    intent: str
    phrases: tuple[str, ...]


# Canonical phrase is first in ``phrases``. Localization/mapping use the four
# session phrases only — no "start slam" / "mapping on" aliases.
COMMANDS: tuple[VoiceCommand, ...] = (
    VoiceCommand("start_localization", ("start localization",)),
    VoiceCommand("stop_localization", ("stop localization",)),
    VoiceCommand("start_mapping", ("start mapping",)),
    VoiceCommand("stop_mapping", ("stop mapping",)),
    VoiceCommand("show_camera", ("show camera", "camera on", "show preview")),
    VoiceCommand("hide_camera", ("hide camera", "camera off")),
    VoiceCommand("detection_on", ("detection on", "enable detection", "start detection")),
    VoiceCommand("detection_off", ("detection off", "disable detection", "stop detection")),
    VoiceCommand("open_log", ("open log", "show log")),
    VoiceCommand("open_settings", ("open settings", "show settings", "app settings")),
    VoiceCommand("close_panel", ("close panel", "go back", "back")),
    VoiceCommand("save_map", ("save map", "save locally")),
    VoiceCommand("send_map", ("upload map", "send map", "publish map")),
    VoiceCommand("recall_map", ("recall map", "download map")),
    VoiceCommand("clear_map", ("clear map", "delete map")),
    VoiceCommand("link_scene", ("link scene", "link to scene")),
    VoiceCommand(
        "process_scan",
        ("process scan", "build model", "build scene", "reconstruct scene", "reconstruct map"),
    ),
    VoiceCommand("recenter", ("recenter", "recenter view", "recenter on device")),
    VoiceCommand("show_mesh", ("show mesh",)),
    VoiceCommand("hide_mesh", ("hide mesh",)),
    VoiceCommand("show_points", ("show points",)),
    VoiceCommand("hide_points", ("hide points",)),
    VoiceCommand("show_grid", ("show grid",)),
    VoiceCommand("hide_grid", ("hide grid",)),
    VoiceCommand("show_boxes", ("show boxes", "show detections")),
    VoiceCommand("hide_boxes", ("hide boxes", "hide detections")),
    VoiceCommand("fullscreen", ("fullscreen",)),
    VoiceCommand("enter_fullscreen", ("enter fullscreen",)),
    VoiceCommand("exit_fullscreen", ("exit fullscreen", "windowed")),
    VoiceCommand("stop_listening", ("stop listening", "voice off", "mic off")),
    VoiceCommand("confirm", ("confirm", "yes", "ok")),
    VoiceCommand("cancel", ("cancel", "no")),
)


def normalize(text: str) -> str:
    """!Lowercase, strip punctuation, collapse whitespace."""
    cleaned = _PUNCT.sub(" ", (text or "").lower().replace("'", ""))
    return " ".join(cleaned.split())


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i]
        for j, cb in enumerate(b, start=1):
            ins = cur[j - 1] + 1
            delete = prev[j] + 1
            sub = prev[j - 1] + (ca != cb)
            cur.append(min(ins, delete, sub))
        prev = cur
    return prev[-1]


def _tokens_in_order(need: list[str], have: list[str]) -> bool:
    if not need:
        return False
    i = 0
    for tok in have:
        if i < len(need) and tok == need[i]:
            i += 1
    return i == len(need)


def _fuzzy_ok(phrase: str) -> bool:
    return len(phrase.split()) >= 2


def utterance_payload(transcript: str) -> dict:
    """!Map a Whisper-style transcript to the JS voice-heard payload."""
    text = (transcript or "").strip()
    intent = match_command(text) if text else None
    return {"text": text, "intent": intent or ""}


def match_command(transcript: str) -> str | None:
    """!Return the intent for ``transcript``, or None if unrecognized."""
    text = normalize(transcript)
    if not text:
        return None
    have = text.split()

    for cmd in COMMANDS:
        if text in cmd.phrases:
            return cmd.intent

    subsequence: list[tuple[int, str]] = []
    for cmd in COMMANDS:
        for phrase in cmd.phrases:
            need = phrase.split()
            if _tokens_in_order(need, have):
                subsequence.append((len(need), cmd.intent))
                break
    if subsequence:
        subsequence.sort(key=lambda item: item[0], reverse=True)
        best_len = subsequence[0][0]
        winners = {intent for length, intent in subsequence if length == best_len}
        if len(winners) == 1:
            return subsequence[0][1]

    fuzzy: list[tuple[int, str]] = []
    for cmd in COMMANDS:
        for phrase in cmd.phrases:
            if not _fuzzy_ok(phrase):
                continue
            dist = _levenshtein(text, phrase)
            if dist <= 1:
                fuzzy.append((dist, cmd.intent))
                break
    if fuzzy:
        fuzzy.sort(key=lambda item: item[0])
        best = fuzzy[0][0]
        winners = {intent for dist, intent in fuzzy if dist == best}
        if len(winners) == 1:
            return fuzzy[0][1]
    return None
