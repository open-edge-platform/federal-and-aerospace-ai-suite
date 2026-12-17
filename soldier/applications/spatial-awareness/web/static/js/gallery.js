// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

"use strict";

let _backend = null;
let _editingId = "";
let _onEnteredSession = null;
let _pairingBusy = false;
let _qrPreviewOn = false;

const SESSION_FLAG = "handheld-session-open";
const QR_PREVIEW_URL = "/stream?topic=/camera/camera/color/image_raw&type=mjpeg";

function _els() {
  return {
    gallery: document.getElementById("gallery"),
    form: document.getElementById("gallery-form"),
    deviceForm: document.getElementById("device-form"),
    grid: document.getElementById("gallery-grid"),
    formTitle: document.getElementById("gallery-form-title"),
    formError: document.getElementById("gallery-form-error"),
    formDelete: document.getElementById("btn-gallery-form-delete"),
    name: document.getElementById("gf-name"),
    url: document.getElementById("gf-url"),
    user: document.getElementById("gf-user"),
    pass: document.getElementById("gf-pass"),
    skipTls: document.getElementById("gf-skip-tls"),
    uid: document.getElementById("gf-uid"),
    prompt: document.getElementById("gf-prompt"),
    pairingKey: document.getElementById("gf-pairing-key"),
    qrPreview: document.getElementById("gf-qr-preview"),
    deviceError: document.getElementById("device-form-error"),
    camera: document.getElementById("df-camera"),
    tagSize: document.getElementById("df-tag-size"),
    rosPort: document.getElementById("df-ros-port"),
    maxDepth: document.getElementById("df-max-depth"),
    levelFloor: document.getElementById("df-level-floor"),
    snapField: document.getElementById("df-snap-field"),
    floorSnap: document.getElementById("df-floor-snap"),
  };
}

/**
 * QWebChannel slots return a Promise (or accept a callback). Treat either
 * as async so we actually observe { ok: ... } instead of the Promise itself.
 */
async function _invoke(method, ...args) {
  if (typeof method !== "function") return undefined;
  const ret = method(...args);
  if (ret != null && typeof ret.then === "function") {
    return ret;
  }
  return ret;
}

/** Keep focus inside text fields so the OSK does not dismiss on first key. */
function _bindOskFriendlyInputs(root) {
  if (!root || root.dataset.oskBound) return;
  root.dataset.oskBound = "1";
  root.addEventListener(
    "touchstart",
    (ev) => {
      const t = ev.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA")) {
        // Don't let the gesture fall through to canvases / gallery underlays.
        ev.stopPropagation();
      }
    },
    { passive: true },
  );
  root.addEventListener("mousedown", (ev) => {
    const t = ev.target;
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA")) {
      ev.stopPropagation();
    }
  });
  for (const input of root.querySelectorAll("input, textarea")) {
    input.addEventListener("focus", () => {
      // Re-assert focus after Qt/WebEngine layout churn when the OSK opens.
      requestAnimationFrame(() => {
        if (document.activeElement !== input) {
          try {
            input.focus({ preventScroll: true });
          } catch {
            input.focus();
          }
        }
      });
    });
    input.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        const fields = [...root.querySelectorAll("input:not([type=checkbox]):not([type=hidden])")];
        const idx = fields.indexOf(ev.target);
        if (idx >= 0 && idx < fields.length - 1) {
          fields[idx + 1].focus();
        } else {
          ev.target.blur();
        }
      }
    });
  }
}

function _restoreFullscreenAfterOsk() {
  try {
    _backend?.restoreFullscreenAfterOsk?.();
  } catch {
    /* ignore */
  }
}

function showGallery() {
  const { gallery, form, deviceForm } = _els();
  form?.classList.add("hidden");
  deviceForm?.classList.add("hidden");
  gallery?.classList.remove("hidden");
  document.body.classList.add("gallery-open");
  window.dispatchEvent(new Event("galleryvisibilitychanged"));
  _restoreFullscreenAfterOsk();
  refreshGallery();
}

function hideGallery() {
  const { gallery, form, deviceForm } = _els();
  gallery?.classList.add("hidden");
  form?.classList.add("hidden");
  deviceForm?.classList.add("hidden");
  document.body.classList.remove("gallery-open");
  window.dispatchEvent(new Event("galleryvisibilitychanged"));
  _restoreFullscreenAfterOsk();
}

function isGalleryOpen() {
  const { gallery } = _els();
  return !!(gallery && !gallery.classList.contains("hidden"));
}

async function refreshGallery() {
  const { grid } = _els();
  if (!grid) return;
  grid.innerHTML = "";
  let scenes = [];
  try {
    const raw = await _invoke(_backend?.listScenes?.bind(_backend));
    scenes = Array.isArray(raw) ? raw : [];
  } catch (e) {
    console.warn("listScenes failed", e);
  }
  if (!scenes.length) {
    const empty = document.createElement("p");
    empty.className = "gallery-card-meta";
    empty.textContent = "No scenes yet — tap Add Scene.";
    grid.appendChild(empty);
    return;
  }
  for (const scene of scenes) {
    const card = document.createElement("article");
    card.className = "gallery-card";
    card.dataset.sceneId = scene.id;
    card.setAttribute("role", "button");
    card.tabIndex = 0;

    const thumb = document.createElement("div");
    thumb.className = "gallery-card-thumb";
    if (scene.thumbnail) {
      thumb.classList.add("has-photo");
      thumb.style.backgroundImage = `url(${scene.thumbnail}?t=${Date.now()})`;
    } else {
      const mark = document.createElement("div");
      mark.className = "gallery-card-mark";
      mark.innerHTML = `<svg viewBox="0 0 64 64" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M32 10 L52 20 V44 L32 54 L12 44 V20 Z M12 20 L32 30 L52 20 M32 30 V54"/><path d="M32 10 V34 M12 44 L32 34 L52 44" stroke-dasharray="2.4 2.4"/></svg>`;
      thumb.appendChild(mark);
    }

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "gallery-card-edit";
    editBtn.title = `Edit ${scene.scene_name || "scene"}`;
    editBtn.setAttribute("aria-label", editBtn.title);
    editBtn.textContent = "✎";
    editBtn.addEventListener("click", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      void editScene(scene.id, scene);
    });
    thumb.appendChild(editBtn);

    const body = document.createElement("div");
    body.className = "gallery-card-body";
    const name = document.createElement("div");
    name.className = "gallery-card-name";
    name.textContent = scene.scene_name || "Untitled";
    const meta = document.createElement("div");
    meta.className = "gallery-card-meta";
    meta.textContent = scene.scene_uid
      ? `UID ${String(scene.scene_uid).slice(0, 8)}…`
      : scene.url || "Not linked";
    body.appendChild(name);
    body.appendChild(meta);

    card.appendChild(thumb);
    card.appendChild(body);
    const open = () => {
      void openScene(scene.id);
    };
    card.addEventListener("click", open);
    card.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        open();
      }
    });
    grid.appendChild(card);
  }
}

async function editScene(sceneId, fallback) {
  let full = fallback || { id: sceneId };
  try {
    const res = await _invoke(_backend?.getScene?.bind(_backend), sceneId);
    if (res?.ok && res.scene) full = res.scene;
  } catch (e) {
    console.warn("getScene failed", e);
  }
  openEditForm(full);
}

function _startQrPreview() {
  const els = _els();
  if (els.qrPreview && !_qrPreviewOn) {
    els.qrPreview.src = `${QR_PREVIEW_URL}&_=${Date.now()}`;
    _qrPreviewOn = true;
  }
  try {
    _backend?.startPairingScan?.();
  } catch (e) {
    console.warn("startPairingScan failed", e);
  }
}

function _stopQrPreview() {
  const els = _els();
  if (els.qrPreview) {
    els.qrPreview.removeAttribute("src");
    els.qrPreview.src = "";
  }
  _qrPreviewOn = false;
  try {
    _backend?.stopPairingScan?.();
  } catch {
    /* ignore */
  }
}

function _parsePairingUri(raw) {
  const trimmed = String(raw || "").trim();
  if (!trimmed.toLowerCase().startsWith("s2:")) return null;
  const q = trimmed.indexOf("?");
  if (q < 0) return null;
  const params = new URLSearchParams(trimmed.slice(q + 1));
  const host = (params.get("u") || "").trim();
  const username = (params.get("a") || "").trim();
  const key = (params.get("s") || "").trim().toLowerCase();
  const sceneName = (params.get("n") || "").trim();
  if (!host || !username || key.length < 8 || !sceneName) return null;
  const managerUrl = host.includes("://") ? host : `https://${host}`;
  return {
    host,
    username,
    key,
    sceneName,
    managerUrl,
  };
}

async function _handlePairingUri(uri) {
  if (_pairingBusy) return;
  const pairing = _parsePairingUri(uri);
  const els = _els();
  if (!pairing) {
    _setFormError("That QR code is not a Scenescape scene code");
    return;
  }
  if (els.url) els.url.value = pairing.managerUrl;
  if (els.user) els.user.value = pairing.username;
  if (els.pairingKey) els.pairingKey.value = pairing.key;
  if (els.name) els.name.value = pairing.sceneName;
  const password = els.pass?.value || "";
  if (!password) {
    // Scan can happen before password — keep the QR fields and wait for Save.
    _setFormError("QR scanned — enter the manager password and tap Save", { info: true });
    setTimeout(() => els.pass?.focus(), 50);
    return;
  }
  _setFormError("");
  await _completePairing({
    id: _editingId || undefined,
    url: pairing.managerUrl,
    username: pairing.username,
    password,
    skip_tls: !!els.skipTls?.checked,
    scene_name: pairing.sceneName,
    pairing_key: pairing.key,
    detection_prompt: (els.prompt?.value || "").trim() || "person, chair",
  });
}

function _setFormError(message, { info = false } = {}) {
  const els = _els();
  if (!els.formError) return;
  els.formError.classList.toggle("gallery-error--info", !!info && !!message);
  if (message) {
    els.formError.hidden = false;
    els.formError.textContent = message;
  } else {
    els.formError.hidden = true;
    els.formError.textContent = "";
  }
}

function _formErrorFromResult(result) {
  if (result?.auth_failed) return "Incorrect password";
  const err = String(result?.error || "");
  if (/incorrect password|not authenticated|http 401|http 403|unauthorized/i.test(err)) {
    return "Incorrect password";
  }
  return err || "Save failed";
}

async function _completePairing(payload) {
  if (_pairingBusy) return false;
  _pairingBusy = true;
  try {
    const result = await _openFromPairing(payload);
    if (!result?.ok) {
      _setFormError(_formErrorFromResult(result));
      return false;
    }
    _stopQrPreview();
    closeForm();
    const sceneId = result.scene?.id;
    if (sceneId) {
      await openScene(sceneId);
    } else {
      await refreshGallery();
    }
    return true;
  } finally {
    _pairingBusy = false;
  }
}

function _backendAsync(methodName, payload) {
  const fn = _backend?.[methodName];
  if (typeof fn !== "function") {
    return Promise.resolve({ ok: false, error: `${methodName} not available` });
  }
  return new Promise((resolve) => {
    const prev = window.__onPairingFinished;
    window.__onPairingFinished = (result) => {
      window.__onPairingFinished = prev || null;
      resolve(result || { ok: false, error: "Request failed" });
    };
    try {
      fn.call(_backend, payload);
    } catch (e) {
      window.__onPairingFinished = prev || null;
      resolve({ ok: false, error: String(e) });
    }
  });
}

function _openFromPairing(payload) {
  return _backendAsync("openFromPairing", payload);
}

function _verifyManagerLogin(payload) {
  return _backendAsync("verifyManagerLogin", payload);
}

function openEditForm(scene) {
  try {
    _backend?.ensureOskVisible?.();
  } catch {
    /* ignore */
  }
  const els = _els();
  els.deviceForm?.classList.add("hidden");
  _editingId = scene?.id || "";
  if (els.formTitle) {
    els.formTitle.textContent = _editingId ? "Edit Scene" : "Add Scene";
  }
  _setFormError("");
  if (els.formDelete) {
    els.formDelete.classList.toggle("hidden", !_editingId);
  }
  if (els.name) els.name.value = scene?.scene_name || "";
  if (els.url) els.url.value = scene?.url || "";
  if (els.user) els.user.value = scene?.username || "";
  if (els.pass) els.pass.value = scene?.password || "";
  if (els.skipTls) els.skipTls.checked = scene?.skip_tls !== false;
  if (els.uid) els.uid.value = scene?.scene_uid || "";
  if (els.prompt) els.prompt.value = scene?.detection_prompt || "person, chair";
  if (els.pairingKey) els.pairingKey.value = scene?.pairing_key || "";
  els.form?.classList.remove("hidden");
  _bindOskFriendlyInputs(els.form);
  _startQrPreview();
  // Editing or QR-prefilled: the password is what's left to type; otherwise start at the top.
  setTimeout(() => (_editingId || els.url?.value ? els.pass : els.url)?.focus(), 50);
}

function openAddForm() {
  openEditForm(null);
}

function closeForm() {
  const els = _els();
  _stopQrPreview();
  els.form?.classList.add("hidden");
  els.formDelete?.classList.add("hidden");
  _editingId = "";
  if (els.pairingKey) els.pairingKey.value = "";
  _restoreFullscreenAfterOsk();
}

async function deleteCurrentScene() {
  const els = _els();
  if (!_editingId || !_backend?.deleteScene) return;
  const name = (els.name?.value || "").trim() || "this scene";
  const ok = window.confirm(
    `Delete “${name}” from this device?\n\nThe scene on the Scenescape manager is left as-is.`,
  );
  if (!ok) return;
  let result = {};
  try {
    result = (await _invoke(_backend.deleteScene.bind(_backend), _editingId)) || {};
  } catch (e) {
    result = { ok: false, error: String(e) };
  }
  if (!result.ok) {
    _setFormError(result.error || "Delete failed");
    return;
  }
  closeForm();
  await refreshGallery();
}

async function saveForm() {
  const els = _els();
  if (!_backend?.upsertScene) return;
  const password = els.pass?.value || "";
  const name = (els.name?.value || "").trim();
  const pairingKey = (els.pairingKey?.value || "").trim();
  const url = (els.url?.value || "").trim().replace(/^https?:\/\/$/, "");
  const username = (els.user?.value || "").trim();
  if (!name && !pairingKey) {
    _setFormError("Enter a scene name, or scan a scene QR code");
    return;
  }
  // A QR pairing needs the password to complete login; a plain local scene
  // needs nothing beyond a name.  Manager fields are only checked as a set.
  if (pairingKey && !password) {
    _setFormError("Enter the manager password to finish pairing");
    return;
  }
  if (url && (!username || !password)) {
    _setFormError("Enter the manager username and password, or clear the URL for local-only use");
    return;
  }

  const payload = {
    id: _editingId || undefined,
    scene_name: name || "handheld-01",
    url,
    username,
    password,
    skip_tls: !!els.skipTls?.checked,
    scene_uid: (els.uid?.value || "").trim(),
    pairing_key: pairingKey,
    detection_prompt: (els.prompt?.value || "").trim() || "person, chair",
  };

  // QR pairing path: login + resolve fingerprint + open session.
  if (pairingKey) {
    await _completePairing(payload);
    return;
  }

  // Manual save with manager URL: validate credentials when the server answers
  // and adopt the manager's scene UID when the name matches one scene.
  if (url && username) {
    const login = await _verifyManagerLogin({
      url,
      username,
      password,
      skip_tls: payload.skip_tls,
      scene_name: payload.scene_name,
    });
    if (!login?.ok) {
      _setFormError(_formErrorFromResult(login));
      return;
    }
    if (login.scene_uid) {
      payload.scene_uid = login.scene_uid;
      if (login.scene_name) payload.scene_name = login.scene_name;
    }
  }

  let result = {};
  try {
    result = (await _invoke(_backend.upsertScene.bind(_backend), payload)) || {};
  } catch (e) {
    result = { ok: false, error: String(e) };
  }
  if (!result.ok) {
    _setFormError(_formErrorFromResult(result));
    return;
  }
  closeForm();
  await refreshGallery();
}

async function openDeviceSettings() {
  try {
    _backend?.ensureOskVisible?.();
  } catch {
    /* ignore */
  }
  const els = _els();
  _stopQrPreview();
  els.form?.classList.add("hidden");
  if (els.deviceError) {
    els.deviceError.hidden = true;
    els.deviceError.textContent = "";
  }
  let st = {};
  try {
    st = (await _invoke(_backend?.getDeviceSettings?.bind(_backend))) || {};
  } catch (e) {
    console.warn("getDeviceSettings failed", e);
  }
  if (els.camera) els.camera.value = st.camera_id || "handheld-01";
  if (els.tagSize) els.tagSize.value = String(st.apriltag_size_m || 0.162);
  if (els.rosPort) els.rosPort.value = String(st.rosbridge_port || 9090);
  if (els.maxDepth) {
    els.maxDepth.value = String(st.max_depth_m || 3.0);
    if (st.max_depth_min_m) els.maxDepth.min = String(st.max_depth_min_m);
    if (st.max_depth_max_m) els.maxDepth.max = String(st.max_depth_max_m);
  }
  if (els.levelFloor) {
    els.levelFloor.checked = st.assume_level_floor !== false;
    els.levelFloor.onchange = _syncSnapField;
  }
  if (els.floorSnap) {
    els.floorSnap.value = String(st.floor_snap_deg ?? 2.0);
    if (st.floor_snap_min_deg != null) els.floorSnap.min = String(st.floor_snap_min_deg);
    if (st.floor_snap_max_deg != null) els.floorSnap.max = String(st.floor_snap_max_deg);
  }
  _syncSnapField();
  els.deviceForm?.classList.remove("hidden");
  _bindOskFriendlyInputs(els.deviceForm);
  setTimeout(() => els.camera?.focus(), 50);
}

function _syncSnapField() {
  const els = _els();
  if (els.snapField) els.snapField.hidden = !!els.levelFloor?.checked;
}

function closeDeviceSettings() {
  _els().deviceForm?.classList.add("hidden");
  _restoreFullscreenAfterOsk();
}

async function saveDeviceSettings() {
  const els = _els();
  if (!_backend?.saveDeviceSettings) return;
  const camera = (els.camera?.value || "").trim();
  const port = Number(els.rosPort?.value || 0);
  const tagSize = Number(els.tagSize?.value);
  if (!camera) {
    if (els.deviceError) {
      els.deviceError.hidden = false;
      els.deviceError.textContent = "Enter a camera name";
    }
    return;
  }
  if (!Number.isFinite(tagSize) || tagSize <= 0) {
    if (els.deviceError) {
      els.deviceError.hidden = false;
      els.deviceError.textContent = "AprilTag size must be greater than 0";
    }
    return;
  }
  if (!Number.isFinite(port) || port < 1 || port > 65535) {
    if (els.deviceError) {
      els.deviceError.hidden = false;
      els.deviceError.textContent = "ROS bridge port must be 1–65535";
    }
    return;
  }
  const maxDepth = Number(els.maxDepth?.value);
  const depthMin = Number(els.maxDepth?.min) || 0.5;
  const depthMax = Number(els.maxDepth?.max) || 10;
  if (!Number.isFinite(maxDepth) || maxDepth < depthMin || maxDepth > depthMax) {
    if (els.deviceError) {
      els.deviceError.hidden = false;
      els.deviceError.textContent = `Max depth must be ${depthMin}–${depthMax} m`;
    }
    return;
  }
  const levelFloor = els.levelFloor ? !!els.levelFloor.checked : true;
  const snapDeg = Number(els.floorSnap?.value ?? 2);
  const snapMin = Number(els.floorSnap?.min) || 0;
  const snapMax = Number(els.floorSnap?.max) || 10;
  if (!levelFloor && (!Number.isFinite(snapDeg) || snapDeg < snapMin || snapDeg > snapMax)) {
    if (els.deviceError) {
      els.deviceError.hidden = false;
      els.deviceError.textContent = `Snap angle must be ${snapMin}–${snapMax}°`;
    }
    return;
  }
  let result = {};
  try {
    result =
      (await _invoke(_backend.saveDeviceSettings.bind(_backend), {
        camera_id: camera,
        rosbridge_port: port | 0,
        apriltag_size_m: tagSize,
        max_depth_m: maxDepth,
        assume_level_floor: levelFloor,
        floor_snap_deg: Number.isFinite(snapDeg) ? snapDeg : 2.0,
      })) || {};
  } catch (e) {
    result = { ok: false, error: String(e) };
  }
  if (!result.ok) {
    if (els.deviceError) {
      els.deviceError.hidden = false;
      els.deviceError.textContent = result.error || "Save failed";
    }
    return;
  }
  closeDeviceSettings();
}

async function openScene(sceneId) {
  if (!_backend?.openScene) return;
  if (_openingSceneId) return;
  _openingSceneId = sceneId;
  _setCardOpening(sceneId, true);
  // Let the browser paint the spinner before the (synchronous) backend call.
  await new Promise((r) => requestAnimationFrame(() => setTimeout(r, 0)));
  let result = {};
  try {
    result = (await _invoke(_backend.openScene.bind(_backend), sceneId)) || {};
  } catch (e) {
    result = { ok: false, error: String(e) };
  }
  if (!result.ok) {
    console.warn("openScene failed", result.error);
    _setCardOpening(sceneId, false);
    _openingSceneId = null;
    if (/unknown scene id/i.test(String(result.error || ""))) {
      // The card list is stale relative to the library; show what exists.
      await refreshGallery();
    }
    return;
  }
  try {
    sessionStorage.setItem(SESSION_FLAG, "1");
  } catch {
    /* ignore */
  }
  hideGallery();
  if (typeof _onEnteredSession === "function") {
    _onEnteredSession(result.scene || {});
  }
}

let _openingSceneId = null;

function _setCardOpening(sceneId, opening) {
  const { gallery } = _els();
  gallery?.classList.toggle("gallery--opening", opening);
  for (const card of document.querySelectorAll(".gallery-card")) {
    card.classList.toggle("is-opening", opening && card.dataset.sceneId === sceneId);
  }
}

async function closeToGallery() {
  if (typeof window.__captureSceneThumbnail === "function") {
    try {
      await window.__captureSceneThumbnail();
    } catch (e) {
      console.warn("scene thumbnail", e);
    }
  }
  if (!_backend?.closeSceneToGallery) {
    showGallery();
    return true;
  }
  let result = {};
  try {
    result = (await _invoke(_backend.closeSceneToGallery.bind(_backend))) || {};
  } catch (e) {
    result = { ok: false, error: String(e) };
  }
  if (!result.ok) {
    console.warn("closeSceneToGallery", result.error);
    return false;
  }
  if (result.warning) {
    console.warn("closeSceneToGallery", result.warning);
  }
  try {
    sessionStorage.removeItem(SESSION_FLAG);
  } catch {
    /* ignore */
  }
  showGallery();
  return true;
}

export function initGallery(backend, { onEnteredSession } = {}) {
  _backend = backend;
  _onEnteredSession = onEnteredSession || null;

  document.getElementById("btn-gallery-add")?.addEventListener("click", openAddForm);
  document.getElementById("btn-gallery-form-cancel")?.addEventListener("click", closeForm);
  document.getElementById("btn-gallery-form-save")?.addEventListener("click", () => {
    void saveForm();
  });
  document.getElementById("btn-gallery-form-delete")?.addEventListener("click", () => {
    void deleteCurrentScene();
  });
  document.getElementById("btn-gallery-settings")?.addEventListener("click", () => {
    void openDeviceSettings();
  });
  document.getElementById("btn-device-form-cancel")?.addEventListener("click", closeDeviceSettings);
  document.getElementById("btn-device-form-save")?.addEventListener("click", () => {
    void saveDeviceSettings();
  });
  document.getElementById("btn-gallery-quit")?.addEventListener("click", () => {
    if (_backend?.closeApp) _backend.closeApp();
  });

  window.__openDeviceSettings = openDeviceSettings;
  window.__onPairingUri = (uri) => {
    void _handlePairingUri(uri);
  };
  if (_backend?.pairingUriDetected?.connect) {
    try {
      _backend.pairingUriDetected.connect((uri) => {
        void _handlePairingUri(uri);
      });
    } catch {
      /* runJavaScript path is enough */
    }
  }
  if (typeof qt === "undefined" && _backend?.pairingFinished?.connect) {
    try {
      _backend.pairingFinished.connect((result) => {
        if (typeof window.__onPairingFinished === "function") {
          window.__onPairingFinished(result);
        }
      });
    } catch {
      /* runJavaScript path is enough */
    }
  }

  if (sessionStorage.getItem(SESSION_FLAG) === "1") {
    hideGallery();
    void _invoke(_backend?.attachSceneCamera?.bind(_backend));
  } else {
    showGallery();
  }
}

export {
  showGallery,
  hideGallery,
  isGalleryOpen,
  closeToGallery,
  refreshGallery,
  openDeviceSettings,
};
