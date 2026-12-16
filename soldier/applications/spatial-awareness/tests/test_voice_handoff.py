# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Text → intent → UI/backend actions, bypassing Whisper."""

import json
from pathlib import Path

import pytest

QCoreApplication = pytest.importorskip("PySide6.QtCore").QCoreApplication
QJSEngine = pytest.importorskip("PySide6.QtQml").QJSEngine

from handheld.voice.phrases import utterance_payload

_ROOT = Path(__file__).resolve().parents[1]
_DISPATCH_JS = _ROOT / "web" / "static" / "js" / "voice_dispatch.js"
_ENGINE = None


def _engine():
  global _ENGINE
  if _ENGINE is not None:
    return _ENGINE
  if QCoreApplication.instance() is None:
    QCoreApplication([])
  engine = QJSEngine()
  src = (
    _DISPATCH_JS.read_text(encoding="utf-8")
    .replace("export function", "function")
    .replace("export const", "const")
  )
  loaded = engine.evaluate(src, str(_DISPATCH_JS))
  if loaded.isError():
    raise AssertionError(loaded.toString())
  _ENGINE = engine
  return engine


def _eval(script):
  out = _engine().evaluate(script)
  if out.isError():
    raise AssertionError(out.toString())
  return json.loads(out.toString())


def _play_slam(transcripts, *, slam_running=False, mapping_enabled=False):
  payloads = [utterance_payload(text) for text in transcripts]
  intents = [item["intent"] for item in payloads]
  log = _eval("JSON.stringify(playSlamVoiceIntents(%s, %s))" % (
    json.dumps(intents),
    json.dumps({"slamRunning": slam_running, "mappingEnabled": mapping_enabled}),
  ))
  return payloads, log


def _play(transcripts, **state):
  payloads = [utterance_payload(text) for text in transcripts]
  intents = [item["intent"] for item in payloads]
  log = _eval("JSON.stringify(playVoiceIntents(%s, %s))" % (
    json.dumps(intents),
    json.dumps(state),
  ))
  return payloads, log


def test_whisper_style_text_maps_to_slam_intents():
  assert utterance_payload("start mapping.")["intent"] == "start_mapping"
  assert utterance_payload("Stop mapping")["intent"] == "stop_mapping"
  assert utterance_payload("start localization")["intent"] == "start_localization"
  assert utterance_payload("stop localization!")["intent"] == "stop_localization"
  assert utterance_payload("please start the mapping now")["intent"] == "start_mapping"
  assert utterance_payload("make coffee")["intent"] == ""


def test_start_mapping_starts_slam_and_flips_stop_icon():
  _, log = _play_slam(["start mapping."])
  step = log[0]
  assert step["calls"] == [{"method": "startSlam", "args": [True]}]
  assert step["state"] == {"slamRunning": True, "mappingEnabled": True}
  assert step["ui"]["slamSymbol"] == "■"
  assert step["ui"]["slamActive"] is True
  assert step["ui"]["slamTitle"] == "Stop SLAM"


def test_start_localization_starts_without_mapping():
  _, log = _play_slam(["start localization"])
  step = log[0]
  assert step["calls"] == [{"method": "startSlam", "args": [False]}]
  assert step["state"] == {"slamRunning": True, "mappingEnabled": False}
  assert step["ui"]["slamSymbol"] == "■"


def test_stop_mapping_saves_then_stops_slam():
  _, log = _play_slam(["start mapping.", "stop mapping"])
  assert log[1]["calls"] == [{"method": "stopMapping", "args": []}]
  assert log[1]["state"] == {"slamRunning": True, "mappingEnabled": False}
  assert log[1]["ui"]["status"] == "Saving map…"
  assert log[1]["ui"]["slamTitle"] == "Stopping…"
  assert all(call["method"] != "setMappingMode" for call in log[1]["calls"])
  assert all(call["method"] != "stopSlam" for call in log[1]["calls"])


def test_stop_localization_stops_slam():
  _, log = _play_slam(["start mapping.", "stop localization"])
  assert log[1]["calls"] == [{"method": "stopSlam", "args": []}]
  assert log[1]["ui"]["slamTitle"] == "Stopping…"
  assert log[1]["state"]["slamRunning"] is True


def test_start_mapping_while_localizing_only_toggles_mode():
  _, log = _play_slam(["start localization", "start mapping"])
  assert log[1]["calls"] == [{"method": "setMappingMode", "args": [True]}]
  assert log[1]["state"] == {"slamRunning": True, "mappingEnabled": True}
  assert all(call["method"] != "startSlam" for call in log[1]["calls"])


def test_start_localization_while_mapping_only_toggles_mode():
  _, log = _play_slam(["start mapping.", "start localization"])
  assert log[1]["calls"] == [{"method": "setMappingMode", "args": [False]}]
  assert log[1]["state"] == {"slamRunning": True, "mappingEnabled": False}


def test_stop_mapping_when_idle_is_ui_only():
  _, log = _play_slam(["stop mapping"])
  assert log[0]["calls"] == []
  assert log[0]["state"] == {"slamRunning": False, "mappingEnabled": False}


def test_empty_scene_keeps_mapping_on():
  modes = _eval("""
    JSON.stringify([
      idleMappingMode({hasSavedMap: false, hasUsableRtabDb: false}, false, false),
      idleMappingMode({hasSavedMap: false, hasUsableRtabDb: false}, false, true)
    ])
  """)
  assert modes[0] == {"mappingEnabled": True, "pinned": False}
  assert modes[1] == {"mappingEnabled": True, "pinned": False}


def test_new_saved_map_defaults_to_localization():
  mode = _eval("""
    JSON.stringify(idleMappingMode({hasSavedMap: true, hasUsableRtabDb: false}, true, false))
  """)
  assert mode == {"mappingEnabled": False, "pinned": True}


def test_pinned_map_toggle_is_kept():
  mode = _eval("""
    JSON.stringify(idleMappingMode({hasSavedMap: false, hasUsableRtabDb: true}, true, true))
  """)
  assert mode == {"mappingEnabled": True, "pinned": True}


def test_stop_localization_works_even_if_js_missed_running_signal():
  _, log = _play_slam(
    ["stop localization"],
    slam_running=False,
    mapping_enabled=True,
  )
  assert log[0]["calls"] == [{"method": "stopSlam", "args": []}]


def test_camera_show_hide_and_aliases():
  for phrase in ("show camera", "camera on", "show preview"):
    assert utterance_payload(phrase)["intent"] == "show_camera"
  for phrase in ("hide camera", "camera off"):
    assert utterance_payload(phrase)["intent"] == "hide_camera"

  _, log = _play(["show camera.", "camera off"])
  assert log[0]["skip"] is None
  assert log[0]["calls"] == []
  assert log[0]["state"]["cameraVisible"] is True
  assert log[0]["ui"]["camActive"] is True
  assert log[1]["state"]["cameraVisible"] is False
  assert log[1]["ui"]["camActive"] is False


def test_detection_on_off_and_aliases():
  for phrase in ("detection on", "enable detection", "start detection"):
    assert utterance_payload(phrase)["intent"] == "detection_on"
  for phrase in ("detection off", "disable detection", "stop detection"):
    assert utterance_payload(phrase)["intent"] == "detection_off"
  assert utterance_payload("start detection")["intent"] != "start_mapping"
  assert utterance_payload("stop detection")["intent"] != "stop_mapping"

  _, log = _play(["start detection", "disable detection"])
  assert log[0]["calls"] == [{"method": "setDetectionEnabled", "args": [True]}]
  assert log[0]["state"]["detectionEnabled"] is True
  assert log[0]["ui"]["detectActive"] is True
  assert log[1]["calls"] == [{"method": "setDetectionEnabled", "args": [False]}]
  assert log[1]["state"]["detectionEnabled"] is False


def test_map_data_commands_and_aliases():
  assert utterance_payload("save locally")["intent"] == "save_map"
  assert utterance_payload("publish map")["intent"] == "send_map"
  assert utterance_payload("upload map")["intent"] == "send_map"
  assert utterance_payload("download map")["intent"] == "recall_map"
  assert utterance_payload("delete map")["intent"] == "clear_map"
  assert utterance_payload("link to scene")["intent"] == "link_scene"
  assert utterance_payload("build model")["intent"] == "process_scan"
  assert utterance_payload("reconstruct map")["intent"] == "process_scan"
  assert utterance_payload("genai scene")["intent"] == ""
  assert utterance_payload("open view")["intent"] == ""

  _, log = _play([
    "save map",
    "send map",
    "recall map",
    "clear map",
    "link scene",
  ])
  assert log[0]["calls"] == [{"method": "saveMap", "args": []}]
  assert log[1]["calls"] == [{"method": "publishScene", "args": []}]
  assert log[2]["calls"] == [{"method": "recallMap", "args": []}]
  assert log[3]["calls"] == []
  assert log[3]["ui"]["click"] == "btn-clear"
  assert log[4]["calls"] == [{"method": "linkScene", "args": []}]


def test_process_scan_only_when_button_is_shown():
  _, hidden = _play(["process scan"], processScanAvailable=False)
  assert hidden[0]["calls"] == []
  _, shown = _play(["process scan"], processScanAvailable=True)
  assert shown[0]["calls"] == [{"method": "processScan", "args": []}]


def test_busy_blocks_map_data_but_not_camera():
  _, log = _play(["save map", "show camera", "detection on"], busy=True)
  assert log[0]["skip"] == "busy"
  assert log[0]["calls"] == []
  assert log[1]["skip"] is None
  assert log[1]["state"]["cameraVisible"] is True
  assert log[2]["skip"] is None
  assert log[2]["calls"] == [{"method": "setDetectionEnabled", "args": [True]}]


def test_confirm_dialog_blocks_map_data_except_cancel():
  _, log = _play(["clear map", "cancel"], confirmOpen=True)
  assert log[0]["skip"] == "confirm"
  assert log[0]["ui"] == {}
  assert log[1]["skip"] is None
  assert log[1]["unhandled"] is True


def _rail_eval(script):
  _engine()
  engine = QJSEngine()
  setup = """
    const elements = {};
    const document = {
      getElementById(id) {
        if (!elements[id]) {
          const classes = new Set(["hidden"]);
          elements[id] = {
            textContent: "", hidden: false, listeners: {},
            classList: {
              add(name) { classes.add(name); },
              remove(name) { classes.delete(name); },
              contains(name) { return classes.has(name); },
              toggle(name, enabled) {
                if (enabled) classes.add(name); else classes.delete(name);
              }
            },
            addEventListener(event, callback) { this.listeners[event] = callback; },
            click() { if (this.listeners.click) this.listeners.click(); }
          };
        }
        return elements[id];
      },
      querySelectorAll() { return []; }
    };
    const transfers = [];
  """
  rail = _ROOT / "web" / "static" / "js" / "rail-ui.js"
  source = (
    rail.read_text(encoding="utf-8")
    .replace("export function", "function")
    .replace("{ ...S2_LAYER_ALWAYS_ON }", "Object.assign({}, S2_LAYER_ALWAYS_ON)")
  )
  result = engine.evaluate(setup + source + "\ninitRailUi();\n" + script)
  assert not result.isError(), result.toString()
  return json.loads(result.toString())


def test_transfer_prompt_cancel_does_not_transfer():
  result = _rail_eval("""
    showConfirm({
      title: "Scene already has a mesh", message: "Choose a transfer",
      confirmLabel: "Upload this Mesh", secondaryLabel: "Download Existing Mesh",
      onConfirm: () => transfers.push("upload"),
      onSecondary: () => transfers.push("download")
    });
    document.getElementById("confirm-cancel").click();
    JSON.stringify({
      transfers,
      label: document.getElementById("confirm-cancel").textContent,
      closed: document.getElementById("panel-confirm").classList.contains("hidden")
    });
  """)
  assert result == {"transfers": [], "label": "Cancel", "closed": True}


def test_transfer_prompt_download_is_a_separate_action():
  result = _rail_eval("""
    showConfirm({
      title: "Scene already has a mesh", message: "Choose a transfer",
      secondaryLabel: "Download Existing Mesh",
      onConfirm: () => transfers.push("upload"),
      onSecondary: () => transfers.push("download")
    });
    const download = document.getElementById("confirm-secondary");
    const offered = !download.hidden && download.textContent === "Download Existing Mesh";
    download.click();
    JSON.stringify({transfers, offered});
  """)
  assert result == {"transfers": ["download"], "offered": True}


def test_regular_confirmation_resets_transfer_choice():
  result = _rail_eval("""
    showConfirm({
      title: "Transfer", message: "Choose", secondaryLabel: "Download",
      onSecondary: () => transfers.push("download")
    });
    hideConfirm();
    showConfirm({title: "Clear map", message: "Confirm", onConfirm: () => transfers.push("clear")});
    const hidden = document.getElementById("confirm-secondary").hidden;
    document.getElementById("confirm-secondary").click();
    JSON.stringify({transfers, hidden});
  """)
  assert result == {"transfers": [], "hidden": True}


def _transfer_action(action, *, plan=None):
  source = (_ROOT / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")
  start = source.index('document.getElementById("btn-create-scene").addEventListener')
  end = source.index('document.getElementById("btn-reconstruct")', start)
  handlers = source[start:end].replace("async () =>", "() =>").replace("await plan", "plan")
  bindings = """
    const showRailConfirm = showConfirm;
    const plan = %s;
    const backend = {
      getSceneMapPlan: plan === null ? undefined : () => plan,
      publishSceneWithOptions: () => transfers.push("upload"),
      publishScene: () => transfers.push("legacy-upload"),
      pullSceneGlb: () => transfers.push("mesh-download"),
      recallMap: () => transfers.push("map-download")
    };
  """ % json.dumps(plan)
  return _rail_eval(bindings + handlers + action)


def test_existing_scene_upload_chooser_cancel_does_not_transfer():
  result = _transfer_action("""
    document.getElementById("btn-create-scene").click();
    document.getElementById("confirm-cancel").click();
    JSON.stringify(transfers);
  """, plan={"ok": True, "has_map": True})
  assert result == []


def test_existing_scene_download_choice_only_downloads_mesh():
  result = _transfer_action("""
    document.getElementById("btn-create-scene").click();
    document.getElementById("confirm-secondary").click();
    JSON.stringify(transfers);
  """, plan={"ok": True, "has_map": True})
  assert result == ["mesh-download"]


def test_existing_scene_upload_choice_only_uploads():
  result = _transfer_action("""
    document.getElementById("btn-create-scene").click();
    document.getElementById("confirm-ok").click();
    JSON.stringify(transfers);
  """, plan={"ok": True, "has_map": True})
  assert result == ["upload"]


def test_upload_requires_confirmation_without_a_shared_mesh_or_plan_api():
  for plan in (None, {"ok": True, "has_map": False}, {"ok": False}):
    result = _transfer_action("""
      document.getElementById("btn-create-scene").click();
      const before = transfers.slice();
      document.getElementById("confirm-cancel").click();
      JSON.stringify({before, after: transfers});
    """, plan=plan)
    assert result == {"before": [], "after": []}


def test_full_map_download_can_be_canceled_or_confirmed():
  result = _transfer_action("""
    document.getElementById("btn-s2-recall").click();
    document.getElementById("confirm-cancel").click();
    const canceled = transfers.slice();
    document.getElementById("btn-s2-recall").click();
    document.getElementById("confirm-ok").click();
    JSON.stringify({canceled, confirmed: transfers});
  """)
  assert result == {"canceled": [], "confirmed": ["map-download"]}


def test_duplicate_dispatch_stamp_is_time_windowed():
  is_dup = _eval(
    "JSON.stringify(["
    "isDuplicateDispatchStamp('Start mapping.|start_mapping', 0, 'Start mapping.|start_mapping', 100),"
    "isDuplicateDispatchStamp('Start mapping.|start_mapping', 0, 'Start mapping.|start_mapping', 900),"
    "isDuplicateDispatchStamp('Start mapping.|start_mapping', 0, 'you|', 100)"
    "])"
  )
  assert is_dup == [True, False, False]
