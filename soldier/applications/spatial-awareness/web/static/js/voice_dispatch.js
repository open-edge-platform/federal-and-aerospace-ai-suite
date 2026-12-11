// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

"use strict";

const VOICE_TO_SLAM = {
  start_localization: { type: "start", mapping: false },
  start_mapping: { type: "start", mapping: true },
  stop_localization: { type: "stop" },
  stop_mapping: { type: "stop_mapping" },
};

const VOICE_BUSY_BLOCKED = new Set([
  "start_localization",
  "stop_localization",
  "start_mapping",
  "stop_mapping",
  "save_map",
  "send_map",
  "recall_map",
  "clear_map",
  "process_scan",
]);

/** Drop QWebChannel + runJavaScript double-fires, not later repeats of the same phrase. */
export const VOICE_DEDUP_MS = 800;

export function isDuplicateDispatchStamp(prevStamp, prevAt, stamp, now, windowMs) {
  const window = Number.isFinite(windowMs) ? windowMs : VOICE_DEDUP_MS;
  return !!(stamp && stamp === prevStamp && now - prevAt < window);
}

function _cloneSlam(state) {
  return {
    slamRunning: !!state?.slamRunning,
    mappingEnabled: !!state?.mappingEnabled,
  };
}

function _cloneVoice(state) {
  return {
    slamRunning: !!state?.slamRunning,
    mappingEnabled: !!state?.mappingEnabled,
    cameraVisible: !!state?.cameraVisible,
    detectionEnabled: !!state?.detectionEnabled,
    confirmOpen: !!state?.confirmOpen,
    busy: !!state?.busy,
    processScanAvailable: !!state?.processScanAvailable,
  };
}

/**
 * Reduce a SLAM session command to the next UI/backend actions.
 *
 * Start is optimistic: JS marks SLAM running and swaps ▶ for ■ before
 * slamStateChanged arrives, so stop mapping/localization can run immediately.
 * ``stop_mapping`` saves the live map then stops SLAM; it does not localize.
 *
 * @param {{slamRunning?: boolean, mappingEnabled?: boolean}} state
 * @param {{type: string, mapping?: boolean, enabled?: boolean}} command
 */
/**
 * A scene can be localized only when it has a saved scan.
 * Live preview points and the legacy global rtabmap.db do not count.
 */
export function hasLocalizableMap(flags) {
  return !!(flags && (flags.hasSavedMap || flags.hasUsableRtabDb));
}

/**
 * Idle MAP toggle. No scan → mapping stays on. A new scan → localization
 * until the user toggles MAP. A later toggle is kept.
 */
export function idleMappingMode(flags, mappingEnabled, pinned) {
  if (!hasLocalizableMap(flags)) {
    return { mappingEnabled: true, pinned: false };
  }
  if (!pinned) {
    return { mappingEnabled: false, pinned: true };
  }
  return { mappingEnabled: !!mappingEnabled, pinned: true };
}

export function applySlamCommand(state, command) {
  const next = _cloneSlam(state);
  const calls = [];
  const ui = {};
  const type = command?.type;

  if (type === "start") {
    next.mappingEnabled = !!command.mapping;
    if (next.slamRunning) {
      ui.status = next.mappingEnabled ? "SLAM: mapping…" : "SLAM: locating…";
      calls.push({ method: "setMappingMode", args: [next.mappingEnabled] });
      return { state: next, calls, ui };
    }
    next.slamRunning = true;
    ui.resetReloc = true;
    ui.status = next.mappingEnabled ? "SLAM: starting map…" : "SLAM: starting…";
    ui.slamSymbol = "■";
    ui.slamActive = true;
    ui.slamTitle = "Stop SLAM";
    calls.push({ method: "startSlam", args: [next.mappingEnabled] });
    return { state: next, calls, ui };
  }

  if (type === "stop") {
    ui.slamTitle = "Stopping…";
    calls.push({ method: "stopSlam", args: [] });
    return { state: next, calls, ui };
  }

  if (type === "stop_mapping") {
    next.mappingEnabled = false;
    if (next.slamRunning) {
      ui.status = "Saving map…";
      ui.slamTitle = "Stopping…";
      calls.push({ method: "stopMapping", args: [] });
    }
    return { state: next, calls, ui };
  }

  if (type === "set_mapping") {
    next.mappingEnabled = !!command.enabled;
    if (next.slamRunning) {
      ui.status = next.mappingEnabled ? "SLAM: mapping…" : "SLAM: locating…";
      calls.push({ method: "setMappingMode", args: [next.mappingEnabled] });
    }
    return { state: next, calls, ui };
  }

  return { state: next, calls, ui };
}

export function applySlamVoiceIntent(state, intent) {
  const command = VOICE_TO_SLAM[intent];
  if (!command) {
    return { state: _cloneSlam(state), calls: [], ui: {} };
  }
  return applySlamCommand(state, command);
}

export function playSlamVoiceIntents(intents, initialState) {
  let state = _cloneSlam(initialState);
  const log = [];
  for (const intent of intents) {
    const result = applySlamVoiceIntent(state, intent);
    state = result.state;
    log.push({
      intent,
      state: result.state,
      calls: result.calls,
      ui: result.ui,
    });
  }
  return log;
}

/**
 * Reduce a voice intent (camera, detection, map data, SLAM) to backend/UI actions.
 * Unrecognized or panel/overlay intents return ``unhandled: true``.
 */
export function applyVoiceDispatch(state, intent) {
  const next = _cloneVoice(state);
  if (
    next.confirmOpen &&
    intent !== "confirm" &&
    intent !== "cancel" &&
    intent !== "stop_listening"
  ) {
    return { skip: "confirm", unhandled: false, slamCommand: null, state: next, calls: [], ui: {} };
  }
  if (next.busy && VOICE_BUSY_BLOCKED.has(intent)) {
    return { skip: "busy", unhandled: false, slamCommand: null, state: next, calls: [], ui: {} };
  }

  const slamCommand = VOICE_TO_SLAM[intent];
  if (slamCommand) {
    const slam = applySlamCommand(next, slamCommand);
    return {
      skip: null,
      unhandled: false,
      slamCommand,
      state: Object.assign(next, slam.state),
      calls: slam.calls,
      ui: slam.ui,
    };
  }

  const calls = [];
  const ui = {};

  switch (intent) {
    case "show_camera":
      next.cameraVisible = true;
      ui.cameraVisible = true;
      ui.camActive = true;
      break;
    case "hide_camera":
      next.cameraVisible = false;
      ui.cameraVisible = false;
      ui.camActive = false;
      break;
    case "detection_on":
      next.detectionEnabled = true;
      ui.detectionEnabled = true;
      ui.detectActive = true;
      calls.push({ method: "setDetectionEnabled", args: [true] });
      break;
    case "detection_off":
      next.detectionEnabled = false;
      ui.detectionEnabled = false;
      ui.detectActive = false;
      calls.push({ method: "setDetectionEnabled", args: [false] });
      break;
    case "save_map":
      calls.push({ method: "saveMap", args: [] });
      break;
    case "send_map":
      calls.push({ method: "publishScene", args: [] });
      break;
    case "recall_map":
      calls.push({ method: "recallMap", args: [] });
      break;
    case "clear_map":
      ui.click = "btn-clear";
      break;
    case "link_scene":
      calls.push({ method: "linkScene", args: [] });
      break;
    case "process_scan":
      if (next.processScanAvailable) {
        calls.push({ method: "processScan", args: [] });
      }
      break;
    default:
      return { skip: null, unhandled: true, slamCommand: null, state: next, calls: [], ui: {} };
  }

  return { skip: null, unhandled: false, slamCommand: null, state: next, calls, ui };
}

export function playVoiceIntents(intents, initialState) {
  let state = _cloneVoice(initialState);
  const log = [];
  for (const intent of intents) {
    const result = applyVoiceDispatch(state, intent);
    state = result.state;
    log.push({
      intent,
      skip: result.skip,
      unhandled: result.unhandled,
      state: result.state,
      calls: result.calls,
      ui: result.ui,
    });
  }
  return log;
}
