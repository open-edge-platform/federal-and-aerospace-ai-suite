// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

"use strict";

/** @typedef {"more"|"s2"|"log"} PanelName */

/** Manager overlays are always shown when linked — no per-layer UI toggles. */
const S2_LAYER_ALWAYS_ON = {
  trackedObjects: true,
  cameras: true,
  sensors: true,
  regions: true,
  tripwires: true,
};

let _openPanel = null;
let _confirmCallback = null;
let _confirmCancelCallback = null;
let _confirmSecondaryCallback = null;

const _els = {
  sidePanel: null,
  scrim: null,
  busy: null,
  pages: {},
  railToggles: {},
};

function _page(name) {
  return _els.pages[name] || null;
}

export function getOpenPanel() {
  return _openPanel;
}

export function isPanelOpen(name) {
  return _openPanel === name;
}

export function closePanel() {
  if (!_openPanel) return;
  const prev = _openPanel;
  _openPanel = null;
  _els.sidePanel?.classList.add("hidden");
  _els.sidePanel?.classList.remove("side-panel--log");
  _els.scrim?.classList.add("hidden");
  for (const page of Object.values(_els.pages)) {
    page?.classList.add("hidden");
  }
  for (const btn of Object.values(_els.railToggles)) {
    btn?.classList.toggle("active", false);
    btn?.removeAttribute("aria-expanded");
  }
  hideConfirm();
  if (prev === "log") {
    document.getElementById("btn-log")?.classList.remove("active");
  }
}

export function openPanel(name) {
  if (_openPanel === name) {
    closePanel();
    return;
  }
  ensurePanel(name);
}

export function ensurePanel(name) {
  // Skip unknown panels (e.g. legacy "s2" / "more") so we don't open an empty pane.
  if (!_page(name) && name !== "confirm") {
    console.warn("ensurePanel: unknown panel", name);
    return;
  }
  hideConfirm();
  _openPanel = name;
  _els.sidePanel?.classList.remove("hidden");
  _els.sidePanel?.classList.toggle("side-panel--log", name === "log");
  _els.scrim?.classList.remove("hidden");
  for (const [key, page] of Object.entries(_els.pages)) {
    page?.classList.toggle("hidden", key !== name);
  }
  for (const [panel, btn] of Object.entries(_els.railToggles)) {
    const on = panel === name;
    btn?.classList.toggle("active", on);
    btn?.setAttribute("aria-expanded", on ? "true" : "false");
  }
  if (name === "log") {
    const logBody = document.getElementById("log-panel");
    if (logBody) logBody.scrollTop = logBody.scrollHeight;
    document.getElementById("btn-log")?.classList.add("active");
    document.getElementById("btn-log")?.classList.remove("has-errors");
  }
}

export function togglePanel(name) {
  if (_openPanel === name) closePanel();
  else openPanel(name);
}

export function showConfirm({
  title,
  message,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  secondaryLabel = "",
  destructive = false,
  onConfirm,
  onCancel,
  onSecondary,
}) {
  _confirmCallback = onConfirm;
  _confirmCancelCallback = onCancel || null;
  _confirmSecondaryCallback = onSecondary || null;
  const page = _page("confirm");
  if (!page) return;
  for (const p of Object.values(_els.pages)) {
    if (p && p !== page) p.classList.add("hidden");
  }
  page.classList.remove("hidden");
  _els.sidePanel?.classList.remove("hidden");
  _els.scrim?.classList.remove("hidden");

  const titleEl = document.getElementById("confirm-title");
  const msgEl = document.getElementById("confirm-message");
  const okBtn = document.getElementById("confirm-ok");
  if (titleEl) titleEl.textContent = title;
  if (msgEl) msgEl.textContent = message;
  if (okBtn) {
    okBtn.textContent = confirmLabel;
    okBtn.classList.toggle("panel-action--danger", destructive);
  }
  const cancelBtn = document.getElementById("confirm-cancel");
  if (cancelBtn) cancelBtn.textContent = cancelLabel;
  const secondaryBtn = document.getElementById("confirm-secondary");
  if (secondaryBtn) {
    secondaryBtn.textContent = secondaryLabel;
    secondaryBtn.hidden = !secondaryLabel || !_confirmSecondaryCallback;
  }
}

export function hideConfirm() {
  _confirmCallback = null;
  _confirmCancelCallback = null;
  _confirmSecondaryCallback = null;
  _page("confirm")?.classList.add("hidden");
  if (_openPanel && _openPanel !== "confirm") {
    _page(_openPanel)?.classList.remove("hidden");
  } else if (!_openPanel) {
    _els.sidePanel?.classList.add("hidden");
    _els.scrim?.classList.add("hidden");
  }
}

export function loadS2LayerUi() {
  return { ...S2_LAYER_ALWAYS_ON };
}

export function getS2LayerState() {
  return { ...S2_LAYER_ALWAYS_ON };
}

export function setS2ConnectionState({
  linked = false,
  sceneName = "",
  sceneUid = "",
  published = false,
  restAlive = false,
  mqttAlive = false,
  mqttExpected = true,
} = {}) {
  const dot = document.getElementById("s2-conn-dot");
  const label = document.getElementById("s2-conn-label");
  const hint = document.getElementById("s2-conn-hint");
  const linkedNow = !!linked;
  const reachableNow = linkedNow && (!!restAlive || !!mqttAlive);
  if (dot) {
    dot.classList.toggle("s2-conn-dot--live", reachableNow);
    dot.classList.toggle("s2-conn-dot--off", !reachableNow);
  }
  if (label) {
    if (linkedNow && sceneName) label.textContent = `Linked: ${sceneName}`;
    else if (linkedNow && sceneUid) label.textContent = `Linked: ${sceneUid.slice(0, 8)}...`;
    else if (linkedNow) label.textContent = "Linked";
    else label.textContent = "Offline";
  }
  if (hint) {
    if (!linkedNow) {
      hint.textContent = "Not linked — use Link to Scenescape to enable snapshots";
    } else if (!restAlive && !mqttAlive) {
      hint.textContent = "Linked but unreachable";
    } else if (mqttExpected && !mqttAlive) {
      hint.textContent = "Linked · MQTT disconnected";
    } else if (published) {
      hint.textContent = "Linked · publishing";
    } else {
      hint.textContent = "Linked · overlays on";
    }
  }
  const s2Btn = document.getElementById("btn-rail-s2");
  s2Btn?.classList.toggle("rail-btn--badge", linkedNow && !reachableNow);
}

/**
 * @param {object} [handlers]
 * @param {() => void} [handlers.onS2LayerChange]
 */
export function initRailUi(handlers = {}) {
  _els.sidePanel = document.getElementById("side-panel");
  _els.scrim = document.getElementById("panel-scrim");
  _els.busy = document.getElementById("busy-overlay");
  _els.pages = {
    log: document.getElementById("panel-log"),
    confirm: document.getElementById("panel-confirm"),
  };
  _els.railToggles = {};

  for (const btn of Object.values(_els.railToggles)) {
    btn?.addEventListener("click", () => {
      const panel = btn.dataset.panel;
      if (panel) togglePanel(/** @type {PanelName} */ (panel));
    });
  }

  document.getElementById("btn-log")?.addEventListener("click", () => {
    togglePanel("log");
  });

  for (const back of document.querySelectorAll("[data-panel-back]")) {
    back.addEventListener("click", () => closePanel());
  }

  _els.scrim?.addEventListener("click", () => closePanel());

  document.getElementById("confirm-cancel")?.addEventListener("click", () => {
    const cb = _confirmCancelCallback;
    hideConfirm();
    if (_openPanel) _page(_openPanel)?.classList.remove("hidden");
    else closePanel();
    if (cb) cb();
  });

  document.getElementById("confirm-ok")?.addEventListener("click", () => {
    const cb = _confirmCallback;
    hideConfirm();
    if (_openPanel) _page(_openPanel)?.classList.remove("hidden");
    if (cb) cb();
  });

  document.getElementById("confirm-secondary")?.addEventListener("click", () => {
    const callback = _confirmSecondaryCallback;
    hideConfirm();
    if (_openPanel) _page(_openPanel)?.classList.remove("hidden");
    if (callback) callback();
  });

  loadS2LayerUi();
  handlers.onS2LayerChange?.(getS2LayerState());
  setS2ConnectionState({ linked: false });
}

export function setBusyOverlay(active, message) {
  const overlay = _els.busy;
  if (!overlay) return;
  overlay.classList.toggle("hidden", !active);
  const msgEl = document.getElementById("busy-message");
  if (msgEl && message) msgEl.textContent = message;
}
