# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path

from handheld.voice.phrases import COMMANDS, match_command, normalize

_DOCS = Path(__file__).resolve().parents[1] / "docs" / "user-guide" / "voice-commands.md"


def test_normalize_strips_punctuation_and_case():
  assert normalize("  Start Localization! ") == "start localization"
  assert normalize("camera-on") == "camera on"


def test_canonical_phrases_match():
  expected = {
    "start localization": "start_localization",
    "stop localization": "stop_localization",
    "start mapping": "start_mapping",
    "stop mapping": "stop_mapping",
    "show camera": "show_camera",
    "hide camera": "hide_camera",
    "detection on": "detection_on",
    "detection off": "detection_off",
    "open log": "open_log",
    "open settings": "open_settings",
    "close panel": "close_panel",
    "save map": "save_map",
    "send map": "send_map",
    "recall map": "recall_map",
    "clear map": "clear_map",
    "link scene": "link_scene",
    "process scan": "process_scan",
    "recenter": "recenter",
    "show mesh": "show_mesh",
    "hide mesh": "hide_mesh",
    "show points": "show_points",
    "hide points": "hide_points",
    "show grid": "show_grid",
    "hide grid": "hide_grid",
    "show boxes": "show_boxes",
    "hide boxes": "hide_boxes",
    "fullscreen": "fullscreen",
    "enter fullscreen": "enter_fullscreen",
    "exit fullscreen": "exit_fullscreen",
    "stop listening": "stop_listening",
    "confirm": "confirm",
    "cancel": "cancel",
  }
  for phrase, intent in expected.items():
    assert match_command(phrase) == intent, phrase


def test_every_alias_matches_its_intent():
  for cmd in COMMANDS:
    for phrase in cmd.phrases:
      assert match_command(phrase) == cmd.intent, phrase


def test_filler_words_still_match():
  assert match_command("please start localization now") == "start_localization"
  assert match_command("start the mapping") == "start_mapping"
  assert match_command("could you hide the camera") == "hide_camera"


def test_start_stop_mapping_are_not_confused():
  assert match_command("start mapping") == "start_mapping"
  assert match_command("stop mapping") == "stop_mapping"
  assert match_command("start localization") == "start_localization"
  assert match_command("stop localization") == "stop_localization"
  assert match_command("mapping") is None
  assert match_command("localization") is None


def test_single_typo_on_long_phrase():
  assert match_command("start localizaton") == "start_localization"
  assert match_command("star mapping") == "start_mapping"


def test_unknown_and_empty():
  assert match_command("") is None
  assert match_command("   ") is None
  assert match_command("make coffee") is None
  assert match_command("hello") is None


def test_confirm_aliases_are_exact():
  assert match_command("yes") == "confirm"
  assert match_command("no") == "cancel"
  assert match_command("ok") == "confirm"
  assert match_command("okay") is None


def test_exit_fullscreen_beats_quit_exit():
  assert match_command("exit fullscreen") == "exit_fullscreen"
  assert match_command("exit") is None
  assert match_command("windowed") == "exit_fullscreen"
  assert match_command("close app") is None
  assert match_command("open view") is None
  assert match_command("genai scene") is None


def test_docs_list_every_phrase():
  docs = _DOCS.read_text(encoding="utf-8")
  for cmd in COMMANDS:
    for phrase in cmd.phrases:
      assert f"`{phrase}`" in docs, phrase
