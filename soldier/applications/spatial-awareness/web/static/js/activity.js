// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

"use strict";

/**
 * Bottom-left ephemeral notices (iOS ActivityCenter parity).
 * Tones: info | success | warning | error
 */

const _MAX_NOTICES = 3;
const _FADE_MS = {
  info: 4500,
  success: 4500,
  warning: 6000,
  error: 8000,
};

let _host = null;
let _notices = []; // { id, text, tone, timer }
let _seq = 0;
let _lastText = "";

function _ensureHost() {
  if (_host) return _host;
  _host = document.getElementById("activity-toasts");
  if (!_host) {
    _host = document.createElement("div");
    _host.id = "activity-toasts";
    _host.className = "activity-toasts";
    _host.setAttribute("aria-live", "polite");
    document.body.appendChild(_host);
  }
  return _host;
}

function _toneMs(tone) {
  return _FADE_MS[tone] || _FADE_MS.info;
}

function _remove(id) {
  const idx = _notices.findIndex((n) => n.id === id);
  if (idx < 0) return;
  const [n] = _notices.splice(idx, 1);
  if (n.timer) clearTimeout(n.timer);
  n.el?.classList.add("activity-toast--out");
  const el = n.el;
  setTimeout(() => el?.remove(), 450);
  if (_notices.length === 0) _lastText = "";
}

function note(text, tone = "info") {
  const trimmed = String(text || "").trim();
  if (!trimmed) return;
  if (trimmed === _lastText) return;
  _lastText = trimmed;

  const host = _ensureHost();
  const id = ++_seq;
  const el = document.createElement("div");
  el.className = `activity-toast activity-toast--${tone}`;
  el.innerHTML =
    `<span class="activity-toast-bar" aria-hidden="true"></span>` +
    `<span class="activity-toast-text"></span>`;
  el.querySelector(".activity-toast-text").textContent = trimmed;
  host.appendChild(el);

  while (_notices.length >= _MAX_NOTICES) {
    _remove(_notices[0].id);
  }

  const entry = {
    id,
    text: trimmed,
    tone,
    el,
    timer: setTimeout(() => _remove(id), _toneMs(tone)),
  };
  _notices.push(entry);
}

function clear() {
  for (const n of [..._notices]) _remove(n.id);
  _lastText = "";
}

export { note, clear };
