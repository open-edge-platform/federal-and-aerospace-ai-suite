// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

"use strict";

console.info("app.js executing"); // visible in Python log regardless of level

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import {
  initRailUi,
  isPanelOpen,
  openPanel,
  closePanel,
  ensurePanel,
  setS2ConnectionState,
  showConfirm as showRailConfirm,
  getS2LayerState,
} from "./rail-ui.js";
import {
  initGallery,
  closeToGallery,
  isGalleryOpen,
  openDeviceSettings,
} from "./gallery.js?v=local-scene";
import {
  applySlamCommand,
  applyVoiceDispatch,
  hasLocalizableMap,
  idleMappingMode,
  isDuplicateDispatchStamp,
} from "./voice_dispatch.js?v=map-default";
import { note as activityNote, clear as activityClear } from "./activity.js";
import { BACKEND_TIMING, DataActivityController } from "./data_activity.js";

const _dataActivity = new DataActivityController();
let _baselineChecked = false;
let _committedBaseline = false;
let _mapDataSignature = "";

const _ICON_PLAY = `<svg viewBox="0 0 24 24" width="36" height="36" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>`;
const _ICON_STOP = `<svg viewBox="0 0 24 24" width="36" height="36" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="1"/></svg>`;
const _ICON_LAYERS = `<svg viewBox="0 0 24 24" width="36" height="36" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M12 3l9 5-9 5-9-5 9-5z"/><path d="M3 12l9 5 9-5"/><path d="M3 16l9 5 9-5"/></svg>`;
const _ICON_MESH = `<svg viewBox="0 0 24 24" width="36" height="36" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M12 4l8 4v8l-8 4-8-4V8l8-4z"/><path d="M12 12l8-4M12 12v8M12 12L4 8"/></svg>`;

function _setRailLabel(btn, label) {
  const el = btn?.querySelector?.(".rail-btn-label");
  if (el) el.textContent = label;
}

function _setRailIcon(btn, svg) {
  const el = btn?.querySelector?.(".rail-btn-icon");
  if (el) el.innerHTML = svg;
}

// ── Camera feed — MJPEG canvas renderer ────────────────────────────────────────
// Chromium dropped <img> MJPEG support; we fetch() the stream and parse
// JPEG frames (SOI FF D8 … EOI FF D9) manually, drawing each to a canvas.
const _camCanvas = document.getElementById("cam-feed");
const _camCtx = _camCanvas.getContext("2d");
const _detCanvas = document.getElementById("cam-detect");
const _detCtx = _detCanvas.getContext("2d");
const _camUrl = "/stream?topic=/camera/camera/color/image_raw&type=mjpeg";
let _camDecodeBusy = false;
let _camPendingJpeg = null;

let _camLayout = { dx: 0, dy: 0, dw: 0, dh: 0, srcW: 640, srcH: 480 };

// ── Tap-to-set-floor ────────────────────────────────────────────────────────────────
// While floor calibration is scanning, a tap on the camera image picks the
// floor plane and the scene origin (iOS parity).  The Three.js canvas sits
// above the camera canvas and owns drags, so listen in the capture phase and
// only act on a short, still tap.
let _floorTapStart = null;
const _FLOOR_TAP_MAX_MOVE_PX = 12;
const _FLOOR_TAP_MAX_MS = 600;

function _floorTapImageUv(clientX, clientY) {
  const rect = _camCanvas.getBoundingClientRect();
  const { dx, dy, dw, dh } = _camLayout;
  if (dw <= 0 || dh <= 0) return null;
  const x = clientX - rect.left - dx;
  const y = clientY - rect.top - dy;
  if (x < 0 || y < 0 || x > dw || y > dh) return null;
  return { u: x / dw, v: y / dh };
}

function _floorTapEligible(target) {
  if (!_floorCalActive || !_slamRunning || !_isCameraVisible()) return false;
  if (isGalleryOpen()) return false;
  // Ignore taps on buttons, panels, forms.
  return !(
    target &&
    target.closest &&
    target.closest("button, input, select, .panel-page, .rail-btn, .gallery-form, #session-top-bar")
  );
}

window.addEventListener(
  "pointerdown",
  (ev) => {
    if (!_floorTapEligible(ev.target)) {
      _floorTapStart = null;
      return;
    }
    _floorTapStart = { x: ev.clientX, y: ev.clientY, t: performance.now(), id: ev.pointerId };
  },
  true,
);

window.addEventListener(
  "pointerup",
  (ev) => {
    const start = _floorTapStart;
    _floorTapStart = null;
    if (!start || start.id !== ev.pointerId) return;
    if (!_floorTapEligible(ev.target)) return;
    const moved = Math.hypot(ev.clientX - start.x, ev.clientY - start.y);
    if (moved > _FLOOR_TAP_MAX_MOVE_PX || performance.now() - start.t > _FLOOR_TAP_MAX_MS) return;
    const uv = _floorTapImageUv(ev.clientX, ev.clientY);
    if (!uv) return;
    if (backend && backend.tapFloor) {
      backend.tapFloor(uv.u, uv.v);
      _paintInstructionOverlay({
        title: "Set the floor",
        hint: "Checking that spot…",
        progress: 0.5,
        showProgress: true,
      });
    }
  },
  true,
);
let _detectionEnabled = false;
let _detectionBoxesVisible = true;
let _detectionOverlay = { detections: [], image_width: 0, image_height: 0, error: null };
let _aprilTagOverlay = { tags: [], image_width: 0, image_height: 0 };
// Hoisted: AprilTag poller starts early and must not hit TDZ on `let`.
let _slamRunning = false;

// ── UI Event LED tracking (loop closure, bundle adjustment) ──────────────────
let _prevLoopClosureCount = 0;
let _prevBundleAdjustmentCount = 0;
let _ledFlashTimeout = { lc: null, ba: null };

function _flashLed(ledId, holdMs = 600) {
  const led = document.getElementById(ledId);
  if (!led) return;
  // Cancel any pending timeout
  if (_ledFlashTimeout[ledId]) {
    clearTimeout(_ledFlashTimeout[ledId]);
  }
  led.classList.add("active");
  _ledFlashTimeout[ledId] = setTimeout(() => {
    led.classList.remove("active");
    _ledFlashTimeout[ledId] = null;
  }, holdMs);
}

function _detectionOverlayVisible() {
  return _detectionEnabled && _detectionBoxesVisible && !_detCanvas.classList.contains("hidden");
}

function _aprilTagOverlayVisible() {
  // Draw over the 3D scene even when the RGB eye-toggle is off — tags are the
  // alignment HUD, not a camera-only decoration.
  const tags = _aprilTagOverlay.tags || [];
  return tags.length > 0;
}

function _hudCanvasShouldShow() {
  return (_detectionEnabled && _detectionBoxesVisible) || _aprilTagOverlayVisible();
}

function _detectionLayout() {
  const srcW =
    _detectionOverlay.image_width || _aprilTagOverlay.image_width || _camLayout.srcW || 640;
  const srcH =
    _detectionOverlay.image_height || _aprilTagOverlay.image_height || _camLayout.srcH || 480;
  // Prefer live MJPEG letterboxing when available — keeps bboxes aligned when toggling camera.
  if (_camLayout.dw > 0 && _camLayout.dh > 0) {
    return {
      dx: _camLayout.dx,
      dy: _camLayout.dy,
      dw: _camLayout.dw,
      dh: _camLayout.dh,
      srcW: _camLayout.srcW || srcW,
      srcH: _camLayout.srcH || srcH,
    };
  }
  const cw = _detCanvas.width || window.innerWidth;
  const ch = _detCanvas.height || window.innerHeight;
  const scale = Math.min(cw / srcW, ch / srcH);
  const dw = srcW * scale;
  const dh = srcH * scale;
  return {
    dx: (cw - dw) / 2,
    dy: (ch - dh) / 2,
    dw,
    dh,
    srcW,
    srcH,
  };
}

function _syncDetectOverlayVisibility() {
  const show = _hudCanvasShouldShow();
  _detCanvas.classList.toggle("hidden", !show);
  if (!show) {
    _detCtx.clearRect(0, 0, _detCanvas.width, _detCanvas.height);
  } else {
    _drawDetectionOverlay();
  }
}

function _syncDetectionBoxesRow() {
  document.getElementById("row-detect-boxes")?.classList.toggle("hidden", !_detectionEnabled);
  const boxToggle = document.getElementById("toggle-detect-boxes");
  if (boxToggle) boxToggle.checked = _detectionBoxesVisible;
}

function _drawAprilTagQuads(layout) {
  const tags = _aprilTagOverlay.tags || [];
  if (!tags.length) return;
  const { dx, dy, dw, dh, srcW, srcH } = layout;
  if (!srcW || !srcH || !dw || !dh) return;
  const sx = dw / srcW;
  const sy = dh / srcH;
  const lw = Math.max(2, dw / 280);
  _detCtx.lineWidth = lw;
  _detCtx.font = `${Math.max(12, dw / 30)}px sans-serif`;

  for (const tag of tags) {
    const corners = tag.corners || [];
    if (corners.length < 4) continue;
    const localized = !!tag.localized;
    const color = localized ? "#22ff88" : "#ff3344";
    _detCtx.strokeStyle = color;
    _detCtx.fillStyle = localized ? "rgba(34, 255, 136, 0.10)" : "rgba(255, 51, 68, 0.10)";
    _detCtx.beginPath();
    for (let i = 0; i < 4; i++) {
      const x = dx + corners[i][0] * sx;
      const y = dy + corners[i][1] * sy;
      if (i === 0) _detCtx.moveTo(x, y);
      else _detCtx.lineTo(x, y);
    }
    _detCtx.closePath();
    _detCtx.fill();
    _detCtx.stroke();

    const label = localized ? `tag ${tag.tag_id}` : `tag ${tag.tag_id} ?`;
    const lx = dx + corners[0][0] * sx;
    const ly = dy + corners[0][1] * sy;
    const pad = 4;
    const tw = _detCtx.measureText(label).width + pad * 2;
    const th = Math.max(14, dw / 28);
    _detCtx.fillStyle = "rgba(0, 0, 0, 0.65)";
    _detCtx.fillRect(lx, Math.max(dy, ly - th), tw, th);
    _detCtx.fillStyle = color;
    _detCtx.fillText(label, lx + pad, Math.max(dy + th - 4, ly - 4));
  }
}

function _drawDetectionOverlay() {
  _detCtx.clearRect(0, 0, _detCanvas.width, _detCanvas.height);
  const showYolo = _detectionOverlayVisible();
  const showTags = _aprilTagOverlayVisible();
  if (!showYolo && !showTags) return;

  const layout = _detectionLayout();
  const { dx, dy, dw, dh, srcW, srcH } = layout;
  if (!srcW || !srcH || !dw || !dh) return;

  if (showTags) {
    _drawAprilTagQuads(layout);
  }

  if (!showYolo) return;

  const dets = _detectionOverlay.detections || [];
  if (!dets.length) return;

  const sx = dw / srcW;
  const sy = dh / srcH;

  _detCtx.lineWidth = Math.max(2, dw / 320);
  _detCtx.font = `${Math.max(12, dw / 28)}px sans-serif`;

  for (const det of dets) {
    const x = dx + det.x * sx;
    const y = dy + det.y * sy;
    const w = det.width * sx;
    const h = det.height * sy;

    _detCtx.strokeStyle = "#22ff88";
    _detCtx.fillStyle = "rgba(34, 255, 136, 0.12)";
    _detCtx.strokeRect(x, y, w, h);
    _detCtx.fillRect(x, y, w, h);

    const label =
      det.distance != null
        ? `${det.category} ${(det.confidence * 100) | 0}% · ${det.distance}m`
        : `${det.category} ${(det.confidence * 100) | 0}%`;
    const pad = 4;
    const tw = _detCtx.measureText(label).width + pad * 2;
    const th = Math.max(16, dw / 24);
    _detCtx.fillStyle = "rgba(0, 0, 0, 0.65)";
    _detCtx.fillRect(x, Math.max(dy, y - th), tw, th);
    _detCtx.fillStyle = "#22ff88";
    _detCtx.fillText(label, x + pad, Math.max(dy + th - 4, y - 6));
  }
}

async function _readAprilTagOverlay(signal) {
  const overlay = await _readUiData("/apriltag/latest.json", signal);
  let uniqueTags = 0;
  if (backend && typeof backend.getTagAlignStatus === "function") {
    const st = await backend.getTagAlignStatus();
    if (st && st.ok) uniqueTags = Number(st.unique_tags) || 0;
  }
  return { overlay, uniqueTags };
}

function _syncDetectButton() {
  const btn = document.getElementById("btn-detect");
  const fpsEl = document.getElementById("detect-fps");
  if (btn) {
    btn.classList.toggle("active", _detectionEnabled);
    btn.title = _detectionEnabled ? "Object detection ON" : "Object detection OFF";
  }
  if (fpsEl) {
    fpsEl.classList.toggle("hidden", !_detectionEnabled);
    if (!_detectionEnabled) {
      fpsEl.textContent = "";
      fpsEl.title = "";
    }
  }
  _syncDetectionBoxesRow();
  _syncDetectOverlayVisibility();
}

const _DET_HISTORY = 40;
const _DET_SAMPLE_MS = 250;
let _detHistory = new Array(_DET_HISTORY).fill(0);
let _detLastSampleMs = 0;

function _recordDetCount(count) {
  const now = performance.now();
  if (now - _detLastSampleMs < _DET_SAMPLE_MS) return;
  _detLastSampleMs = now;
  _detHistory.push(Math.max(0, Number(count) || 0));
  if (_detHistory.length > _DET_HISTORY) {
    _detHistory.splice(0, _detHistory.length - _DET_HISTORY);
  }
  _paintDetSparkline();
}

function _paintDetSparkline() {
  const el = document.querySelector('#status-pills [data-pill="det"]');
  if (!el) return;
  el.classList.toggle("is-off", !_detectionEnabled);
  el.dataset.kind = _detectionEnabled ? "green" : "";
  const samples = _detHistory;
  const width = 44;
  const height = 12;
  const maxValue = Math.max(1, ...samples);
  const points = samples.map((value, index) => {
    const x = samples.length <= 1 ? 0 : (width * index) / (samples.length - 1);
    const y = height - (height * value) / maxValue;
    return [x, y];
  });
  const line = points
    .map((point, index) => {
      const cmd = index === 0 ? "M" : "L";
      return `${cmd}${point[0].toFixed(2)},${point[1].toFixed(2)}`;
    })
    .join(" ");
  const first = points[0];
  const last = points[points.length - 1];
  const fill = `M${first[0].toFixed(2)},${height} ${line.replace(/^M/, "L")} L${last[0].toFixed(2)},${height} Z`;
  const fillPath = el.querySelector(".det-spark-fill");
  const linePath = el.querySelector(".det-spark-line");
  if (fillPath) fillPath.setAttribute("d", fill);
  if (linePath) linePath.setAttribute("d", line);
  const latest = samples[samples.length - 1] || 0;
  el.title = _detectionEnabled ? `Object detections (${latest})` : "Object detection off";
}

function _setDetectionEnabled(on) {
  _detectionEnabled = !!on;
  _syncDetectButton();
  _paintDetSparkline();
  if (backend?.setDetectionEnabled) backend.setDetectionEnabled(_detectionEnabled);
}

_paintDetSparkline();

function _updateDetectFps(overlay) {
  const fpsEl = document.getElementById("detect-fps");
  if (!fpsEl || !_detectionEnabled) return;
  if (overlay && overlay.error) {
    fpsEl.textContent = "…";
    fpsEl.title = overlay.error;
    return;
  }
  fpsEl.title = "";
  const value = Number(overlay?.fps);
  const count = (overlay?.detections || []).length;
  if (value > 0) {
    fpsEl.textContent =
      count > 0 ? `${value.toFixed(1)} FPS · ${count}` : `${value.toFixed(1)} FPS`;
  } else if (overlay?.running) {
    fpsEl.textContent = count > 0 ? `… FPS · ${count}` : "… FPS";
  } else {
    fpsEl.textContent = "… FPS";
  }
}

function _viewportSize(el = canvas) {
  const w = el.clientWidth || window.innerWidth;
  const h = el.clientHeight || window.innerHeight;
  return { w, h };
}

function _resizeCamCanvas() {
  const { w, h } = _viewportSize(_camCanvas);
  if (w <= 0 || h <= 0) return;
  _camCanvas.width = w;
  _camCanvas.height = h;
  _detCanvas.width = w;
  _detCanvas.height = h;
  _drawDetectionOverlay();
}
window.addEventListener("resize", _resizeCamCanvas);
_resizeCamCanvas();

function _drawJpegFrame(jpeg) {
  createImageBitmap(new Blob([jpeg], { type: "image/jpeg" }))
    .then((bmp) => {
      const cw = _camCanvas.width;
      const ch = _camCanvas.height;
      const scale = Math.min(cw / bmp.width, ch / bmp.height);
      const dw = bmp.width * scale;
      const dh = bmp.height * scale;
      const dx = (cw - dw) / 2;
      const dy = (ch - dh) / 2;
      _camCtx.fillStyle = "#000";
      _camCtx.fillRect(0, 0, cw, ch);
      _camCtx.drawImage(bmp, dx, dy, dw, dh);
      _camLayout = { dx, dy, dw, dh, srcW: bmp.width, srcH: bmp.height };
      _drawDetectionOverlay();
      bmp.close();
    })
    .catch((e) => {
      console.debug("MJPEG decode error:", e.message);
    })
    .finally(() => {
      _camDecodeBusy = false;
      if (_camPendingJpeg) {
        const next = _camPendingJpeg;
        _camPendingJpeg = null;
        _enqueueJpegFrame(next);
      }
    });
}

function _enqueueJpegFrame(jpeg) {
  if (_camDecodeBusy) {
    // Keep only the newest frame to minimize latency under load.
    _camPendingJpeg = jpeg;
    return;
  }
  _camDecodeBusy = true;
  _drawJpegFrame(jpeg);
}

async function _runMjpegStream() {
  while (true) {
    try {
      const resp = await fetch(_camUrl);
      if (!resp.ok) throw new Error(`Camera HTTP ${resp.status}`);
      const reader = resp.body.getReader();
      let buf = new Uint8Array(0);

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        // Append incoming chunk to buffer
        const next = new Uint8Array(buf.length + value.length);
        next.set(buf);
        next.set(value, buf.length);
        buf = next;

        // Drain all complete JPEGs in this chunk to avoid frame backlog.
        while (true) {
          // Find SOI (FF D8)
          let soi = -1;
          for (let i = 0; i < buf.length - 1; i++) {
            if (buf[i] === 0xff && buf[i + 1] === 0xd8) {
              soi = i;
              break;
            }
          }
          if (soi < 0) {
            buf = new Uint8Array(0);
            break;
          }

          // Drop any bytes before SOI and rebase search.
          if (soi > 0) {
            buf = buf.slice(soi);
          }

          // Find EOI (FF D9) after SOI
          let eoi = -1;
          for (let i = 2; i < buf.length - 1; i++) {
            if (buf[i] === 0xff && buf[i + 1] === 0xd9) {
              eoi = i + 2;
              break;
            }
          }
          if (eoi < 0) {
            // Keep partial frame bytes and wait for more data.
            break;
          }

          const jpeg = buf.slice(0, eoi);
          buf = buf.slice(eoi);
          _enqueueJpegFrame(jpeg);
        }
      }
    } catch (e) {
      console.error("MJPEG stream error:", e.message, "— reconnecting");
    }
    await new Promise((r) => setTimeout(r, BACKEND_TIMING.cameraRetryMs));
  }
}
_runMjpegStream();

// ── Three.js scene ────────────────────────────────────────────────────────────
const canvas = document.getElementById("scene");
const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: false });
renderer.setClearColor(0x000000, 0);
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));

const scene = new THREE.Scene();
// The viewer renders natively in Scenescape's z-up right-handed frame — the same
// REP-103 map frame RTAB-Map and all map/cloud points already live in (X-fwd,
// Y-left, Z-up).  No change-of-basis: points and meshes stream in and render
// directly.  Only the *camera node* carries a fixed offset, because Three.js's
// camera intrinsically looks down its local -Z with local +Y up (see _CAM_OFFSET).

// ── Scenescape tracked-object overlay (event-driven via MQTT) ─────────────────
const _S2_MARK_OPACITY = 0.42;
const _S2_MODEL_SCALE = new THREE.Vector3(1, 1, 1);
const _s2TrackedGroup = new THREE.Group();
_s2TrackedGroup.name = "s2_tracked_objects";
scene.add(_s2TrackedGroup);

const _s2Marks = new Map();
const _s2ModelCache = new Map();
const _s2PendingModelLoads = new Set();

let _s2MqttUrl = "";
let _s2MqttUrls = [];
let _s2TopicPrefix = "scenescape/regulated/scene/";
let _s2TrackedTopic = "";
let _s2MqttClient = null;
let _s2MqttConnected = false;
let _s2SubscribedTopic = "";
let _s2MqttUrlIndex = 0;
let _s2ConfigResolved = false;
let _s2MsgCount = 0;
const _s2SceneMeshTranslation = new THREE.Vector3(0, 0, 0);
const _s2SceneMeshRotationDeg = new THREE.Vector3(0, 0, 0);
const _s2SceneMeshScale = new THREE.Vector3(1, 1, 1);
const _s2SceneMeshEuler = new THREE.Euler(0, 0, 0, "XYZ");
const _s2SceneMeshQuat = new THREE.Quaternion();
const _s2SceneToMeshInv = new THREE.Matrix4();

function _s2Log(msg, ...args) {
  console.warn(`[S2 MQTT] ${msg}`, ...args);
}
let _s2LayerState = {
  trackedObjects: true,
  cameras: true,
  sensors: true,
  regions: true,
  tripwires: true,
};

function _s2ColorForObject(obj) {
  // Match iOS OrbitView / HUD cyan defaults (not id-hash, which often looked red).
  const category = String(obj?.category || obj?.label || "").toLowerCase();
  if (category === "person") return new THREE.Color(0.25, 0.92, 1.0);
  if (category === "car" || category === "vehicle" || category === "truck") {
    return new THREE.Color(1.0, 0.62, 0.18);
  }
  return new THREE.Color(0.0, 0.78, 0.78); // systemTeal-ish
}

function _s2ApplyOverlayMaterial(obj, tint) {
  if (!obj || !obj.material) return;
  const tweak = (mat) => {
    if (!mat || !mat.clone) return mat;
    const next = mat.clone();
    if (next.color && tint) next.color.multiply(tint);
    next.transparent = true;
    next.opacity = _S2_MARK_OPACITY;
    next.depthWrite = false;
    next.depthTest = false;
    return next;
  };
  obj.material = Array.isArray(obj.material) ? obj.material.map(tweak) : tweak(obj.material);
  obj.renderOrder = 100;
}

function _s2CreateFallbackModel(obj) {
  const tint = _s2ColorForObject(obj);
  const material = new THREE.MeshBasicMaterial({
    color: tint,
    transparent: true,
    opacity: _S2_MARK_OPACITY,
    depthWrite: false,
    depthTest: false,
  });
  const geometry = new THREE.BoxGeometry(1, 1, 1);
  const mesh = new THREE.Mesh(geometry, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = 100;

  const edges = new THREE.LineSegments(
    new THREE.EdgesGeometry(geometry),
    new THREE.LineBasicMaterial({
      color: tint.clone().offsetHSL(0, 0, 0.15),
      transparent: true,
      opacity: 0.95,
      depthWrite: false,
      depthTest: false,
    }),
  );
  edges.frustumCulled = false;
  edges.renderOrder = 101;

  const group = new THREE.Group();
  group.add(mesh);
  group.add(edges);
  return group;
}

function _s2AsVec3(src, fallback) {
  const def = Array.isArray(fallback) ? fallback : [0, 0, 0];
  if (!Array.isArray(src) || src.length < 3) return def;
  const x = Number(src[0]);
  const y = Number(src[1]);
  const z = Number(src[2]);
  return [
    Number.isFinite(x) ? x : def[0],
    Number.isFinite(y) ? y : def[1],
    Number.isFinite(z) ? z : def[2],
  ];
}

function _s2NormalizeQuaternion(raw) {
  if (!Array.isArray(raw) || raw.length < 4) return null;
  const q = raw.slice(0, 4).map((v) => Number(v));
  if (q.some((v) => !Number.isFinite(v))) return null;
  // Scenescape publishes quaternions in the ordering consumed by three.js.
  return q;
}

function _s2NormalizeObject(rawObj, idx) {
  const src = rawObj && typeof rawObj === "object" ? rawObj : {};
  const category = String(src.category || src.label || "unknown");
  const idSource =
    src.id ?? src.track_id ?? src.tracking_id ?? src.object_id ?? src.uuid ?? `${category}-${idx}`;
  const id = String(idSource);

  const translation = _s2AsVec3(src.translation || src.location?.point || src.position, [0, 0, 0]);
  const size = _s2AsVec3(src.size || src.dimensions, [0.6, 0.6, 1.7]);
  const rotation = _s2NormalizeQuaternion(src.rotation || src.orientation);

  return {
    ...src,
    id,
    category,
    translation,
    size,
    rotation,
  };
}

function _s2ReplaceMarkModel(mark, modelRoot) {
  const holder = mark.getObjectByName("model");
  if (!holder) return;
  while (holder.children.length) holder.remove(holder.children[0]);
  holder.add(modelRoot);
}

function _s2TryAttachAssetModel(mark, obj) {
  const modelUrl = typeof obj?.model_3d === "string" ? obj.model_3d.trim() : "";
  if (!modelUrl) return;

  const tint = _s2ColorForObject(obj);
  if (_s2ModelCache.has(modelUrl)) {
    const model = _s2ModelCache.get(modelUrl).clone(true);
    model.traverse((child) => {
      if (child.isMesh) {
        child.frustumCulled = false;
        _s2ApplyOverlayMaterial(child, tint);
      }
    });
    _s2ReplaceMarkModel(mark, model);
    return;
  }

  if (_s2PendingModelLoads.has(modelUrl)) return;
  _s2PendingModelLoads.add(modelUrl);
  _glbLoader.load(
    modelUrl,
    (gltf) => {
      _s2PendingModelLoads.delete(modelUrl);
      _s2ModelCache.set(modelUrl, gltf.scene);
      for (const markObj of _s2Marks.values()) {
        if (markObj.userData.modelUrl !== modelUrl) continue;
        const model = gltf.scene.clone(true);
        model.traverse((child) => {
          if (child.isMesh) {
            child.frustumCulled = false;
            _s2ApplyOverlayMaterial(
              child,
              _s2ColorForObject({
                category: markObj.userData.category,
                id: markObj.userData.objectId,
              }),
            );
          }
        });
        _s2ReplaceMarkModel(markObj, model);
      }
    },
    undefined,
    () => {
      _s2PendingModelLoads.delete(modelUrl);
    },
  );
}

function _s2CreateMark(obj) {
  const mark = new THREE.Object3D();
  const model = new THREE.Object3D();
  model.name = "model";
  model.add(_s2CreateFallbackModel(obj));
  mark.add(model);
  mark.userData.objectId = String(obj.id);
  mark.userData.category = String(obj.category || "");
  mark.userData.modelUrl = typeof obj?.model_3d === "string" ? obj.model_3d.trim() : "";
  mark.visible = true;
  mark.frustumCulled = false;
  _s2TryAttachAssetModel(mark, obj);
  return mark;
}

function _s2DeleteMark(markId) {
  const mark = _s2Marks.get(markId);
  if (!mark) return;
  _s2Marks.delete(markId);
  _s2TrackedGroup.remove(mark);
}

function _s2ClearMarks() {
  for (const markId of _s2Marks.keys()) _s2DeleteMark(markId);
}

function _s2UpdateMarkPose(mark, obj) {
  const tx = Array.isArray(obj.translation) ? obj.translation : [0, 0, 0];
  mark.position.set(tx[0] || 0, tx[1] || 0, tx[2] || 0);

  // Fallback boxes stand on the scene floor (z-up).  Track orientations from
  // the controller can carry camera tilt; applying them + translateZ (local)
  // puts the box off the grid.  Asset models keep the published rotation.
  const hasAsset = typeof obj?.model_3d === "string" && obj.model_3d.trim();
  if (hasAsset && Array.isArray(obj.rotation) && obj.rotation.length === 4) {
    mark.quaternion.set(obj.rotation[0], obj.rotation[1], obj.rotation[2], obj.rotation[3]);
  } else {
    mark.quaternion.identity();
  }

  let zOffset = 0;
  if (Number.isFinite(obj.asset_scale)) {
    const s = Number(obj.asset_scale) || 1;
    mark.scale.set(s, s, s);
  } else if (Array.isArray(obj.size) && obj.size.length >= 3) {
    const sx = Number(obj.size[0]) || 1;
    const sy = Number(obj.size[1]) || 1;
    const sz = Number(obj.size[2]) || 1;
    mark.scale.set(sx, sy, sz);
    zOffset = sz * 0.5;
  } else {
    mark.scale.copy(_S2_MODEL_SCALE);
  }
  if (zOffset !== 0) mark.position.z += zOffset;
}

function _s2ApplyTrackedUpdate(msg) {
  const rawObjs = Array.isArray(msg?.objects) ? msg.objects : [];
  const objs = rawObjs.map((obj, idx) => _s2NormalizeObject(obj, idx));
  const shouldLogPose = _s2MsgCount <= 5 || _s2MsgCount % 50 === 0;
  if (_s2MsgCount <= 5 || _s2MsgCount % 50 === 0) {
    const first = objs[0];
    _s2Log(
      `payload objects=${objs.length} marks=${_s2Marks.size}`,
      first
        ? { firstId: first.id, firstTranslation: first.translation, firstSize: first.size }
        : "",
    );
  }
  const incomingIds = new Set();

  for (const obj of objs) incomingIds.add(String(obj.id));
  for (const oldId of Array.from(_s2Marks.keys())) {
    if (!incomingIds.has(oldId)) _s2DeleteMark(oldId);
  }

  for (const obj of objs) {
    const id = String(obj.id);
    let mark = _s2Marks.get(id);
    if (!mark) {
      mark = _s2CreateMark(obj);
      _s2Marks.set(id, mark);
      _s2TrackedGroup.add(mark);
    }

    const newModelUrl = typeof obj?.model_3d === "string" ? obj.model_3d.trim() : "";
    mark.userData.category = String(obj.category || "");
    if (newModelUrl !== (mark.userData.modelUrl || "")) {
      mark.userData.modelUrl = newModelUrl;
      _s2ReplaceMarkModel(mark, _s2CreateFallbackModel(obj));
      _s2TryAttachAssetModel(mark, obj);
    }

    _s2UpdateMarkPose(mark, obj);

    if (shouldLogPose) {
      _s2Log(
        `pose id=${id} raw=[${(obj.translation?.[0] ?? 0).toFixed(3)}, ${(obj.translation?.[1] ?? 0).toFixed(3)}, ${(obj.translation?.[2] ?? 0).toFixed(3)}] ` +
          `mesh_t=[${_s2SceneMeshTranslation.x.toFixed(3)}, ${_s2SceneMeshTranslation.y.toFixed(3)}, ${_s2SceneMeshTranslation.z.toFixed(3)}] ` +
          `out=[${mark.position.x.toFixed(3)}, ${mark.position.y.toFixed(3)}, ${mark.position.z.toFixed(3)}]`,
      );
      break;
    }
  }
}

function _s2TrackedEnabled() {
  return _sessionDataVisible() && !!_linkedSceneUid && !!_s2LayerState.trackedObjects;
}

function _s2TopicForLinkedScene() {
  if (!_linkedSceneUid) return "";
  return `${_s2TopicPrefix}${_linkedSceneUid}`;
}

function _s2HandleMqttMessage(topic, payload) {
  if (!_s2TrackedEnabled() || topic !== _s2TrackedTopic) return;
  _s2MsgCount += 1;
  if (_s2MsgCount <= 5 || _s2MsgCount % 50 === 0) {
    _s2Log(`message #${_s2MsgCount} on topic ${topic}`);
  }
  try {
    const text = typeof payload === "string" ? payload : new TextDecoder().decode(payload);
    const msg = JSON.parse(text);
    if (!Array.isArray(msg?.objects)) {
      _s2Log("received regulated message without objects array", msg);
    }
    _s2ApplyTrackedUpdate(msg);
  } catch (e) {
    _s2Log("parse error:", e.message);
  }
}

function _s2EnsureMqttClient() {
  if (_s2MqttClient) return;
  const candidates = _s2MqttUrls.length ? _s2MqttUrls : _s2MqttUrl ? [_s2MqttUrl] : [];
  if (!candidates.length) {
    _s2Log("no MQTT URL candidates available");
    return;
  }
  if (!window.mqtt || !window.mqtt.connect) {
    _s2Log("MQTT client library missing: window.mqtt.connect");
    return;
  }

  const url = candidates[Math.min(_s2MqttUrlIndex, candidates.length - 1)];
  _s2Log(`connect attempt ${_s2MqttUrlIndex + 1}/${candidates.length}: ${url}`);

  _s2MqttClient = window.mqtt.connect(url, {
    reconnectPeriod: 2000,
    connectTimeout: 5000,
    clean: true,
    // Self-signed TLS is expected in some deployments.
    rejectUnauthorized: false,
  });

  _s2MqttClient.on("connect", () => {
    _s2MqttConnected = true;
    _s2MqttAlive = true;
    _s2MqttUrlIndex = 0;
    _s2Log(`connected: ${url}`);
    _syncS2ConnectionUi();
    _s2SyncTrackedSubscription();
  });
  _s2MqttClient.on("close", () => {
    _s2Log(`connection closed: ${url}`);
    _s2MqttConnected = false;
    _s2MqttAlive = false;
    _syncS2ConnectionUi();
  });
  _s2MqttClient.on("offline", () => {
    _s2Log(`client offline: ${url}`);
    _s2MqttConnected = false;
    _s2MqttAlive = false;
    _syncS2ConnectionUi();
  });
  _s2MqttClient.on("reconnect", () => {
    _s2Log(`reconnecting: ${url}`);
  });
  _s2MqttClient.on("error", (err) => {
    _s2Log("error:", err?.message || err, "url=", url);
    _s2MqttAlive = false;
    _syncS2ConnectionUi();
    if (!_s2MqttConnected && candidates.length > 1) {
      _s2DropMqttClient();
      _s2MqttUrlIndex = (_s2MqttUrlIndex + 1) % candidates.length;
      _s2EnsureMqttClient();
    }
  });
  _s2MqttClient.on("message", _s2HandleMqttMessage);
}

function _s2DropMqttClient() {
  if (!_s2MqttClient) return;
  _s2Log("dropping MQTT client");
  try {
    if (_s2SubscribedTopic) {
      _s2Log(`unsubscribe before drop: ${_s2SubscribedTopic}`);
      _s2MqttClient.unsubscribe(_s2SubscribedTopic);
    }
  } catch {
    // ignore unsubscribe races while reconnecting
  }
  _s2SubscribedTopic = "";
  _s2MqttConnected = false;
  _s2MqttAlive = false;
  _syncS2ConnectionUi();
  _s2MqttClient.end(true);
  _s2MqttClient = null;
}

function _s2HasOwn(obj, key) {
  return !!obj && Object.prototype.hasOwnProperty.call(obj, key);
}

function _s2CoerceVec3(value, fallback) {
  const fb =
    Array.isArray(fallback) && fallback.length >= 3
      ? [Number(fallback[0]) || 0, Number(fallback[1]) || 0, Number(fallback[2]) || 0]
      : [0, 0, 0];

  if (Array.isArray(value) && value.length >= 3) {
    return [Number(value[0]) || 0, Number(value[1]) || 0, Number(value[2]) || 0];
  }

  if (value && typeof value === "object") {
    if (
      Number.isFinite(Number(value.x)) ||
      Number.isFinite(Number(value.y)) ||
      Number.isFinite(Number(value.z))
    ) {
      return [Number(value.x) || 0, Number(value.y) || 0, Number(value.z) || 0];
    }
    if (_s2HasOwn(value, "0") && _s2HasOwn(value, "1") && _s2HasOwn(value, "2")) {
      return [Number(value[0]) || 0, Number(value[1]) || 0, Number(value[2]) || 0];
    }
    if (Number.isFinite(Number(value.length)) && Number(value.length) >= 3) {
      return [Number(value[0]) || 0, Number(value[1]) || 0, Number(value[2]) || 0];
    }
  }

  if (typeof value === "string") {
    const parts = value.split(",").map((s) => Number(s.trim()));
    if (parts.length >= 3 && parts.every((n) => Number.isFinite(n))) {
      return [parts[0], parts[1], parts[2]];
    }
  }

  return fb;
}

function _s2SetMqttUrls(cfg) {
  const rawUrls = Array.isArray(cfg?.urls) ? cfg.urls : [];
  const list = [];
  for (const item of rawUrls) {
    const str = String(item || "").trim();
    if (str) list.push(str);
  }
  const single = String(cfg?.url || "").trim();
  if (single && !list.includes(single)) list.push(single);
  _s2MqttUrls = list;
  _s2MqttUrl = list[0] || "";
  _s2MqttUrlIndex = 0;
  _s2ConfigResolved = true;
  _s2Log("configured MQTT URL candidates:", list);
  const currT = [_s2SceneMeshTranslation.x, _s2SceneMeshTranslation.y, _s2SceneMeshTranslation.z];
  const currR = [_s2SceneMeshRotationDeg.x, _s2SceneMeshRotationDeg.y, _s2SceneMeshRotationDeg.z];
  const currS = [_s2SceneMeshScale.x, _s2SceneMeshScale.y, _s2SceneMeshScale.z];

  // Preserve previously applied mesh pose when config updates omit pose fields.
  _s2ApplyMeshPose(
    _s2HasOwn(cfg, "scene_mesh_translation") ? cfg.scene_mesh_translation : currT,
    _s2HasOwn(cfg, "scene_mesh_rotation") ? cfg.scene_mesh_rotation : currR,
    _s2HasOwn(cfg, "scene_mesh_scale") ? cfg.scene_mesh_scale : currS,
  );
}

function _s2ApplyMeshPose(translation, rotation, scale) {
  const t = _s2CoerceVec3(translation, [0, 0, 0]);
  const r = _s2CoerceVec3(rotation, [0, 0, 0]);
  const s = _s2CoerceVec3(scale, [1, 1, 1]);
  _s2SceneMeshTranslation.set(Number(t[0]) || 0, Number(t[1]) || 0, Number(t[2]) || 0);
  _s2SceneMeshRotationDeg.set(Number(r[0]) || 0, Number(r[1]) || 0, Number(r[2]) || 0);
  _s2SceneMeshScale.set(Number(s[0]) || 1, Number(s[1]) || 1, Number(s[2]) || 1);

  _s2SceneMeshEuler.set(
    THREE.MathUtils.degToRad(_s2SceneMeshRotationDeg.x),
    THREE.MathUtils.degToRad(_s2SceneMeshRotationDeg.y),
    THREE.MathUtils.degToRad(_s2SceneMeshRotationDeg.z),
  );
  _s2SceneMeshQuat.setFromEuler(_s2SceneMeshEuler);
  _s2SceneToMeshInv.compose(_s2SceneMeshTranslation, _s2SceneMeshQuat, _s2SceneMeshScale).invert();

  _s2Log(
    `scene mesh pose t=[${_s2SceneMeshTranslation.x.toFixed(3)}, ${_s2SceneMeshTranslation.y.toFixed(3)}, ${_s2SceneMeshTranslation.z.toFixed(3)}] ` +
      `r=[${_s2SceneMeshRotationDeg.x.toFixed(3)}, ${_s2SceneMeshRotationDeg.y.toFixed(3)}, ${_s2SceneMeshRotationDeg.z.toFixed(3)}] ` +
      `s=[${_s2SceneMeshScale.x.toFixed(3)}, ${_s2SceneMeshScale.y.toFixed(3)}, ${_s2SceneMeshScale.z.toFixed(3)}]`,
  );
}

function _s2DeriveWsFromApiUrl(apiUrl) {
  const base = String(apiUrl || "").trim();
  if (!base) return "";
  try {
    const parsed = new URL(base);
    const host = parsed.hostname;
    if (!host) return "";
    const secure = `wss://${host}/mqtt`;
    const insecure443 = `ws://${host}:443/mqtt`;
    // Return secure endpoint first; fallback candidates are provided by bridge config.
    return parsed.protocol === "https:" ? secure : insecure443;
  } catch {
    return "";
  }
}

function _s2SyncTrackedSubscription() {
  _s2TrackedTopic = _s2TopicForLinkedScene();
  _s2TrackedGroup.visible = _s2TrackedEnabled();

  if (!_s2TrackedEnabled()) {
    _s2Log("tracked layer inactive", {
      linkedScene: _linkedSceneUid,
      trackedObjects: _s2LayerState.trackedObjects,
    });
    _s2ClearMarks();
    _s2DropMqttClient();
    return;
  }

  if (!_s2MqttUrl && !_s2MqttUrls.length) {
    if (!_s2ConfigResolved) return;
    _s2Log("MQTT URL is not configured");
    _s2MqttAlive = false;
    _syncS2ConnectionUi();
    return;
  }

  _s2Log(`sync subscription for topic: ${_s2TrackedTopic}`);
  _s2EnsureMqttClient();
  if (!_s2MqttClient || !_s2MqttConnected) return;

  if (_s2SubscribedTopic && _s2SubscribedTopic !== _s2TrackedTopic) {
    _s2Log(`unsubscribe: ${_s2SubscribedTopic}`);
    _s2MqttClient.unsubscribe(_s2SubscribedTopic);
    _s2SubscribedTopic = "";
  }
  if (_s2TrackedTopic && _s2SubscribedTopic !== _s2TrackedTopic) {
    _s2Log(`subscribe: ${_s2TrackedTopic}`);
    _s2MqttClient.subscribe(_s2TrackedTopic);
    _s2SubscribedTopic = _s2TrackedTopic;
  }
}

// `_slamRunning` is declared near the top (AprilTag poller starts early).
let _slamProcessState = "idle"; // idle | running | stopping
let _lastSlamStateDispatch = "";
let _lastSlamStateDispatchAt = 0;
let _odomOk = true;
let _mappingEnabled = false; // Map rail toggle — off = localize only; on = grow map
let _mapModePinned = false; // user chose MAP after a localizable scan existed
let _hasRtabDb = false;
let _hasUsableRtabDb = false;
let _hasSavedMap = false;
let _hasBaselineGlb = false;
// Server-side reconstruction exists only when the manager runs a mapping service.
let _s2MappingAvailable = false;
let _mapStatusEpoch = 0;
let _mapClearing = false;
let _cloudLoaded = false;
let _backendReady = false;
let _persistReady = false;
let _captureFrameCount = 0;
let _floorCalActive = false;
let _floorCalConfirmed = false; // floor plane locked (this session or loaded from metadata)
let _lastFloorCal = null; // last status.floor_cal, so re-syncs without an argument keep the card
let _floorCalDoneMs = 0;
const _FLOOR_CAL_DONE_LINGER_MS = BACKEND_TIMING.floorConfirmationMs;
let _floorLevelNoted = ""; // last level mode we told the user about
const _FLOOR_TILT_WARN_DEG = 3.0;

/** One line describing the floor-vs-gravity result from status.floor_cal.level. */
function _floorLevelText(fc) {
  const lv = fc?.level;
  if (!lv || lv.tilt_deg == null) return "";
  const tilt = Number(lv.tilt_deg).toFixed(1);
  if (lv.mode === "sloped") return `Floor slopes ${tilt}° — up follows gravity`;
  if (lv.mode === "snapped") return `Floor level (snapped, ${tilt}° from gravity)`;
  return `Floor level — ${tilt}° from gravity`;
}

/** Tell the user once when the floor turns out sloped or clearly off-level. */
function _noteFloorLevel(fc) {
  const lv = fc?.level;
  if (!lv || lv.tilt_deg == null) return;
  const key = `${lv.mode}:${lv.tilt_deg >= _FLOOR_TILT_WARN_DEG}`;
  if (key === _floorLevelNoted) return;
  _floorLevelNoted = key;
  if (lv.mode === "sloped") {
    activityNote(
      `Floor slopes ${Number(lv.tilt_deg).toFixed(1)}° — scene up follows gravity`,
      "warning",
    );
  } else if (lv.mode === "assume_level" && lv.tilt_deg >= _FLOOR_TILT_WARN_DEG) {
    activityNote(
      `Floor tilts ${Number(lv.tilt_deg).toFixed(1)}° from gravity — on sloped ground, turn off “Assume level floor” in Settings`,
      "warning",
    );
  }
}

function _floorCalProtectsTracking() {
  return (
    _floorCalActive ||
    (_floorCalDoneMs > 0 && performance.now() - _floorCalDoneMs < _FLOOR_CAL_DONE_LINGER_MS)
  );
}

let _slamStatusMain = "SLAM: idle";
let _slamStatusLoc = "";
let _slamStatusEvent = "";
let _slamStatusEventTimer = null;
let _lastLoopClosedAt = 0;
let _loopClosureHeld = false;
let _appFullscreen = false;

const _FS_ICON_OUTWARD = `
  <svg class="icon-fs" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
    <path d="M10 10L4 4M14 10L20 4M10 14L4 20M14 14L20 20" />
    <path d="M4 9V4H9M15 4H20V9M4 15V20H9M15 20H20V15" />
  </svg>`;

const _FS_ICON_INWARD = `
  <svg class="icon-fs" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
    <path d="M4 4L10 10M20 4L14 10M4 20L10 14M20 20L14 14" />
    <path d="M10 6V10H6M14 6V10H18M10 18V14H6M14 18V14H18" />
  </svg>`;

function _syncFullscreenButton() {
  const btn = document.getElementById("btn-fullscreen");
  if (!btn) return;
  btn.innerHTML = _appFullscreen ? _FS_ICON_INWARD : _FS_ICON_OUTWARD;
  btn.title = _appFullscreen ? "Exit fullscreen" : "Enter fullscreen";
}

let _voiceListen = false;
let _voiceState = "idle";
let _voiceHeardTimer = 0;
let _lastVoiceDispatch = "";
let _lastVoiceDispatchAt = 0;
let _lastExportDispatch = "";
let _lastExportDispatchAt = 0;

function _syncVoiceButton() {
  const btn = document.getElementById("btn-voice");
  if (!btn) return;
  btn.classList.toggle("active", _voiceListen);
  btn.classList.toggle("rail-btn--processing", _voiceState === "processing");
  if (_voiceState === "error") {
    btn.title = "Voice control unavailable (no microphone or model)";
  } else if (_voiceListen) {
    btn.title = "Voice listening — tap to stop";
  } else {
    btn.title = "Voice control — tap to listen";
  }
}

let _showCameraFeed = true; // preference; only applied while STARTed (like iOS)

function _applyCameraFeedVisibility() {
  const show = !!_slamRunning && !!_showCameraFeed;
  _camCanvas.classList.toggle("hidden", !show);
  _syncDetectOverlayVisibility();
  _syncViewButtons();
}

function _setCameraVisible(on) {
  _showCameraFeed = !!on;
  _applyCameraFeedVisibility();
}

function _isCameraVisible() {
  return !!(_camCanvas && !_camCanvas.classList.contains("hidden"));
}

function _syncResetButton() {
  const btn = document.getElementById("btn-reset");
  if (!btn) return;
  if (_busyDepth > 0 || _slamProcessState === "stopping" || _slamRunning) {
    btn.disabled = true;
    btn.title = _slamRunning ? "Stop SLAM before clearing the map" : "Clear map";
    return;
  }
  const canClear =
    _hasPersistedMap() ||
    _hasBaselineGlb ||
    _hasBaselineMesh ||
    _hasRtabDb ||
    _cloudLoaded ||
    _managedMapActive;
  btn.disabled = !canClear;
  btn.title = canClear ? "Clear saved map" : "No local map to clear";
}

function _syncViewButtons() {
  const gridBtn = document.getElementById("btn-grid");
  const meshBtn = document.getElementById("btn-mesh");
  const camBtn = document.getElementById("btn-cam");
  if (gridBtn) {
    const on = !!_groundGrid?.visible;
    gridBtn.classList.toggle("active", on);
    gridBtn.title = on ? "Hide floor grid" : "Show floor grid";
  }
  if (meshBtn) {
    meshBtn.classList.toggle("active", !!_showPoints);
    meshBtn.title = _showPoints
      ? _hasBaselineMesh
        ? "Hide mesh / point cloud"
        : "Hide point cloud"
      : _hasBaselineMesh
        ? "Show mesh / point cloud"
        : "Show point cloud";
    meshBtn.disabled = false;
  }
  if (camBtn) {
    const live = !!_slamRunning;
    camBtn.disabled = !live || _busyDepth > 0;
    camBtn.classList.toggle("active", live && !!_showCameraFeed);
    if (!live) {
      camBtn.title = "Camera feed available after START";
    } else {
      camBtn.title = _showCameraFeed ? "Hide camera feed" : "Show camera feed";
    }
  }
}

/** @deprecated — kept for call sites; view rail uses GRID/MESH/CAM now. */
function _syncLayersButton() {
  _syncViewButtons();
}

function _toggleMeshControl() {
  if (_showPoints) {
    _setPointsVisible(false);
  } else {
    if (_hasBaselineMesh) _baselineView = "mesh";
    _setPointsVisible(true);
  }
  _syncViewButtons();
}

function _confirmOpen() {
  const page = document.getElementById("panel-confirm");
  return !!(page && !page.classList.contains("hidden"));
}

function onVoiceState(state) {
  _voiceState = String(state || "idle");
  if (_voiceState === "idle" || _voiceState === "error") _voiceListen = false;
  _syncVoiceButton();
}

function onVoiceHeard(payload, intentArg) {
  let text = "";
  let intent = "";
  if (payload && typeof payload === "object" && !Array.isArray(payload)) {
    text = String(payload.text || "");
    intent = String(payload.intent || "");
  } else {
    text = String(payload || "");
    intent = String(intentArg || "");
  }
  const heard = text.trim();
  const matched = intent.trim();
  const stamp = `${heard}|${matched}`;
  const now = performance.now();
  if (isDuplicateDispatchStamp(_lastVoiceDispatch, _lastVoiceDispatchAt, stamp, now)) return;
  _lastVoiceDispatch = stamp;
  _lastVoiceDispatchAt = now;
  console.warn(`Voice: ${heard} → ${matched || "unrecognized"}`);
  const el = document.getElementById("voice-heard");
  if (el) {
    if (!heard) {
      el.hidden = true;
      el.textContent = "";
    } else {
      el.hidden = false;
      el.textContent = matched ? `Heard: ${heard}` : `Heard: ${heard} (not recognized)`;
      clearTimeout(_voiceHeardTimer);
      _voiceHeardTimer = setTimeout(() => {
        el.hidden = true;
        el.textContent = "";
      }, 4000);
    }
  }
  if (matched) applyVoiceIntent(matched);
}
window.__onVoiceHeard = onVoiceHeard;

function _voiceContext() {
  return {
    slamRunning: _slamRunning,
    mappingEnabled: _mappingEnabled,
    cameraVisible: !!_showCameraFeed,
    detectionEnabled: _detectionEnabled,
    confirmOpen: _confirmOpen(),
    busy: _busyDepth > 0,
    processScanAvailable: _reconstructAvailable(),
  };
}

function _commitVoiceDispatch(result) {
  if (result.slamCommand) {
    _applySlamCommand(result.slamCommand);
    return;
  }
  if (result.ui.cameraVisible != null) _setCameraVisible(result.ui.cameraVisible);
  if (result.ui.detectionEnabled != null) {
    _detectionEnabled = !!result.ui.detectionEnabled;
    _syncDetectButton();
  }
  if (result.ui.click) document.getElementById(result.ui.click)?.click();
  if (!backend) return;
  for (const call of result.calls) {
    const fn = backend[call.method];
    if (typeof fn === "function") fn(...call.args);
  }
}

function applyVoiceIntent(intent) {
  const result = applyVoiceDispatch(_voiceContext(), intent);
  if (result.skip) {
    console.warn(
      `Voice: skipped ${intent} (${result.skip === "confirm" ? "confirm dialog open" : "busy"})`,
    );
    return;
  }
  if (!result.unhandled) {
    console.warn(`Voice: dispatch ${intent}`);
    _commitVoiceDispatch(result);
    return;
  }
  console.warn(`Voice: dispatch ${intent}`);

  switch (intent) {
    case "open_log":
      if (!isPanelOpen("log")) openPanel("log");
      break;
    case "open_scenescape":
      if (backend?.linkScene) backend.linkScene();
      break;
    case "open_settings":
      openDeviceSettings();
      break;
    case "close_panel":
      closePanel();
      break;
    case "recenter":
      recenterOnDevice();
      break;
    case "show_mesh":
      _setBaselineMeshView(true);
      _syncLayersButton();
      break;
    case "hide_mesh":
      _setBaselineMeshView(false);
      _syncLayersButton();
      break;
    case "show_points":
      _setPointsVisible(true);
      _syncLayersButton();
      break;
    case "hide_points":
      _setPointsVisible(false);
      _syncLayersButton();
      break;
    case "show_grid":
      _setGridVisible(true);
      break;
    case "hide_grid":
      _setGridVisible(false);
      break;
    case "show_boxes":
      _setDetectionBoxesVisible(true);
      break;
    case "hide_boxes":
      _setDetectionBoxesVisible(false);
      break;
    case "fullscreen":
      document.getElementById("btn-fullscreen")?.click();
      break;
    case "enter_fullscreen":
      _appFullscreen = true;
      _syncFullscreenButton();
      if (backend?.setFullscreen) backend.setFullscreen(true);
      break;
    case "exit_fullscreen":
      _appFullscreen = false;
      _syncFullscreenButton();
      if (backend?.setFullscreen) backend.setFullscreen(false);
      break;
    case "stop_listening":
      _voiceListen = false;
      if (backend?.setVoiceEnabled) backend.setVoiceEnabled(false);
      _syncVoiceButton();
      break;
    case "confirm":
      if (_confirmOpen()) document.getElementById("confirm-ok")?.click();
      break;
    case "cancel":
      if (_confirmOpen()) document.getElementById("confirm-cancel")?.click();
      break;
    default:
      break;
  }
}

function _renderSlamStatusLine() {
  const line = document.getElementById("slam-status-line");
  if (!line) return;
  let loc = _slamStatusLoc;
  if (_slamStatusEvent) {
    // Keep "Loop closed" readable: don't append it after the long reloc hint.
    loc = loc && loc.length < 24 ? `${loc} · ${_slamStatusEvent}` : _slamStatusEvent;
  }
  line.textContent = loc ? `${_slamStatusMain} · ${loc}` : _slamStatusMain;
  line.classList.toggle("loop-closed", !!_slamStatusEvent);
}

function _setSlamStatusMain(text) {
  _slamStatusMain = text;
  _renderSlamStatusLine();
}

function _setSlamStatusLoc(text) {
  _slamStatusLoc = text;
  _renderSlamStatusLine();
}

function _clearSlamStatusEvent() {
  if (_slamStatusEventTimer) {
    clearTimeout(_slamStatusEventTimer);
    _slamStatusEventTimer = null;
  }
  if (!_slamStatusEvent) return;
  _slamStatusEvent = "";
  _renderSlamStatusLine();
}

function _announceLoopClosed() {
  const now = performance.now();
  if (now - _lastLoopClosedAt < 1500) return;
  _lastLoopClosedAt = now;
  _flashLed("led-lc", 4000);
  _slamStatusEvent = "Loop closed";
  _renderSlamStatusLine();
  activityNote("Loop closed", "success");
  if (_slamStatusEventTimer) clearTimeout(_slamStatusEventTimer);
  _slamStatusEventTimer = setTimeout(() => {
    _slamStatusEventTimer = null;
    _clearSlamStatusEvent();
  }, 4000);
}

function _syncStatusDot() {
  const dot = document.getElementById("status-dot");
  if (!dot) return;
  let cls = "idle";
  if (_slamProcessState === "stopping") {
    cls = "stopping";
  } else if (_slamRunning) {
    if (_locState === "lost") cls = "lost";
    else if (_locState === "relocating") cls = "relocating";
    else if (_locState === "tracking") cls = _odomOk ? "tracking" : "warn";
    else cls = "warn";
  }
  dot.className = `status-dot ${cls}`;
  _syncStatusPills();
}

let _alignSource = "";
let _prevCtrlKind = "red";
let _prevCtrlDetail = "";

function _setStatusPill(name, kind, title) {
  const el = document.querySelector(`#status-pills [data-pill="${name}"]`);
  if (!el) return;
  el.dataset.kind = kind;
  if (title) el.title = title;
}

function _paintSysSpark(svg, samples, maxValue) {
  if (!svg) return;
  const width = 44;
  const height = 12;
  const vals = samples.length ? samples : [0];
  const top = Math.max(1e-6, maxValue);
  const points = vals.map((value, index) => {
    const x = vals.length <= 1 ? width : (width * index) / (vals.length - 1);
    const y = height - (height * Math.min(value, top)) / top;
    return [x, y];
  });
  const line = points
    .map((pt, i) => `${i === 0 ? "M" : "L"}${pt[0].toFixed(2)},${pt[1].toFixed(2)}`)
    .join(" ");
  const first = points[0];
  const last = points[points.length - 1];
  const fill = `M${first[0].toFixed(2)},${height} ${line.replace(/^M/, "L")} L${last[0].toFixed(2)},${height} Z`;
  svg.querySelector(".det-spark-fill")?.setAttribute("d", fill);
  svg.querySelector(".det-spark-line")?.setAttribute("d", line);
}

function _sysTile(name) {
  return document.querySelector(`#sys-telemetry [data-tile="${name}"]`);
}

function _applyTelemetry(t) {
  const hist = t.history || {};

  const cpu = _sysTile("cpu");
  if (cpu) {
    const v = t.cpu;
    cpu.hidden = v == null && !(hist.cpu || []).length;
    _paintSysSpark(cpu.querySelector(".det-spark"), hist.cpu || [], 100);
    cpu.querySelector(".sys-value").textContent = v == null ? "--" : `${Math.round(v)}%`;
    cpu.dataset.kind = v == null ? "" : v >= 90 ? "red" : v >= 75 ? "yellow" : "";
    cpu.title = `CPU load ${v == null ? "n/a" : Math.round(v) + "%"} (all cores)`;
  }

  const gpu = _sysTile("gpu");
  if (gpu) {
    const v = t.gpu;
    gpu.hidden = !t.gpu_available;
    _paintSysSpark(gpu.querySelector(".det-spark"), hist.gpu || [], 100);
    gpu.querySelector(".sys-value").textContent = v == null ? "--" : `${Math.round(v)}%`;
    gpu.title = `iGPU busy ${v == null ? "n/a" : Math.round(v) + "%"}`;
  }

  const temp = _sysTile("temp");
  if (temp) {
    const v = t.temp;
    temp.hidden = !t.temp_available;
    _paintSysSpark(temp.querySelector(".det-spark"), hist.temp || [], 100);
    temp.querySelector(".sys-value").textContent = v == null ? "--" : `${Math.round(v)}°`;
    temp.dataset.kind = v == null ? "" : v >= 95 ? "red" : v >= 85 ? "yellow" : "";
    temp.title = `CPU package ${v == null ? "n/a" : Math.round(v) + " °C"}`;
  }

  const bat = _sysTile("battery");
  const b = t.battery;
  if (bat) {
    if (!b || !b.present) {
      bat.hidden = true;
    } else {
      const pct = Math.max(0, Math.min(100, Number(b.percent) || 0));
      const plugged = b.state === "charging" || b.state === "full";
      bat.hidden = false;
      bat.dataset.kind = plugged || pct >= 30 ? "green" : pct >= 15 ? "yellow" : "red";
      bat.querySelector(".battery-fill")?.setAttribute("width", String((20 * pct) / 100));
      const bolt = bat.querySelector(".battery-bolt");
      if (bolt) bolt.hidden = b.state !== "charging";
      bat.querySelector(".sys-value").textContent = `${pct}%`;
      let title = `Battery ${pct}%`;
      if (b.state === "charging") title += " — charging";
      else if (b.state === "full") title += " — plugged in";
      else if (b.minutes_left != null) {
        const h = Math.floor(b.minutes_left / 60);
        const m = b.minutes_left % 60;
        title += ` — about ${h ? `${h} h ` : ""}${m} min left`;
      }
      bat.title = title;
    }
  }
}

function _aprilTagUniqueCount() {
  if (_aprilTagUniqueStore > 0) return _aprilTagUniqueStore;
  const tags = _aprilTagOverlay?.tags || [];
  const ids = new Set();
  for (const t of tags) {
    const id = t.id ?? t.tag_id;
    if (id != null) ids.add(id);
  }
  return ids.size || tags.length;
}

function _maybeAutoAlign() {
  // Tag positions and the floor are decided when the map is saved.
}

function _ctrlStatus() {
  const mqttOk = !!_s2MqttAlive || !!_s2MqttConnected;
  const linkOk = !!_linkedSceneUid;
  if (mqttOk && linkOk) return { kind: "green", detail: "" };
  if (!mqttOk && !linkOk) {
    return {
      kind: "red",
      detail: "Not linked to a scene — MQTT and camera inactive",
    };
  }
  if (!mqttOk) {
    return { kind: "yellow", detail: "MQTT disconnected" };
  }
  return { kind: "yellow", detail: "Camera not linked to the scene" };
}

function _syncStatusPills() {
  let loc = "red";
  if (_slamRunning) {
    if (_locState === "tracking" && _odomOk) loc = "green";
    else if (_locState === "lost") loc = "red";
    else loc = "yellow";
  }
  _setStatusPill("loc", loc, "Tracking health");

  let floor = "red";
  if (_floorCalConfirmed) floor = "green";
  else if (_floorCalActive) floor = "yellow";
  _setStatusPill("floor", floor, "Floor / origin lock");

  let tags = "red";
  const tagCount = _aprilTagUniqueCount();
  if (_slamRunning && _mappingEnabled) {
    if (tagCount >= 3) tags = "green";
    else if (tagCount > 0) tags = "yellow";
  }
  _setStatusPill("tags", tags, "AprilTag observations");

  const src = String(_alignSource || "");
  let align = "red";
  if (src.startsWith("apriltag")) align = "green";
  else if (_slamRunning && _mappingEnabled && tagCount >= 3) align = "yellow";
  _setStatusPill("align", align, src ? `Align: ${src}` : "AprilTag Sim(3) not locked");

  let mesh = "red";
  if (_hasBaselineGlb || _hasBaselineMesh || _cloudLoaded) {
    mesh = _slamRunning && _mappingEnabled ? "yellow" : "green";
  } else if (_slamRunning && _mappingEnabled) {
    mesh = "yellow";
  }
  _setStatusPill("mesh", mesh, "Map geometry");

  let save = "red";
  if (_hasPersistedMap()) {
    save = _slamRunning && _mappingEnabled && _floorCalConfirmed ? "yellow" : "green";
  }
  _setStatusPill("save", save, "Local snapshot");

  const ctrl = _ctrlStatus();
  _setStatusPill("ctrl", ctrl.kind, ctrl.detail || "MQTT + scene link");
  if (
    _slamRunning &&
    ctrl.kind !== "green" &&
    (ctrl.kind !== _prevCtrlKind || ctrl.detail !== _prevCtrlDetail) &&
    ctrl.detail
  ) {
    _setSlamStatusLoc(ctrl.detail);
    activityNote(ctrl.detail, ctrl.kind === "red" ? "error" : "warning");
  }
  _prevCtrlKind = ctrl.kind;
  _prevCtrlDetail = ctrl.detail;
}

/** Paint the shared bottom instruction card (floor cal + session guidance). */
function _paintInstructionOverlay({
  title,
  hint,
  progress = null,
  done = false,
  showProgress = true,
}) {
  const overlay = document.getElementById("floor-cal-overlay");
  const hintEl = document.getElementById("floor-cal-hint");
  const barEl = document.getElementById("floor-cal-bar");
  const labelEl = document.getElementById("floor-cal-label");
  const progressEl = document.getElementById("floor-cal-progress");
  if (!overlay) return;
  overlay.classList.remove("hidden");
  overlay.classList.toggle("floor-cal-overlay--done", !!done);
  overlay.classList.toggle("floor-cal-overlay--guidance", !showProgress);
  if (labelEl) labelEl.textContent = title || "";
  if (hintEl) hintEl.textContent = hint || "";
  if (progressEl) progressEl.classList.toggle("hidden", !showProgress);
  if (barEl && showProgress) {
    if (progress == null) {
      barEl.style.width = done ? "100%" : "8%";
    } else {
      barEl.style.width = `${Math.round(Math.min(1, Math.max(0, progress)) * 100)}%`;
    }
  }
}

function _hideInstructionOverlay() {
  const overlay = document.getElementById("floor-cal-overlay");
  if (!overlay) return;
  overlay.classList.add("hidden");
  overlay.classList.remove("floor-cal-overlay--done", "floor-cal-overlay--guidance");
}

function _floorCalOwnsOverlay(fc) {
  if (!_slamRunning) return false;
  const scanning = fc?.state === "scanning";
  const done = fc?.state === "done" || fc?.confirmed;
  if (scanning) return true;
  if (done && !scanning) {
    if (_floorCalDoneMs === 0) return false;
    return performance.now() - _floorCalDoneMs < _FLOOR_CAL_DONE_LINGER_MS;
  }
  return false;
}

/**
 * Session guidance via the floor-cal dialog (replaces the old upper-right
 * slam-status line). Floor calibration always wins when active.
 */
function _syncSessionGuidance(fc) {
  if (fc === undefined) fc = _lastFloorCal;
  if (_floorCalOwnsOverlay(fc)) {
    // Floor calibration is active: repaint its card rather than leaving
    // whatever the caller last drew.
    if (fc?.state === "scanning") _syncFloorCalUi(fc);
    return;
  }
  if (!_slamRunning || isGalleryOpen()) {
    _hideInstructionOverlay();
    return;
  }
  if (_mappingEnabled && _floorCalConfirmed) {
    if (_locState === "tracking") {
      _hideInstructionOverlay();
      return;
    }
    _paintInstructionOverlay({
      title: "Build the map",
      hint: "Walk the room slowly — scan walls and furniture",
      showProgress: false,
    });
    return;
  }
  if (!_mappingEnabled && (_locState === "relocating" || _locState === "lost")) {
    _paintInstructionOverlay({
      title: "Find your place",
      hint: "Aim at walls and objects you mapped, not the floor",
      showProgress: false,
    });
    return;
  }
  if (_mappingEnabled && !_floorCalConfirmed && !_floorCalActive) {
    // Waiting for floor cal to begin — keep card ready with the same prompt.
    _paintInstructionOverlay({
      title: "Set the floor",
      hint: "Tap the floor in the camera view",
      progress: 0.08,
      showProgress: true,
    });
    return;
  }
  _hideInstructionOverlay();
}

function _syncFloorCalUi(fc) {
  const overlay = document.getElementById("floor-cal-overlay");
  if (!overlay) return;
  _lastFloorCal = fc || null;

  const scanning = fc?.state === "scanning";
  const done = fc?.state === "done" || fc?.confirmed;
  const wasFloorActive = _floorCalActive;
  _floorCalActive = scanning && _slamRunning;
  if (_floorCalActive && !wasFloorActive) {
    // The tap lands on the camera image, so it has to be on screen.
    if (!_isCameraVisible()) _setCameraVisible(true);
    console.info("[floor] calibration active — showing tap prompt");
    activityNote("Tap the floor in the camera view to set the origin");
  }
  const wasConfirmed = _floorCalConfirmed;
  _floorCalConfirmed = !!fc?.confirmed;
  if (_floorCalConfirmed !== wasConfirmed) {
    _refreshGridVisibility();
    if (_floorCalConfirmed) {
      // Floor just locked — allow AprilTag auto-align to run with current tags.
      _autoAlignFailedAtCount = null;
      _maybeAutoAlign();
    } else {
      _floorLevelNoted = "";
    }
  }
  if (_floorCalConfirmed && _slamRunning) _noteFloorLevel(fc);

  if (done && !scanning && _slamRunning) {
    // Keep overlay visible briefly so the user sees "Floor locked".
    if (_floorCalDoneMs === 0) {
      _floorCalDoneMs = performance.now();
      activityNote("Floor locked — starting mapping", "success");
    }
    const linger = performance.now() - _floorCalDoneMs < _FLOOR_CAL_DONE_LINGER_MS;
    if (linger) {
      _paintInstructionOverlay({
        title: "Floor locked ✓",
        hint: _floorLevelText(fc) || "Floor locked — starting mapping…",
        progress: 1,
        done: true,
        showProgress: true,
      });
    } else {
      _syncSessionGuidance(fc);
    }
  } else if (scanning) {
    if (!_slamRunning) {
      _hideInstructionOverlay();
      return;
    }
    _floorCalDoneMs = 0;
    _paintInstructionOverlay({
      title: "Set the floor",
      hint: fc?.hint || "Tap the floor in the camera view",
      progress: scanning && fc?.confidence != null ? fc.confidence : 0.08,
      showProgress: true,
    });
  } else {
    _floorCalDoneMs = 0;
    _syncSessionGuidance(fc);
  }

  const mapBtn = document.getElementById("btn-map");
  if (mapBtn && scanning) mapBtn.disabled = true;
}

function _hasPersistedMap() {
  return _hasSavedMap || _hasUsableRtabDb || _hasBaseline;
}

function _mapPresenceFlags() {
  return { hasSavedMap: _hasSavedMap, hasUsableRtabDb: _hasUsableRtabDb };
}

function _canLocalizeOnly() {
  return hasLocalizableMap(_mapPresenceFlags());
}

function _applyMapPresenceDefaults() {
  if (_slamRunning) return;
  const next = idleMappingMode(_mapPresenceFlags(), _mappingEnabled, _mapModePinned);
  _mappingEnabled = next.mappingEnabled;
  _mapModePinned = next.pinned;
  _syncMappingModeUi();
}

function _syncMappingModeUi() {
  const mapBtn = document.getElementById("btn-map");

  if (mapBtn) {
    _setRailLabel(mapBtn, "MAP");
    mapBtn.classList.toggle("active", _mappingEnabled);
    mapBtn.title = _mappingEnabled
      ? "Mapping on — SLAM adds geometry. Tap to localize only."
      : "Mapping off — localize in the saved map. Tap to enable mapping.";
  }

  if (!_slamRunning) {
    const hint = _canLocalizeOnly()
      ? "SLAM: idle — tap START to localize"
      : "SLAM: idle — tap START to map";
    _setSlamStatusMain(hint);
  }
  _syncSessionGuidance();
}

function _applySlamCommand(command) {
  const result = applySlamCommand(
    { slamRunning: _slamRunning, mappingEnabled: _mappingEnabled },
    command,
  );
  _slamRunning = result.state.slamRunning;
  _mappingEnabled = result.state.mappingEnabled;
  _syncMappingModeUi();
  if (_mappingEnabled && (command.type === "start" || command.type === "set_mapping")) {
    _setDetectionEnabled(false);
  } else {
    _syncDetectButton();
  }
  _syncMapVisibility();
  _syncPersistenceActions();
  if (result.ui.resetReloc) {
    _relocRestartCount = 0;
    _lastRelocRestartMs = 0;
  }
  if (result.ui.status) _setSlamStatusMain(result.ui.status);
  const btn = document.getElementById("btn-slam");
  if (btn) {
    if (result.ui.slamSymbol) {
      const running = !!result.ui.slamActive || result.ui.slamSymbol === "■";
      _setRailIcon(btn, running ? _ICON_STOP : _ICON_PLAY);
      _setRailLabel(btn, running ? "STOP" : "START");
    }
    if (result.ui.slamActive != null) btn.classList.toggle("active", !!result.ui.slamActive);
    if (result.ui.slamTitle) btn.title = result.ui.slamTitle;
  }
  if (!backend) return;
  for (const call of result.calls) {
    backend[call.method](...call.args);
  }
}

function _setMappingMode(enabled) {
  _applySlamCommand({ type: "set_mapping", enabled: !!enabled });
}

function _startSlamSession(mappingEnabled) {
  _applySlamCommand({ type: "start", mapping: !!mappingEnabled });
}

function _stopSlamSession() {
  _applySlamCommand({ type: "stop" });
}

function _toggleMappingMode() {
  if (_mappingEnabled && !_canLocalizeOnly()) return;
  if (_canLocalizeOnly()) _mapModePinned = true;
  _setMappingMode(!_mappingEnabled);
}

function _reconstructAvailable() {
  return _s2MappingAvailable && _captureFrameCount >= 2 && !!_linkedSceneUid && !_slamRunning;
}

function _syncPersistenceActions() {
  const createScene = document.getElementById("btn-create-scene");
  const reconstruct = document.getElementById("btn-reconstruct");
  if (_busyDepth > 0) return;

  // Upload Map requires an available mesh; Create/Attach runs if unlinked.
  if (createScene) {
    createScene.disabled = !_hasBaselineGlb;
    createScene.title = !_hasBaselineGlb
      ? "No mesh available yet"
      : !_linkedSceneUid
        ? "Link or create a scene, then upload this mesh"
        : "Upload current mesh to linked scene";
  }
  // Reconstruct needs a captured keyframe session and a linked scene; the
  // job runs on the server and the result is reviewed there. Without a
  // mapping service on the manager the button is not offered at all.
  if (reconstruct) {
    reconstruct.hidden = !_s2MappingAvailable;
    reconstruct.disabled = !_reconstructAvailable();
    reconstruct.title = _slamRunning
      ? "Stop mapping first"
      : _captureFrameCount < 2
        ? "Map first to capture keyframes"
        : !_linkedSceneUid
          ? "Link a scene (Upload) before building a model"
          : `Build a 3D model from ${_captureFrameCount} keyframes on the server`;
  }
  _syncResetButton();
}

const camera = new THREE.PerspectiveCamera(60, 1, 0.01, 500);
// z-up world: +Z is up.  Park the orbit camera up and back along -Y looking at origin.
camera.up.set(0, 0, 1);
camera.position.set(4, -4, 3);
camera.lookAt(0, 0, 0);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.screenSpacePanning = true; // pan in screen plane — intuitive on touch
controls.zoomToCursor = true;
controls.minDistance = 0.15;
controls.maxDistance = 80;
controls.rotateSpeed = 0.9;
controls.panSpeed = 0.9;
controls.zoomSpeed = 0.9;
// Handheld input mapping. Two hardware buttons emit left/right mouse clicks:
// left-drag orbits, right-drag pans; the middle/wheel axis dollies (zoom).
controls.mouseButtons = {
  LEFT: THREE.MOUSE.ROTATE,
  MIDDLE: THREE.MOUSE.DOLLY,
  RIGHT: THREE.MOUSE.PAN,
};
// Touch screen: one finger orbits, two fingers pinch-zoom + pan.
controls.touches = {
  ONE: THREE.TOUCH.ROTATE,
  TWO: THREE.TOUCH.DOLLY_PAN,
};
// D-pad / joystick arrow keys pan the orbit pivot.
controls.listenToKeyEvents(window);
controls.keyPanSpeed = 16;

// ── Pose tracking ─────────────────────────────────────────────────────────────
// Poses arrive in the map frame (REP-103: X-forward, Y-left, Z-up) and the world
// is rendered in that same frame, so positions are used verbatim.  The only
// transform is a constant offset on the camera node: Three.js's camera looks down
// its local -Z with local +Y up, so to align that with the body's +X-forward /
// +Z-up we post-multiply the body orientation by _CAM_OFFSET.
//   camera.quaternion = q_map_body * _CAM_OFFSET
// At identity body pose this points the camera along map +X with map +Z up. ✓
const _CAM_OFFSET = new THREE.Quaternion(0.5, -0.5, -0.5, 0.5); // (x,y,z,w)

// Floor-align at save stores map_frame_align in baseline_meta.  Map points are
// transformed server-side; the rosbridge camera pose must get the same
// transform or the viewport drifts from the cloud after save/remap.
const _mapFrameAlignMat = new THREE.Matrix4();
const _mapFrameAlignIdentity = new THREE.Matrix4();
const _alignBodyMat = new THREE.Matrix4();
const _alignedBodyMat = new THREE.Matrix4();
const _alignScaleScratch = new THREE.Vector3();
const _alignPointScratch = new THREE.Vector3();
const _ONE_VEC = new THREE.Vector3(1, 1, 1);
let _mapFrameAlignActive = false;

function _syncMapAlignGroupFromMatrix() {
  // Keep the 4×4 as the source of truth.  matrixAutoUpdate + decompose can
  // flip a sign on scale and leave the mesh tilted vs the camera, which uses
  // the same matrix directly in _applyMapFrameAlignToPose.
  _mapAlignGroup.matrixAutoUpdate = false;
  _mapAlignGroup.matrix.copy(_mapFrameAlignMat);
  _mapAlignGroup.updateMatrixWorld(true);
}

function _loadMapFrameAlign(rows) {
  const prev = _mapFrameAlignActive;
  _mapFrameAlignActive = false;
  if (!rows || rows.length !== 4) {
    _mapFrameAlignMat.identity();
    _syncMapAlignGroupFromMatrix();
    if (prev) _snapCamNextOdom = true;
    return;
  }
  // rows[r][c] is the element at row r, column c of the Python 4×4 matrix.
  // THREE.Matrix4.set() takes elements in row-major order, so rows map directly.
  _mapFrameAlignMat.set(
    rows[0][0],
    rows[0][1],
    rows[0][2],
    rows[0][3],
    rows[1][0],
    rows[1][1],
    rows[1][2],
    rows[1][3],
    rows[2][0],
    rows[2][1],
    rows[2][2],
    rows[2][3],
    rows[3][0],
    rows[3][1],
    rows[3][2],
    rows[3][3],
  );
  _mapFrameAlignActive = !_mapFrameAlignMat.equals(_mapFrameAlignIdentity);
  _syncMapAlignGroupFromMatrix();
  if (_mapFrameAlignActive && !prev) {
    _onFloorAlignLoaded();
    _snapCamNextOdom = true;
  } else if (!_mapFrameAlignActive) {
    _refreshGridVisibility(); // hides grid since _mapFrameAlignActive is now false
  }
}

function _applyMapFrameAlignToPose(pos, quat) {
  if (!_mapFrameAlignActive) return;
  _alignBodyMat.compose(pos, quat, _ONE_VEC);
  _alignedBodyMat.multiplyMatrices(_mapFrameAlignMat, _alignBodyMat);
  _alignedBodyMat.decompose(pos, quat, _alignScaleScratch);
}

scene.add(new THREE.AmbientLight(0xffffff, 0.6));
const sun = new THREE.DirectionalLight(0xffffff, 1.0);
sun.position.set(5, 5, 10); // z-up: light from above
scene.add(sun);

// Map geometry (points, mesh, trajectory) lives in this group so scene-frame
// alignment can move the whole map together.
const _mapAlignGroup = new THREE.Group();
_mapAlignGroup.name = "map_align";
_mapAlignGroup.matrixAutoUpdate = false;
scene.add(_mapAlignGroup);

// Floor reference grid — lives in scene space (= display/world frame), NOT
// inside _mapAlignGroup.  The floor-cal alignment matrix maps SLAM geometry so
// that the detected floor sits at scene z=0.  The grid is always at z=0 in
// scene space and therefore always lies flat, regardless of the rotation stored
// in map_frame_align.  Hidden until floor calibration confirms alignment.
const _groundGrid = new THREE.GridHelper(40, 40, 0x556677, 0x2a3340);
_groundGrid.rotation.x = Math.PI / 2; // default GridHelper is in XZ plane; rotate to XY (z-up)
_groundGrid.visible = false;
scene.add(_groundGrid);
const _originAxes = new THREE.AxesHelper(1.0);
_originAxes.visible = false;
scene.add(_originAxes);
let _showGrid = false;

function _refreshGridVisibility() {
  // GRID rail toggle is authoritative (including while STARTed).
  _groundGrid.visible = !!_showGrid;
  _originAxes.visible = !!_showGrid;
  _syncViewButtons();
}

function _setGridVisible(on) {
  _showGrid = on;
  _refreshGridVisibility();
}

function _onFloorAlignLoaded() {
  // Called whenever a real map_frame_align is applied — reveal the grid if
  // the floor calibration has been confirmed AND SLAM is running.
  if (!_showGrid) {
    _showGrid = true;
  }
  _refreshGridVisibility();
}

let _showPoints = true;
let _aprilTagUniqueStore = 0;
let _autoAlignInFlight = false;
let _autoAlignFailedAtCount = null;

// ── Map point cloud ───────────────────────────────────────────────────────────
// Managed map layers served from /managed_map/*.bin.
// Falls back to raw /cloud_map.bin when the managed map has no data yet.
function _hexColor(hex) {
  return parseInt(hex.replace("#", ""), 16);
}

function _makePointsLayer(defaultColor, defaultOpacity, defaultSize) {
  const geo = new THREE.BufferGeometry();
  const mat = new THREE.PointsMaterial({
    color: defaultColor,
    size: defaultSize,
    sizeAttenuation: true,
    transparent: true,
    opacity: defaultOpacity,
    depthWrite: false,
  });
  const mesh = new THREE.Points(geo, mat);
  mesh.frustumCulled = false;
  mesh.visible = false;
  _mapAlignGroup.add(mesh);
  return { mesh, geo, mat };
}

let _mapColors = {
  baseline: "#4488ff",
  point_size: 0.008,
  opacity: 0.7,
};

const _baselineLayer = _makePointsLayer(0x4488ff, 0.7, 0.008);

// First-map fallback until baseline is saved (same blue as committed map).
const _mapPtsGeo = new THREE.BufferGeometry();
const _mapPtsMat = new THREE.PointsMaterial({
  color: 0x4488ff,
  size: 0.008,
  sizeAttenuation: true,
  transparent: true,
  opacity: 0.7,
  depthWrite: false,
});
const _mapPtsMesh = new THREE.Points(_mapPtsGeo, _mapPtsMat);
_mapAlignGroup.add(_mapPtsMesh);
_mapPtsMesh.visible = false;
_mapPtsMesh.frustumCulled = false;

let _managedMapActive = false;
let _hasBaseline = false;
let _lastBaseLen = 0;

// ── Baseline mesh (.glb) ──────────────────────────────────────────────────────
// The committed baseline is also stored as a true-colour .glb (Poisson surface).
// A mesh is more intuitive than a point cloud, so when one is available we show
// it as the first-class baseline and let the user toggle back to points.  The
// .glb carries map-frame (z-up) geometry, so it drops straight into the scene
// with no transform — it aligns 1:1 with the point layers.
const _glbLoader = new GLTFLoader();
let _baselineMesh = null; // THREE.Object3D root of the loaded glb, or null
let _hasBaselineMesh = false;
let _baselineView = "mesh"; // orbit shows the GLB; a live session shows points
let _loadedGlbBytes = -1; // last-loaded glb size, to detect new baselines
let _baselineGlbLoading = false;

function _disposeBaselineMesh() {
  if (!_baselineMesh) return;
  _mapAlignGroup.remove(_baselineMesh);
  scene.remove(_baselineMesh);
  _baselineMesh.traverse((obj) => {
    obj.geometry?.dispose();
    if (Array.isArray(obj.material)) obj.material.forEach((m) => m.dispose());
    else obj.material?.dispose();
  });
  _baselineMesh = null;
  _hasBaselineMesh = false;
}

async function _loadBaselineGlb(sizeHint) {
  // Skip refetch when the on-disk glb hasn't changed.
  if (_baselineGlbLoading || (sizeHint != null && sizeHint === _loadedGlbBytes)) return;
  const epoch = _mapStatusEpoch;
  _baselineGlbLoading = true;
  try {
    const buf = await _readUiData("/managed_map/baseline.glb", undefined, true);
    if (epoch !== _mapStatusEpoch || !_hasBaselineGlb) {
      _baselineGlbLoading = false;
      return;
    }
    if (buf.byteLength < 64) {
      // empty / no mesh yet
      _baselineGlbLoading = false;
      _disposeBaselineMesh();
      _loadedGlbBytes = buf.byteLength;
      _updateMeshToggle();
      _syncMapVisibility();
      return;
    }
    _glbLoader.parse(
      buf,
      "",
      (gltf) => {
        _baselineGlbLoading = false;
        if (epoch !== _mapStatusEpoch || !_hasBaselineGlb) return;
        _disposeBaselineMesh();
        _baselineMesh = gltf.scene;
        _baselineMesh.visible = false;
        _baselineMesh.traverse((obj) => {
          if (!obj.isMesh) return;
          obj.frustumCulled = false;
          const geom = obj.geometry;
          // Local scans store color on COLOR_0 and have no material. A pulled
          // scene mesh stores color in a baseColor texture. GLTFLoader's default
          // material is metallic and renders gray, so replace it — but keep the
          // texture when one is present.
          const hasColor = !!geom?.getAttribute("color");
          const oldMat = obj.material;
          const srcMat = Array.isArray(oldMat)
            ? oldMat.find((m) => m && m.map) || oldMat[0]
            : oldMat;
          const map = srcMat && srcMat.map ? srcMat.map : null;
          if (geom && !geom.getAttribute("normal")) geom.computeVertexNormals();
          obj.material = new THREE.MeshStandardMaterial({
            map,
            vertexColors: hasColor,
            color: hasColor || map ? 0xffffff : 0xb0b0b0,
            metalness: 0.0,
            roughness: 1.0,
            side: THREE.DoubleSide,
            flatShading: false,
          });
          if (Array.isArray(oldMat)) oldMat.forEach((m) => m.dispose());
          else oldMat?.dispose();
        });
        _mapAlignGroup.add(_baselineMesh);
        _hasBaselineMesh = true;
        _loadedGlbBytes = buf.byteLength;
        _updateMeshToggle();
        _syncMapVisibility();
      },
      (err) => {
        _baselineGlbLoading = false;
        console.error("baseline.glb parse error:", err);
      },
    );
  } catch (e) {
    _baselineGlbLoading = false;
    console.error("baseline.glb load:", e);
  }
}

function _updateMeshToggle() {
  _syncLayersButton();
}

function _syncViewPanelCheckboxes() {
  _syncLayersButton();
}

function _syncViewRailBadge() {
  /* ⋮ no longer tracks view-layer defaults */
}

function _setPointsVisible(on) {
  _showPoints = on;
  _syncMapVisibility();
  _syncViewButtons();
}

function _setBaselineMeshView(useMesh) {
  if (useMesh && !_hasBaselineMesh) {
    _updateMeshToggle();
    return;
  }
  _baselineView = useMesh ? "mesh" : "points";
  _syncMapVisibility();
  _syncViewButtons();
}

function _setDetectionBoxesVisible(on) {
  _detectionBoxesVisible = on;
  const boxUi = document.getElementById("toggle-detect-boxes");
  if (boxUi) boxUi.checked = on;
  _syncDetectOverlayVisibility();
  _syncViewRailBadge();
}

function _applyMapColors() {
  const sz = _mapColors.point_size ?? 0.008;
  const op = _mapColors.opacity ?? 0.7;
  _baselineLayer.mat.color.setHex(_hexColor(_mapColors.baseline));
  _baselineLayer.mat.size = sz;
  _baselineLayer.mat.opacity = op;
  _mapPtsMat.color.setHex(_hexColor(_mapColors.baseline));
  _mapPtsMat.size = sz;
  _mapPtsMat.opacity = op;
}

function _setLayerPositions(layer, buf) {
  if (!buf || buf.byteLength < 12) {
    layer.geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(0), 3));
  } else {
    const flat = new Float32Array(buf);
    const attr = layer.geo.getAttribute("position");
    if (attr && attr.array.length === flat.length) {
      attr.array.set(flat);
      attr.needsUpdate = true;
    } else {
      layer.geo.setAttribute("position", new THREE.BufferAttribute(flat, 3));
    }
  }
  layer.geo.boundingSphere = null;
}

function _setCloudPositions(buf) {
  if (!buf || buf.byteLength < 12) {
    _mapPtsGeo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(0), 3));
  } else {
    const flat = new Float32Array(buf);
    const attr = _mapPtsGeo.getAttribute("position");
    if (attr && attr.array.length === flat.length) {
      attr.array.set(flat);
      attr.needsUpdate = true;
    } else {
      _mapPtsGeo.setAttribute("position", new THREE.BufferAttribute(flat, 3));
    }
  }
  _mapPtsGeo.boundingSphere = null;
}

function _syncMapVisibility() {
  const showPts = _showPoints;
  // Localizing and mapping stay on the point cloud. The GLB is the orbit view,
  // which is only on while SLAM is stopped.
  const orbitMode = !_slamRunning && _slamProcessState !== "stopping";
  const useMesh = orbitMode && _baselineView === "mesh" && _hasBaselineMesh;
  // Point cloud visibility follows _showPoints and data presence only — never
  // localization state (lost/relocating/idle) or the Map growth toggle.
  const showBaseline = showPts && _hasBaseline && _managedMapActive;
  const showLiveCloud = showPts && _cloudLoaded;
  const showGlb = showPts && useMesh;

  if (_managedMapActive || showGlb) {
    _mapPtsMesh.visible = false;
    if (_baselineMesh) _baselineMesh.visible = showGlb;
    _baselineLayer.mesh.visible = showBaseline && !useMesh;
  } else {
    if (_baselineMesh) _baselineMesh.visible = false;
    _baselineLayer.mesh.visible = false;
    _mapPtsMesh.visible = showLiveCloud;
  }
}

// ── Resize handling ───────────────────────────────────────────────────────────
function onResize() {
  const { w, h } = _viewportSize(canvas);
  if (w <= 0 || h <= 0) return;
  _resizeCamCanvas();
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
window.addEventListener("resize", onResize);
onResize();
if (typeof ResizeObserver !== "undefined") {
  const _viewportObserver = new ResizeObserver(() => onResize());
  _viewportObserver.observe(canvas);
  _viewportObserver.observe(_camCanvas);
}

// ── Render loop ───────────────────────────────────────────────────────────────
const _targetCamPos = new THREE.Vector3();
const _targetCamQuat = new THREE.Quaternion();
const _smoothCamPos = new THREE.Vector3();
const _smoothCamQuat = new THREE.Quaternion();
let _camPoseValid = false;
let _snapCamNextOdom = false;
const _CAM_SMOOTH = 0.38;
const _CAM_SNAP_M2 = 0.12 * 0.12;

// Follow-cam vs free-look. The camera tracks the device only while SLAM is
// localized (tracking). When the system can't localize (idle / lost /
// relocating) the user gets standard orbit controls to inspect the map.
let _following = false;
const _recenterFwd = new THREE.Vector3();

const _VIEW_BTN_IDS = ["btn-recenter"];

function _updateViewControls() {
  // Recenter is only meaningful when the camera isn't auto-following the device.
  const show = !_following;
  for (const id of _VIEW_BTN_IDS) {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("hidden", !show);
  }
}

function _setFollowMode(on) {
  _following = on;
  controls.enabled = !on;
  if (!on) {
    // Entering free-look: anchor the orbit pivot ~1 m ahead of the current view
    // so the first drag rotates around what the user is already looking at.
    camera.getWorldDirection(_recenterFwd);
    controls.target.copy(camera.position).addScaledVector(_recenterFwd, 1.0);
    controls.update();
  }
  _updateViewControls();
}

function recenterOnDevice() {
  // Snap the free-look view back onto the device's last known pose. When no pose
  // is known yet, fall back to a sensible overview of the map origin.
  if (_camPoseValid) {
    camera.getWorldDirection(_recenterFwd);
    const dist = Math.min(Math.max(camera.position.distanceTo(controls.target), 1.5), 6.0);
    controls.target.copy(_targetCamPos);
    camera.position.copy(_targetCamPos).addScaledVector(_recenterFwd, -dist);
  } else {
    controls.target.set(0, 0, 0);
    camera.position.set(4, -4, 3);
  }
  controls.update();
}

function _slerpCamQuat(dst, src, t) {
  if (dst.dot(src) < 0) {
    _slerpQuatScratch.set(-src.x, -src.y, -src.z, -src.w);
    dst.slerp(_slerpQuatScratch, t);
  } else {
    dst.slerp(src, t);
  }
}
const _slerpQuatScratch = new THREE.Quaternion();

function animate() {
  requestAnimationFrame(animate);
  const wantFollow = _slamRunning && _locState === "tracking" && _camPoseValid;
  if (wantFollow !== _following) _setFollowMode(wantFollow);
  if (_following) {
    if (_smoothCamPos.distanceToSquared(_targetCamPos) > _CAM_SNAP_M2) {
      _smoothCamPos.copy(_targetCamPos);
      _smoothCamQuat.copy(_targetCamQuat);
    } else {
      _smoothCamPos.lerp(_targetCamPos, _CAM_SMOOTH);
      _slerpCamQuat(_smoothCamQuat, _targetCamQuat, _CAM_SMOOTH);
    }
    camera.position.copy(_smoothCamPos);
    camera.quaternion.copy(_smoothCamQuat);
  } else {
    controls.update();
  }
  renderer.render(scene, camera);
}
animate();

// ── QWebChannel bridge ────────────────────────────────────────────────────────
let backend = null;

let _linkedSceneUid = null;
let _linkedSceneName = null;
let _activeSceneTitle = "";

function _syncSessionSceneTitle() {
  const el = document.getElementById("session-scene-name");
  if (!el) return;
  const name = String(_linkedSceneName || _activeSceneTitle || "").trim() || "SCENE";
  el.textContent = name.toUpperCase();
  el.title = name;
}
let _s2RestAlive = false;
let _s2MqttAlive = false;

function _syncLinkSceneAction() {
  const linkBtn = document.getElementById("btn-link-scene");
  if (linkBtn) {
    linkBtn.disabled = false;
    linkBtn.title = _linkedSceneUid
      ? "Link to a different scene or remove the current link"
      : "Link this handheld to a Scenescape scene";
  }
}

function _syncS2ConnectionUi() {
  setS2ConnectionState({
    linked: !!_linkedSceneUid,
    sceneName: _linkedSceneName || "",
    sceneUid: _linkedSceneUid || "",
    published: !!_hasBaselineGlb,
    restAlive: _s2RestAlive,
    mqttAlive: _s2MqttAlive,
    mqttExpected: !!_s2LayerState?.trackedObjects,
  });
}

function onSceneLinkChanged(sceneUid, sceneName) {
  const uid = String(sceneUid || "").trim();
  const name = String(sceneName || "").trim();
  _linkedSceneUid = uid || null;
  _linkedSceneName = name || null;
  _syncSessionSceneTitle();
  if (!uid) {
    _s2RestAlive = false;
    _s2MqttAlive = false;
  }

  _syncS2ConnectionUi();

  _syncLinkSceneAction();
  void _loadS2MqttConfig();
  _s2SyncTrackedSubscription();
  _syncPersistenceActions();
}

async function _loadS2MqttConfig() {
  if (!backend?.getS2MqttConfig) return;
  const sceneUid = _linkedSceneUid;
  try {
    const cfg = await backend.getS2MqttConfig();
    if (sceneUid !== _linkedSceneUid) return;
    _s2SetMqttUrls(cfg);
    _s2TopicPrefix = String(cfg.topic_prefix || "scenescape/regulated/scene/");
    _s2SyncTrackedSubscription();
  } catch (error) {
    console.error("Could not read Scenescape MQTT configuration:", error);
  }
}

function onSceneMeshPoseChanged(sceneUid, translation, rotation, scale) {
  // Server-side cache refresh (initial fetch or CMD_SCENE_UPDATE notification).
  if (!sceneUid || sceneUid !== _linkedSceneUid) return;
  _s2ApplyMeshPose(translation, rotation, scale);
  _s2Log(`scene mesh pose updated via signal for ${sceneUid}`);
}

function setupBackend(be) {
  backend = be;
  be.slamStateChanged.connect(onSlamState);
  be.exportDone.connect(onExportDone);
  be.busyChanged.connect(onBusyChanged);
  be.logMessage.connect(onLogMessage);
  be.detectionStateChanged.connect(onDetectionState);
  if (be.fullscreenChanged) be.fullscreenChanged.connect(onFullscreenChanged);
  if (be.floorCalReady) be.floorCalReady.connect(onFloorCalReady);
  if (be.floorCalStateChanged) be.floorCalStateChanged.connect(onFloorCalStateChanged);
  if (be.sceneLinkChanged) be.sceneLinkChanged.connect(onSceneLinkChanged);
  if (be.sceneMeshPoseChanged) be.sceneMeshPoseChanged.connect(onSceneMeshPoseChanged);
  if (be.voiceStateChanged) be.voiceStateChanged.connect(onVoiceState);
  if (be.voiceHeard) be.voiceHeard.connect(onVoiceHeard);
  // Restore link state across app restarts from persisted App Settings.
  if (be.getLinkedScene) {
    Promise.resolve(be.getLinkedScene())
      .then((linked) => {
        if (linked && linked[0]) onSceneLinkChanged(linked[0], linked[1]);
      })
      .catch((error) => console.error("Could not read linked scene:", error));
  }
  _syncSessionSceneTitle();
  _syncLayersButton();
  {
    const slamBtn = document.getElementById("btn-slam");
    if (slamBtn && !slamBtn.querySelector(".rail-btn-icon svg")) {
      _setRailIcon(slamBtn, _ICON_PLAY);
      _setRailLabel(slamBtn, "START");
    }
  }
  void _loadS2MqttConfig();
  if (be.getDetectionEnabled) {
    Promise.resolve(be.getDetectionEnabled())
      .then(onDetectionState)
      .catch((error) => console.error("Could not read detection state:", error));
  }
  _backendReady = true;
  if (be.isFullscreen) {
    _appFullscreen = !!be.isFullscreen();
    _syncFullscreenButton();
  }
  _syncMappingModeUi();
  initGallery(be, {
    onEnteredSession: () => {
      _updatePersistenceStatus();
      _syncPersistenceActions();
      _syncLinkSceneAction();
      // Reload map artifacts for the newly activated scene.
      setTimeout(() => window.location.reload(), 50);
    },
  });
}

function onFullscreenChanged(enabled) {
  _appFullscreen = !!enabled;
  _syncFullscreenButton();
}

function onDetectionState(enabled) {
  _detectionEnabled = !!enabled;
  _syncDetectButton();
  if (!enabled) {
    _detectionOverlay = { detections: [], image_width: 0, image_height: 0, error: null, fps: 0 };
    _updateDetectFps(_detectionOverlay);
  }
}

function onFloorCalReady() {
  _updatePersistenceStatus();
  _setMappingMode(true);
  activityNote("Floor locked — mapping enabled", "success");
  _syncSessionGuidance();
  // map_frame_align has just been written — fetch it and show the grid.
  // The next status poll (≤400 ms) will call _loadMapFrameAlign which triggers _onFloorAlignLoaded.
}

function onFloorCalStateChanged() {
  _updatePersistenceStatus();
}

let _busyDepth = 0;
let _pendingExportResult = null;
let _exportResultTimer = null;
const _EXPORT_RESULT_MS = 4000;
const _BUSY_ACTION_IDS = [
  "btn-slam",
  "btn-map",
  "btn-create-scene",
  "btn-s2-recall",
  "btn-reconstruct",
  "btn-reset",
  "btn-grid",
  "btn-mesh",
  "btn-cam",
];

function _isCancelledExport(message) {
  return /cancell?ed/i.test(message || "");
}

function _isScenescapeExport(message) {
  const m = (message || "").toLowerCase();
  return /scenescape|linked to scene|linked and mesh|no scene linked|mapping bundle|mesh uploaded|recall/.test(
    m,
  );
}

function _exportLabel(success, message) {
  const body = (message || "").trim();
  return body ? `${success ? "OK" : "FAIL"} — ${body}` : success ? "OK" : "FAIL";
}

function _clearExportResultTimer() {
  if (_exportResultTimer) {
    clearTimeout(_exportResultTimer);
    _exportResultTimer = null;
  }
}

function _clearBusyProgress() {
  const bar = document.getElementById("busy-progress");
  const fill = document.getElementById("busy-progress-fill");
  bar?.classList.add("hidden");
  bar?.setAttribute("aria-hidden", "true");
  bar?.setAttribute("aria-valuenow", "0");
  if (fill) fill.style.width = "0%";
}

function _updateBusyProgress(message) {
  const bar = document.getElementById("busy-progress");
  const fill = document.getElementById("busy-progress-fill");
  const m = /(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)\s*MB\s*\((\d+)%\)/.exec(message || "");
  if (!m || !bar || !fill) {
    _clearBusyProgress();
    return;
  }
  const pct = Math.min(100, Number(m[3]));
  bar.classList.remove("hidden");
  bar.setAttribute("aria-hidden", "false");
  bar.setAttribute("aria-valuenow", String(pct));
  fill.style.width = `${pct}%`;
}

function _clearBusyResultMode() {
  const overlay = document.getElementById("busy-overlay");
  overlay?.classList.remove("busy-overlay--result", "busy-overlay--fail");
  overlay?.querySelector(".busy-spinner")?.classList.remove("hidden");
}

function _setBusyActionsDisabled(disabled) {
  for (const id of _BUSY_ACTION_IDS) {
    const el = document.getElementById(id);
    if (el) el.disabled = disabled;
  }
}

function _restoreActionsAfterBusy() {
  for (const id of _BUSY_ACTION_IDS) {
    const el = document.getElementById(id);
    if (el) el.disabled = false;
  }
  const slam = document.getElementById("btn-slam");
  const map = document.getElementById("btn-map");
  const link = document.getElementById("btn-link-scene");
  if (slam) slam.disabled = _slamProcessState === "stopping";
  if (map) map.disabled = _slamProcessState === "stopping";
  if (link) link.disabled = false;
  _syncMappingModeUi();
  _syncLinkSceneAction();
  _syncPersistenceActions();
  _syncViewButtons();
}

function _hideBusyOverlay() {
  _clearExportResultTimer();
  _busyDepth = 0;
  _pendingExportResult = null;
  _clearBusyResultMode();
  _clearBusyProgress();
  document.getElementById("busy-overlay")?.classList.add("hidden");
  _restoreActionsAfterBusy();
}

function _setExportStatus(success, message) {
  const label = _exportLabel(success, message);
  const s2 = document.getElementById("s2-action-status");
  const mapStatus = document.getElementById("map-status");
  const scenescape = _isScenescapeExport(message);
  if (s2 && scenescape && message) {
    s2.textContent = label;
    s2.classList.toggle("action-status--ok", success);
    s2.classList.toggle("action-status--fail", !success);
  }
  if (mapStatus && message && !scenescape) {
    mapStatus.textContent = label;
  }
}

function _presentExportResult(success, message) {
  // Result is shown on the busy overlay; do not open the old S2 side panel.
  const overlay = document.getElementById("busy-overlay");
  const msgEl = document.getElementById("busy-message");
  if (!overlay) return;
  _busyDepth = 1;
  _setBusyActionsDisabled(true);
  overlay.classList.remove("hidden");
  overlay.classList.add("busy-overlay--result");
  overlay.classList.toggle("busy-overlay--fail", !success);
  overlay.querySelector(".busy-spinner")?.classList.add("hidden");
  _clearBusyProgress();
  if (msgEl) msgEl.textContent = _exportLabel(success, message);
  _clearExportResultTimer();
  _exportResultTimer = setTimeout(() => {
    _exportResultTimer = null;
    _hideBusyOverlay();
  }, _EXPORT_RESULT_MS);
}

function onBusyChanged(active, message) {
  // Treat repeated active=true updates as status refreshes, not nested busy scopes.
  const overlay = document.getElementById("busy-overlay");
  const msgEl = document.getElementById("busy-message");
  if (!overlay) return;

  if (active) {
    _pendingExportResult = null;
    _clearExportResultTimer();
    _clearBusyResultMode();
    if (_busyDepth === 0) _busyDepth = 1;
    overlay.classList.remove("hidden");
    if (msgEl && message) msgEl.textContent = message;
    _updateBusyProgress(message || "");
    _setBusyActionsDisabled(true);
    return;
  }

  if (_pendingExportResult) {
    const result = _pendingExportResult;
    _pendingExportResult = null;
    if (_isCancelledExport(result.message)) {
      _hideBusyOverlay();
      return;
    }
    _presentExportResult(result.success, result.message);
    return;
  }

  _busyDepth = Math.max(0, _busyDepth - 1);
  if (_busyDepth === 0) _hideBusyOverlay();
}
window.__onBusyChanged = onBusyChanged;

function onExportDone(success, message) {
  const stamp = `${success ? "1" : "0"}|${message || ""}`;
  const now = performance.now();
  if (isDuplicateDispatchStamp(_lastExportDispatch, _lastExportDispatchAt, stamp, now)) return;
  _lastExportDispatch = stamp;
  _lastExportDispatchAt = now;
  const msg = (message || "").toLowerCase();
  console.warn(`Map: ${success ? "OK" : "FAIL"} — ${message}`);
  _setExportStatus(success, message);

  if (
    _autoAlignInFlight &&
    (msg.includes("align") ||
      msg.includes("tag") ||
      msg.includes("seeded") ||
      msg.includes("floor"))
  ) {
    _autoAlignInFlight = false;
    if (success) {
      _autoAlignFailedAtCount = null;
      _updatePersistenceStatus();
    } else if (
      msg.includes("lock the floor") ||
      msg.includes("floor first") ||
      msg.includes("match the scene registry")
    ) {
      // Transient — retry when floor locks or more registered tags are seen.
      _autoAlignFailedAtCount = null;
    } else {
      _autoAlignFailedAtCount = _aprilTagUniqueCount();
    }
  }

  if (success && msg.includes("cleared")) {
    _hideBusyOverlay();
    _resetMapDisplay();
    activityNote("Map cleared", "warning");
    setTimeout(() => window.location.reload(), 150);
    return;
  }
  if (_mapClearing) {
    _mapClearing = false;
    if (!success) _updatePersistenceStatus();
  }
  if (success && msg.includes("reconstructed mesh installed")) {
    _hideBusyOverlay();
    activityNote("Mesh installed", "success");
    setTimeout(() => window.location.reload(), 150);
    return;
  }
  if (success) _updatePersistenceStatus();
  _syncPersistenceActions();

  if (_isCancelledExport(message)) {
    _hideBusyOverlay();
    activityNote("Cancelled");
    return;
  }

  if (!success) {
    activityNote(message || "Action failed", "error");
  } else if (message) {
    const body = String(message).trim();
    if (body && !/cancell?ed/i.test(body)) {
      const tone = /does not keep/i.test(body) ? "warning" : "success";
      activityNote(body.length > 90 ? `${body.slice(0, 87)}…` : body, tone);
    }
  }

  if (_busyDepth > 0) {
    _pendingExportResult = { success, message };
    return;
  }
  _presentExportResult(success, message);
}
window.__onExportDone = onExportDone;

function _resetMapDisplay() {
  _hasBaseline = false;
  _hasSavedMap = false;
  _hasRtabDb = false;
  _hasUsableRtabDb = false;
  _hasBaselineGlb = false;
  _captureFrameCount = 0;
  _mapClearing = false;
  _mapStatusEpoch++;
  _baselineChecked = false;
  _committedBaseline = false;
  _mappingEnabled = false;
  _mapModePinned = false;
  _applyMapPresenceDefaults();
  _cloudLoaded = false;
  _managedMapActive = false;
  _setLayerPositions(_baselineLayer, null);
  _setCloudPositions(null);
  _baselineLayer.mesh.visible = false;
  _mapPtsMesh.visible = false;
  _disposeBaselineMesh();
  _loadedGlbBytes = -1;
  _loadMapFrameAlign(null); // this hides the grid via !_mapFrameAlignActive branch
  _showGrid = false;
  _syncFloorCalUi({ state: "idle" });
  _updateMeshToggle();
  _lastBaseLen = 0;
  _camPoseValid = false;
  const el = document.getElementById("map-status");
  if (el) el.textContent = "No saved map";
}

// ── In-app log panel ──────────────────────────────────────────────────────────
const _logLines = document.getElementById("log-lines");
const _btnLog = document.getElementById("btn-log");
const _MAX_LINES = 200;
const _LOG_STORE_KEY = "handheld.log.lines";

function _persistLogLines() {
  if (!_logLines) return;
  try {
    const lines = Array.from(_logLines.children).map((el) => ({
      cls: el.className,
      text: el.textContent || "",
    }));
    sessionStorage.setItem(_LOG_STORE_KEY, JSON.stringify(lines));
  } catch (e) {
    console.debug("log persist:", e.message);
  }
}

function _restoreLogLines() {
  if (!_logLines) return;
  try {
    const raw = sessionStorage.getItem(_LOG_STORE_KEY);
    if (!raw) return;
    const lines = JSON.parse(raw);
    if (!Array.isArray(lines) || !lines.length) return;
    _logLines.textContent = "";
    const recent = lines.slice(-_MAX_LINES);
    for (const line of recent) {
      const div = document.createElement("div");
      div.className = line?.cls || "log-line";
      div.textContent = line?.text || "";
      _logLines.appendChild(div);
    }
  } catch (e) {
    console.debug("log restore:", e.message);
  }
}

_restoreLogLines();

function onLogMessage(level, text) {
  if (!_logLines) return;
  const div = document.createElement("div");
  div.className = `log-line ${level}`;
  div.textContent = text;
  _logLines.appendChild(div);

  // Cap at _MAX_LINES
  while (_logLines.childElementCount > _MAX_LINES) {
    _logLines.removeChild(_logLines.firstChild);
  }

  // Auto-scroll if log sub-panel is open
  const logBody = document.getElementById("log-panel");
  if (logBody && isPanelOpen("log")) {
    logBody.scrollTop = logBody.scrollHeight;
  }

  // Flash the toggle button on ERROR/WARNING + bottom-left toast
  if (level === "ERROR" || level === "WARNING") {
    if (_btnLog) _btnLog.classList.add("has-errors");
    const short = String(text || "")
      .replace(/^[\w.]+:\s*/, "")
      .trim();
    // Skip high-frequency / diagnostic noise that already has dedicated UI.
    if (
      short &&
      !short.startsWith("[loc]") &&
      !short.startsWith("[js]") &&
      !/^js:\s/i.test(short) &&
      !/Accepting certificate error/i.test(short) &&
      !/Frames didn.?t arrived/i.test(short) &&
      !/Depth stream start failure/i.test(short) &&
      !/Did not receive data since 5 seconds/i.test(short) &&
      !/Mem\/UseOdomFeatures/i.test(short) &&
      !/Graph has changed/i.test(short) &&
      !/IMU Calibration is not available/i.test(short) &&
      !/re-enable the stream for the change/i.test(short) &&
      !/TF map→optical lookup failed/i.test(short) &&
      !/floor_cal: waiting/i.test(short)
    ) {
      activityNote(short, level === "ERROR" ? "error" : "warning");
    }
  }
  _persistLogLines();
}

function _savedMapReloc() {
  // Once this session has had at least one confirmed loop closure (_hadTracking),
  // require RTAB-Map to confirm any subsequent relocalization too — even in
  // mapping mode.  Without this guard, the _RELOC_TIMEOUT auto-commit (150
  // odom ticks ≈ 5 s) fires after a mid-mapping camera cover and latches the
  // wrong odom-identity pose as the map pose, causing a ghost duplicate section.
  if (_hadTracking) return true;
  // Mapping mode before the first loop closure: grow the map from live odom
  // so the follow-cam doesn't freeze during the very first scan pass when
  // there is nothing to relocalize against yet.
  if (_mappingEnabled) return false;
  return _hasSavedMap || _hasUsableRtabDb;
}

function onSlamState(state) {
  const stamp = String(state || "");
  const now = performance.now();
  if (isDuplicateDispatchStamp(_lastSlamStateDispatch, _lastSlamStateDispatchAt, stamp, now))
    return;
  _lastSlamStateDispatch = stamp;
  _lastSlamStateDispatchAt = now;

  const btn = document.getElementById("btn-slam");
  const btnMap = document.getElementById("btn-map");

  _slamProcessState = state;
  _slamRunning = state === "running";
  if (!_slamRunning) {
    _aprilTagOverlay = { tags: [], image_width: 0, image_height: 0 };
    _aprilTagUniqueStore = 0;
  }
  _syncDetectButton();
  _refreshGridVisibility();
  _syncLayersButton();
  _syncPersistenceActions();

  if (state === "running") {
    _setSlamStatusMain(_mappingEnabled ? "SLAM: mapping…" : "SLAM: locating…");
    _setRailIcon(btn, _ICON_STOP);
    _setRailLabel(btn, "STOP");
    btn.title = "Stop SLAM";
    btn.classList.add("active");
    btn.disabled = false;
    btnMap.disabled = false;
    _showCameraFeed = true;
    _applyCameraFeedVisibility();
    _setGridVisible(true);
    _autoAlignFailedAtCount = null;
    _haveMapToOdom = false;
    _hadTracking = false;
    _loopClosureHeld = false;
    _clearSlamStatusEvent();
    _camPoseValid = false;
    _odomOk = true;
    _lostCount = 0;
    _goodCount = 0;
    _relocCount = 0;
    _lastGoodOdomMs = performance.now();
    _slamStartMs = performance.now();
    _updateViewControls();
    _setLocState("lost");
    _updatePersistenceStatus();
    _syncPersistenceActions();
    activityNote(_mappingEnabled ? "Starting mapping" : "Starting localization");
    _syncSessionGuidance();
  } else if (state === "stopping") {
    _setSlamStatusMain("SLAM: stopping…");
    btn.disabled = true;
    btnMap.disabled = true;
    _syncResetButton();
    _syncViewButtons();
    activityNote("Stopping…");
  } else {
    _setRailIcon(btn, _ICON_PLAY);
    _setRailLabel(btn, "START");
    btn.title = _canLocalizeOnly() ? "Start localization in saved map" : "Start SLAM mapping";
    btn.classList.remove("active");
    btn.disabled = false;
    btnMap.disabled = false;
    _applyCameraFeedVisibility();
    _syncMappingModeUi();
    _updatePersistenceStatus();
    _syncPersistenceActions();
    _setLocState("idle");
    _hideInstructionOverlay();
    // animate() sees SLAM stopped and hands control back to OrbitControls,
    // re-seeding the orbit pivot ahead of the last device pose.
  }
  _syncStatusDot();
  _syncMapVisibility();
}
window.__onSlamState = onSlamState;
// Python-side user notices (handheld.ui.notify.user_notice) → toast.
window.__onUserNotice = (text, tone) => activityNote(String(text || ""), tone || "info");

function _frameOrbitThumbnail() {
  if (!_baselineMesh) return;
  _baselineMesh.updateWorldMatrix(true, true);
  const box = new THREE.Box3().setFromObject(_baselineMesh);
  if (box.isEmpty()) return;
  const center = box.getCenter(new THREE.Vector3());
  const size = box.getSize(new THREE.Vector3());
  const radius = Math.max(size.length() * 0.9, 2.5);
  const yaw = 0.7;
  const pitch = 0.55;
  const cosPitch = Math.cos(pitch);
  camera.up.set(0, 0, 1);
  camera.position.set(
    center.x + radius * cosPitch * Math.sin(yaw),
    center.y - radius * cosPitch * Math.cos(yaw),
    center.z + radius * Math.sin(pitch),
  );
  controls.target.copy(center);
  camera.lookAt(center);
  camera.updateMatrixWorld();
}

function _canvasJpeg(src, maxW, quality) {
  const scale = Math.min(1, maxW / Math.max(src.width, 1));
  const out = document.createElement("canvas");
  out.width = Math.max(1, Math.round(src.width * scale));
  out.height = Math.max(1, Math.round(src.height * scale));
  const ctx = out.getContext("2d");
  if (!ctx) return "";
  ctx.drawImage(src, 0, 0, out.width, out.height);
  return out.toDataURL("image/jpeg", quality);
}

async function _captureSceneThumbnail() {
  if (!_hasBaselineMesh || !renderer) return;
  _syncMapVisibility();
  const prevPos = camera.position.clone();
  const prevQuat = camera.quaternion.clone();
  const prevTarget = controls.target.clone();
  _frameOrbitThumbnail();
  renderer.render(scene, camera);
  const jpeg = _canvasJpeg(renderer.domElement, 640, 0.82);
  camera.position.copy(prevPos);
  camera.quaternion.copy(prevQuat);
  controls.target.copy(prevTarget);
  controls.update();
  renderer.render(scene, camera);
  if (!jpeg || !backend?.saveSceneThumbnail) return;
  const ret = backend.saveSceneThumbnail(jpeg);
  if (ret != null && typeof ret.then === "function") await ret;
}
window.__captureSceneThumbnail = _captureSceneThumbnail;

function _updatePersistenceStatus() {
  _syncDataActivity();
  _dataActivity.refresh("status");
}

_dataActivity.addPoll("status", {
  read: (signal) => _readUiData("/managed_map/status.json", signal),
  apply(st) {
    if (_mapClearing) return;
    _mapDataSignature = JSON.stringify([
      st.baseline,
      st.session,
      st.has_baseline,
      st.baseline_points,
      st.has_baseline_glb,
      st.baseline_glb_bytes,
      st.rtabmap_db_bytes,
    ]);

    // Update event LEDs (loop closure, bundle adjustment)
    if (st.events) {
      if (st.events.loop_closure_count > _prevLoopClosureCount) {
        _announceLoopClosed();
        _prevLoopClosureCount = st.events.loop_closure_count;
      }
      if (st.events.bundle_adjustment_count > _prevBundleAdjustmentCount) {
        _flashLed("led-ba");
        _prevBundleAdjustmentCount = st.events.bundle_adjustment_count;
      }
      const wmEmpty = !!st.events.working_memory_empty;
      if (wmEmpty !== _workingMemoryEmpty) {
        _workingMemoryEmpty = wmEmpty;
        if (_locState === "relocating") _applyRelocatingStatus();
      }
    }

    _hasSavedMap =
      !!(st.has_baseline && (st.baseline_points || 0) > 0) ||
      !!(st.has_session && (st.session?.point_count || 0) > 0);
    _committedBaseline = !!st.has_baseline;
    _hasBaselineGlb = !!st.has_baseline_glb;
    _hasRtabDb = !!st.has_rtabmap_db;
    _hasUsableRtabDb = !!st.has_usable_rtabmap_db;
    _captureFrameCount = st.capture_frame_count || 0;
    _syncFloorCalUi(st.floor_cal);
    const linkedSceneUid = st.scenescape?.linked_scene_uid || "";
    const linkedSceneName = st.scenescape?.linked_scene_name || "";
    const scenescapeUrl = st.scenescape?.url || "";
    const prevLinkedSceneUid = _linkedSceneUid;
    const prevLinkedSceneName = _linkedSceneName;
    _linkedSceneUid = linkedSceneUid || null;
    _linkedSceneName = linkedSceneName || null;
    _activeSceneTitle = String(st.active_scene_title || "");
    _syncSessionSceneTitle();
    if (!_s2MqttUrls.length && scenescapeUrl) {
      const wsUrl = _s2DeriveWsFromApiUrl(scenescapeUrl);
      if (wsUrl) _s2SetMqttUrls({ url: wsUrl, urls: [wsUrl] });
    }
    _syncS2ConnectionUi();
    if (prevLinkedSceneUid !== _linkedSceneUid || prevLinkedSceneName !== _linkedSceneName) {
      if (_linkedSceneUid && backend?.getS2SceneMeshPose) {
        const sceneUid = _linkedSceneUid;
        Promise.resolve(backend.getS2SceneMeshPose(sceneUid))
          .then((pose) => {
            if (sceneUid !== _linkedSceneUid) return;
            _s2ApplyMeshPose(
              pose.scene_mesh_translation,
              pose.scene_mesh_rotation,
              pose.scene_mesh_scale,
            );
          })
          .catch((error) => console.error("Could not read scene mesh pose:", error));
      }
      _s2SyncTrackedSubscription();
    }
    _loadMapFrameAlign(st.baseline?.map_frame_align);
    _alignSource = String(st.baseline?.align_source || "");
    if (st.has_baseline_glb) {
      _loadBaselineGlb(st.baseline_glb_bytes); // (re)loads only when size changes
    } else if (_hasBaselineMesh) {
      _disposeBaselineMesh();
      _loadedGlbBytes = -1;
      _updateMeshToggle();
      _syncMapVisibility();
    }
    const el = document.getElementById("map-status");
    if (el) {
      const n = st.baseline_points || 0;
      if (st.has_baseline && n > 0) {
        el.textContent = `Saved v${st.baseline.version} · ${n} pts`;
      } else if (st.has_baseline_glb && st.baseline?.source === "mapping_service") {
        el.textContent = `Reconstructed v${st.baseline.version || "?"}`;
      } else if (st.has_session && (st.session?.point_count || 0) > 0) {
        el.textContent = `Downloaded v${st.session.version} · ${st.session.point_count} pts`;
      } else if (_captureFrameCount >= 2) {
        el.textContent = `Captured ${_captureFrameCount} keyframes — ready to process`;
      } else if (_captureFrameCount > 0) {
        el.textContent = `Captured ${_captureFrameCount} keyframe(s) — scan more before processing`;
      } else {
        el.textContent = "No saved map";
      }
    }
    if (!_persistReady) _persistReady = true;
    if (_slamRunning) _syncMappingModeUi();
    else _applyMapPresenceDefaults();
    _syncPersistenceActions();
    _syncStatusPills();
    _syncDataActivity();
  },
});
_syncPersistenceActions();
_syncViewButtons();
_applyCameraFeedVisibility();

// Buttons
document.getElementById("btn-slam").addEventListener("click", () => {
  if (!backend) return;
  if (_slamRunning) {
    _requestStopSlam();
  } else {
    _startSlamSession(_mappingEnabled);
  }
});

function _requestStopSlam() {
  // Mapping sessions always confirm Save vs Discard (parity with iOS).
  if (_mappingEnabled && _floorCalConfirmed) {
    const hasPrior = _hasPersistedMap();
    showRailConfirm({
      title: "Save map?",
      message: hasPrior
        ? "Save map? Updates the local snapshot with this scan. Discard keeps the previous map."
        : "Save map? Stores this scan on the device. Discard throws it away.",
      confirmLabel: "Save",
      cancelLabel: "Discard",
      destructive: false,
      onConfirm: () => {
        if (typeof backend.stopMapping === "function") {
          backend.stopMapping();
        } else {
          _stopSlamSession();
        }
      },
      onCancel: () => {
        _stopSlamSession();
      },
    });
    return;
  }
  _stopSlamSession();
}

document.getElementById("btn-map").addEventListener("click", () => {
  _toggleMappingMode();
});

_syncMappingModeUi();
_syncViewPanelCheckboxes();
_updateMeshToggle();
_updateViewControls(); // SLAM starts idle → free-look controls visible

// Mode-overloaded layers: STARTed → points; orbit → mesh
document.getElementById("btn-grid")?.addEventListener("click", (ev) => {
  _setGridVisible(!_showGrid);
  ev.currentTarget.blur();
});

document.getElementById("btn-mesh")?.addEventListener("click", (ev) => {
  _toggleMeshControl();
  ev.currentTarget.blur();
});

document.getElementById("btn-cam")?.addEventListener("click", (ev) => {
  if (!_slamRunning) return;
  _setCameraVisible(!_showCameraFeed);
  ev.currentTarget.blur();
});

// Object detection toggle
document.getElementById("btn-detect").addEventListener("click", (ev) => {
  _setDetectionEnabled(!_detectionEnabled);
  ev.currentTarget.blur();
});

document.getElementById("btn-fullscreen")?.addEventListener("click", (ev) => {
  if (backend && backend.toggleFullscreen) {
    backend.toggleFullscreen();
  } else {
    // Browser-only development fallback.
    _appFullscreen = !_appFullscreen;
    _syncFullscreenButton();
  }
  ev.currentTarget.blur();
});
_syncFullscreenButton();

document.getElementById("btn-voice")?.addEventListener("click", (ev) => {
  if (!backend?.setVoiceEnabled) return;
  _voiceListen = !_voiceListen;
  backend.setVoiceEnabled(_voiceListen);
  _syncVoiceButton();
  ev.currentTarget.blur();
});
_syncVoiceButton();

document.getElementById("btn-link-scene").addEventListener("click", () => {
  if (backend) backend.linkScene();
});

_syncLinkSceneAction();

document.getElementById("btn-create-scene").addEventListener("click", async () => {
  if (!backend) return;
  const upload = () => {
    if (typeof backend.publishSceneWithOptions === "function") {
      backend.publishSceneWithOptions(true);
    } else {
      backend.publishScene();
    }
  };
  const planFn = backend.getSceneMapPlan;
  let plan = {};
  try {
    plan = typeof planFn === "function" ? planFn() || {} : {};
    if (plan != null && typeof plan.then === "function") plan = await plan;
    plan = plan || {};
  } catch (e) {
    console.warn("getSceneMapPlan failed", e);
  }
  if (!plan.ok || !plan.has_map) {
    showRailConfirm({
      title: "Upload map?",
      message: "Upload this device's saved mesh and mapping artifacts to Scenescape?",
      confirmLabel: "Upload",
      onConfirm: upload,
    });
    return;
  }
  showRailConfirm({
    title: "Scene already has a mesh",
    message:
      "Upload this device's mesh as the shared scene mesh, or download the existing mesh and place it in this map.",
    confirmLabel: "Upload",
    secondaryLabel: "Download",
    destructive: false,
    onConfirm: upload,
    onSecondary: () => {
      if (typeof backend.pullSceneGlb === "function") {
        backend.pullSceneGlb();
      }
    },
  });
});

document.getElementById("btn-s2-recall").addEventListener("click", () => {
  if (!backend) return;
  showRailConfirm({
    title: "Download map?",
    message: "Replace the local SLAM map and baseline with the shared scene map?",
    confirmLabel: "Download",
    onConfirm: () => backend.recallMap(),
  });
});

document.getElementById("btn-reconstruct")?.addEventListener("click", () => {
  if (!backend?.reconstructScene) return;
  showRailConfirm({
    title: "Build a 3D model on the server?",
    message: `Upload ${_captureFrameCount} keyframes with poses to the linked scene and start a world-model build. The result appears in Scenescape as a candidate map for you to review; the current map is not replaced.`,
    confirmLabel: "Build",
    onConfirm: () => backend.reconstructScene(),
  });
});

document.getElementById("btn-reset")?.addEventListener("click", () => {
  if (!backend) return;
  showRailConfirm({
    title: "Clear saved map?",
    message: "Delete the local map, baseline, and SLAM database? This cannot be undone.",
    confirmLabel: "Clear",
    destructive: true,
    onConfirm: () => {
      _mapClearing = true;
      _mapStatusEpoch++;
      const el = document.getElementById("map-status");
      if (el) el.textContent = "No saved map";
      backend.clearMap();
    },
  });
});

document.getElementById("btn-close").addEventListener("click", () => {
  showRailConfirm({
    title: "Close scene?",
    message: "Return to the Scenes gallery? SLAM must be stopped.",
    confirmLabel: "Close",
    destructive: false,
    onConfirm: async () => {
      if (!(await closeToGallery())) {
        console.warn("Could not close to gallery — is SLAM still running?");
      }
    },
  });
});

initRailUi({
  onS2LayerChange: (layers) => {
    _s2LayerState = {
      ..._s2LayerState,
      ...(layers || {}),
    };
    _s2SyncTrackedSubscription();
  },
});

_s2LayerState = { ..._s2LayerState, ...getS2LayerState() };
_s2SyncTrackedSubscription();
_syncViewPanelCheckboxes();
_syncDetectionBoxesRow();
_syncLayersButton();

const appConfig = _readUiData("/app_config.json");

// Initialise QWebChannel (injected by Qt)
if (typeof qt !== "undefined") {
  new QWebChannel(qt.webChannelTransport, (ch) => setupBackend(ch.objects.backend));
} else {
  appConfig
    .then((cfg) => {
      const port = Number(cfg?.webchannel_port);
      if (!Number.isInteger(port) || port < 1) {
        throw new Error("API WebSocket endpoint is not configured");
      }
      const script = document.createElement("script");
      script.src = "/qwebchannel.js";
      script.onload = () => {
        const socket = new WebSocket(`ws://${location.hostname}:${port}`);
        window.__handheldApiSocket = socket;
        socket.onopen = () =>
          new QWebChannel(socket, (channel) => {
            setupBackend(channel.objects.backend);
          });
        socket.onerror = () => console.error("API WebSocket connection failed");
      };
      script.onerror = () => console.error("Could not load the Qt WebChannel client");
      document.head.appendChild(script);
    })
    .catch((error) => console.error("API server connection failed:", error));
}

// ── rosbridge — map→base camera pose (composed from /tf + /odom) ─────────────
const _ROS_PORT_DEFAULT = 9090;
let _ROS_WS = `ws://127.0.0.1:${_ROS_PORT_DEFAULT}`;
let _rosWs = null;
let _rosFailCount = 0;
let _rosEverConnected = false;
// Latest map→odom transform from rtabmap's /tf (corrected on every loop
// closure).  Composed with the per-frame odom→base pose from /odom to give the
// true map-frame camera pose that relocalizes the instant rtabmap re-matches.
const _mapToOdomPos = new THREE.Vector3();
const _mapToOdomQuat = new THREE.Quaternion();
let _haveMapToOdom = false;

function _tfFrame(name) {
  return String(name || "").replace(/^\//, "");
}
// Reused each /odom frame — avoid per-tick Quaternion allocations (camera jank).
const _odomPos = new THREE.Vector3();
const _odomQuat = new THREE.Quaternion();
const _mapPos = new THREE.Vector3();
const _mapQuat = new THREE.Quaternion();

// ── Localization state machine ────────────────────────────────────────────────
// "idle"       — SLAM not running
// "tracking"   — odom good + position confirmed (green LED)
// "lost"       — odom lost / camera blocked (red LED; cloud stays visible)
// "relocating" — odom recovered, awaiting map→odom correction (amber LED)
let _locState = "idle";
let _hadTracking = false; // true once we've been in "tracking" this session
let _lostCount = 0; // bad-odom tick accumulator; decays 1/tick on good frames
let _goodCount = 0; // consecutive good ticks while "lost" (recovery gate)
let _relocCount = 0; // /odom ticks since entering "relocating" (timeout)
let _lastGoodOdomMs = 0; // performance.now() of the last GOOD /odom_info frame
// Relocalization commit: a loop closure (/info) fires ~500 ms BEFORE rtabmap's
// corrected map→odom lands on /tf.  Flipping to "tracking" on the loop-closure
// signal alone would show the stale pre-cover pose (mislabelled "Localized")
// during that gap.  Instead we stay "Relocating…" until the correction is in
// hand — detected as the map→odom jump on /tf, or a short timeout fallback for
// the barely-moved case where the correction is too small to detect.
let _awaitCorrection = false; // true after loop closure, waiting for map→odom fix
let _loopMs = 0; // performance.now() when the loop closure fired
const _RELOC_JUMP_M2 = 0.02 * 0.02; // map→odom shift (m²) that counts as the correction
// Wait longer for the corrected map→odom transform before timing out.  700 ms
// was too short: a correctly-computed correction could arrive just after the
// timeout, causing the system to commit at the stale (potentially wrong) pose.
const _RELOC_MAX_WAIT_MS = 2000;
const _LOST_DEBOUNCE = 5; // net bad ticks to enter "lost" (≈500 ms with no good frames)
// Require more consecutive good frames before declaring recovery.  The previous
// value of 3 let a brief feature burst after an uncover/move sequence commit
// a wrong pose.  8 ticks (≈800 ms at 10 Hz odom_info) means the odometry must
// be stable for nearly a second of clean tracking before we accept the new pose.
const _GOOD_DEBOUNCE = 8;
const _RELOC_TIMEOUT = 150; // ticks — only used for first-time mapping (no saved map)
// Watchdog: if no GOOD odom frame arrives for this long while "tracking", go
// "lost".  This is the reliable detector — it fires whether rgbd_odometry stops
// publishing entirely during a blackout OR keeps publishing coasted frames with
// low inliers.  Tick-counting alone misses the "stops publishing" case (no ticks
// => no accumulation), which is why brief covers showed "Localized" instantly.
const _LOST_TIMEOUT_MS = 600;
// Minimum RANSAC inliers for a frame to count as "good" visual ODOMETRY.
// This must match the odometry node's Vis/MinInliers (50 in slam.launch.py).
// Detecting occlusion via inlier count (not OdomInfo.lost) is essential:
// Odom/GuessMotion=true + F2M let rgbd_odometry COAST through a brief cover
// by extrapolating motion and re-matching its rolling local map, so .lost
// stays false even when the camera sees nothing.  inliers collapses to ~0
// during occlusion regardless, making it the reliable occlusion signal.
//
// Note: the SLAM node's Vis/MinInliers (loop closure pre-alignment) is set
// to 20 — intentionally lower than odometry because cold-start loop closure
// matches a single stored keyframe from an arbitrary viewpoint and cannot
// reliably produce 50 inliers.  ICP is the accuracy gate for loop closure.
// These are separate nodes with separate parameter scopes; keeping this value
// at 50 matches the ODOMETRY node only, not the SLAM/loop-closure node.
const _MIN_INLIERS = 50;

// ── Relocalization stall auto-recovery ──────────────────────────────────────
// Rarely, rtabmap fails to fire a loop closure even while panning a clearly
// mapped area, leaving the device stuck on "Relocating…" indefinitely (there is
// deliberately no commit timeout for saved-map reloc).  The proven manual fix
// is to stop and restart SLAM, which reloads the saved map into Working Memory
// so loop closure can match again.  This watchdog automates that recovery,
// bounded so it can never loop: it fires only when the camera is uncovered and
// actively tracking features (fresh good odom) yet nothing has committed for
// _RELOC_STALL_MS, and at most _RELOC_MAX_RESTARTS times per stuck episode.
let _relocatingSinceMs = 0;
let _relocRestartCount = 0;
let _lastRelocRestartMs = 0;
let _workingMemoryEmpty = false;
let _odomFromOriginM = 0;
const _RELOC_STALL_MS = 30000; // good-odom time in "relocating" before recovery
const _RELOC_RESTART_COOLDOWN_MS = 40000; // min gap between auto-restarts
const _RELOC_MAX_RESTARTS = 2; // give up (and warn) after this many
const _PROX_SETTLE_MS = 1500; // ignore proximity right after a reset
const _PROX_MIN_ORIGIN_M = 0.4; // odom must have left the reset origin
const _PROX_ODOM_FRESH_MS = 600; // last good odom must still be live
let _slamStartMs = 0; // performance.now() when SLAM last transitioned to "running"

function _relocatingStatusText() {
  if (_workingMemoryEmpty) return "Saved map did not load — stop and start again";
  return "Scanning for location — aim at walls and objects you mapped, not the floor";
}

function _applyRelocatingStatus() {
  const text = _relocatingStatusText();
  _setSlamStatusLoc(text);
  activityNote(
    _workingMemoryEmpty ? text : "Scanning for location…",
    _workingMemoryEmpty ? "error" : "warning",
  );
}

function _setLocState(s) {
  if (_locState === s) return;
  console.info(`[loc] ${_locState} → ${s}`); // visible in log panel for diagnosis
  _locState = s;
  if (backend && backend.setLocState) backend.setLocState(s);
  // Leaving "relocating" by any path other than a confirmed correction (e.g.
  // dropping back to "lost") cancels the pending relocalization commit.
  if (s !== "tracking") {
    _awaitCorrection = false;
    if (s === "lost" || s === "relocating") _camPoseValid = false;
  }
  if (s === "relocating") _relocatingSinceMs = performance.now();
  if (s === "idle") {
    _setSlamStatusLoc("");
    _clearSlamStatusEvent();
  } else {
    _setSlamStatusLoc(
      {
        tracking: "Localized",
        lost: "Lost",
        relocating: _relocatingStatusText(),
      }[s],
    );
  }
  if (s === "tracking") {
    _hadTracking = true;
    if (_slamRunning) {
      activityNote(_mappingEnabled ? "Localized — mapping" : "Localized", "success");
    }
  } else if (s === "relocating") {
    activityNote(
      _workingMemoryEmpty ? _relocatingStatusText() : "Scanning for location…",
      _workingMemoryEmpty ? "error" : "warning",
    );
  } else if (s === "lost" && _slamRunning && !_mappingEnabled) {
    activityNote("Lost tracking — keep scanning", "warning");
  }
  _syncMapVisibility();
  _syncStatusDot();
  _syncSessionGuidance();
}

function _noteVisualTracking(visualOk) {
  if (!_slamRunning) return;
  if (_floorCalProtectsTracking()) {
    _lostCount = 0;
    _goodCount = 0;
    _lastGoodOdomMs = performance.now();
    return;
  }
  if (visualOk) _lastGoodOdomMs = performance.now();
  if (!visualOk) {
    _goodCount = 0;
    _lostCount++;
    if ((_locState === "tracking" || _locState === "relocating") && _lostCount >= _LOST_DEBOUNCE) {
      _lostCount = 0;
      _setLocState("lost");
    }
    return;
  }
  _lostCount = Math.max(0, _lostCount - 1);
  if (_locState === "lost") {
    _goodCount++;
    if (_goodCount >= _GOOD_DEBOUNCE) {
      _goodCount = 0;
      if (_savedMapReloc()) {
        _relocCount = 0;
        _setLocState("relocating");
      } else {
        _setLocState("tracking");
      }
    }
  } else if (_locState === "relocating") {
    _goodCount = 0;
    _relocCount++;
    if (_relocCount >= _RELOC_TIMEOUT && !_savedMapReloc()) {
      _commitRelocated();
    }
  } else {
    _goodCount = 0;
  }
}

// Commit a confirmed relocalization: the corrected map→odom is now in hand so
// the composed camera pose will be right, and we can honestly show "Localized".
function _commitRelocated() {
  _awaitCorrection = false;
  _lostCount = 0;
  _goodCount = 0;
  _relocCount = 0;
  _relocRestartCount = 0; // success — reset the auto-recovery budget
  _setLocState("tracking");
}

function _armRelocCommit(reason) {
  if (_awaitCorrection) return;
  console.info(`[loc] ${reason} → awaiting map→odom correction`);
  _awaitCorrection = true;
  _loopMs = performance.now();
}

function _connectRosbridge() {
  if (_rosWs) {
    try {
      _rosWs.close();
    } catch {
      /* ignore */
    }
    _rosWs = null;
  }
  const ws = new WebSocket(_ROS_WS);
  _rosWs = ws;
  ws.onopen = () => {
    _rosEverConnected = true;
    console.warn("[rosbridge] connected");
    // /tf — rtabmap publishes the map→odom transform here and corrects it on
    // every loop closure.  Composing it with the per-frame odom→base pose from
    // /odom yields the true map-frame camera pose, which jumps to the right
    // place the instant rtabmap relocalizes.  (rtabmap does NOT publish a
    // usable /global_pose in mapping mode, so the camera must be built from
    // the TF chain instead.)
    ws.send(
      JSON.stringify({
        op: "subscribe",
        topic: "/tf",
        type: "tf2_msgs/msg/TFMessage",
        throttle_rate: 33, // ~30 Hz
      }),
    );
    // /odom — covariance quality indicator (dot colour) + odom→base pose
    ws.send(
      JSON.stringify({
        op: "subscribe",
        topic: "/odom",
        type: "nav_msgs/msg/Odometry",
        throttle_rate: 33,
      }),
    );
    // /odom_info — OdomInfo::lost is the definitive visual-tracking signal.
    // IMU pre-integration keeps /odom covariance low even when the camera is
    // physically blocked; OdomInfo::lost is explicitly set when the visual
    // inlier count drops below Vis/MinInliers=20, regardless of IMU state.
    ws.send(
      JSON.stringify({
        op: "subscribe",
        topic: "/odom_info",
        type: "rtabmap_msgs/msg/OdomInfo",
        throttle_rate: 100,
      }),
    );
    // /info — rtabmap_msgs/Info: loop_closure_id > 0 when rtabmap confirms the
    // current global position via loop closure.  Primary trigger for
    // relocating → tracking so the camera only unfreezes on confirmed re-localization
    // (not just after a fixed timeout, which would accept a wrong odom-extrapolated pose).
    ws.send(
      JSON.stringify({
        op: "subscribe",
        topic: "/info",
        type: "rtabmap_msgs/msg/Info",
        throttle_rate: 100,
      }),
    );
  };

  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);

    if (msg.topic === "/info") {
      // Appearance loop closure is the reliable match. Proximity is spatial:
      // right after an odom reset the pose is at the origin, so a proximity
      // hit there localizes to the wrong place. Accept it only once this
      // relocalization has settled, odometry has walked off that origin, and
      // the last good odom sample is still fresh.
      const loopId = msg.msg.loop_closure_id ?? 0;
      const proxId = msg.msg.proximity_detection_id ?? 0;
      if (loopId > 0) {
        if (!_loopClosureHeld) {
          _loopClosureHeld = true;
          if (_slamRunning) _announceLoopClosed();
        }
        if (_slamRunning && _locState === "relocating") {
          _armRelocCommit(`loop_closure_id=${loopId}`);
        }
      } else {
        _loopClosureHeld = false;
        const settled = performance.now() - _relocatingSinceMs >= _PROX_SETTLE_MS;
        const offOrigin = _odomFromOriginM > _PROX_MIN_ORIGIN_M;
        const odomFresh = performance.now() - _lastGoodOdomMs < _PROX_ODOM_FRESH_MS;
        if (
          proxId > 0 &&
          _slamRunning &&
          _locState === "relocating" &&
          settled &&
          offOrigin &&
          odomFresh
        ) {
          _armRelocCommit(`proximity_detection_id=${proxId}`);
        }
      }
    }

    if (msg.topic === "/tf") {
      // Capture the map→odom transform.  rtabmap republishes this every time it
      // optimizes the graph (including on every loop closure), so it carries
      // the relocalization correction.  map→base = map→odom ∘ odom→base.
      for (const t of msg.msg.transforms) {
        const parent = _tfFrame(t.header.frame_id);
        const child = _tfFrame(t.child_frame_id);
        if (child === "odom" && parent === "map") {
          const tr = t.transform.translation,
            ro = t.transform.rotation;
          const dx = tr.x - _mapToOdomPos.x;
          const dy = tr.y - _mapToOdomPos.y;
          const dz = tr.z - _mapToOdomPos.z;
          const jumped = _haveMapToOdom && dx * dx + dy * dy + dz * dz > _RELOC_JUMP_M2;
          _mapToOdomPos.set(tr.x, tr.y, tr.z);
          _mapToOdomQuat.set(ro.x, ro.y, ro.z, ro.w);
          _haveMapToOdom = true;
          // The correction we were waiting for after a loop closure: now the
          // composed camera pose is right, so commit to "tracking" in one clean
          // jump instead of showing the stale pose for ~500 ms.
          if (_awaitCorrection && jumped) {
            console.info("[loc] map→odom corrected → commit relocalization");
            _commitRelocated();
          } else if (jumped && _locState === "tracking") {
            // Graph optimization — snap on next odom so smooth pose doesn't chase stale target.
            _snapCamNextOdom = true;
          }
        }
      }
    }

    if (msg.topic === "/odom") {
      const p = msg.msg.pose.pose.position;
      const q = msg.msg.pose.pose.orientation;
      const cov = msg.msg.pose.covariance;
      const odomOk = Array.isArray(cov) && cov.length > 0 && cov[0] < 9000;
      _odomFromOriginM = Math.hypot(p.x, p.y, p.z);
      if (!_slamRunning) return;
      _odomOk = odomOk;
      _syncStatusDot();
      // Drive the camera from the map-frame pose only while tracking AND the
      // odom frame is good.  On a sustained cover, Odom/ResetCountdown snaps
      // odometry back to identity (origin) after ~1.5 s (45 frames) — but the
      // state machine may still be "tracking" until the watchdog/inlier
      // debounce fires.  Without the odomOk gate the camera (and the whole
      // scene with it) would briefly jump to the map origin on that reset frame
      // before the cloud hides.  A reset/lost frame carries spiked covariance,
      // so odomOk=false freezes the camera at the last good pose instead.
      if (_locState !== "tracking" || !odomOk) return;
      _odomPos.set(p.x, p.y, p.z);
      _odomQuat.set(q.x, q.y, q.z, q.w);
      _mapPos.copy(_odomPos);
      _mapQuat.copy(_odomQuat);
      // /odom is odom→link.  Compose map→odom unless the message is already
      // in the map frame (double-applying the reloc correction tilts the
      // follow-camera floor against the aligned mesh).
      const odomFrame = _tfFrame(msg.msg.header.frame_id);
      if (_haveMapToOdom && odomFrame !== "map") {
        _mapPos.applyQuaternion(_mapToOdomQuat).add(_mapToOdomPos);
        _mapQuat.premultiply(_mapToOdomQuat);
      }
      _applyMapFrameAlignToPose(_mapPos, _mapQuat);
      _targetCamPos.copy(_mapPos);
      _targetCamQuat.copy(_mapQuat).multiply(_CAM_OFFSET);
      if (!_camPoseValid || _snapCamNextOdom) {
        _smoothCamPos.copy(_targetCamPos);
        _smoothCamQuat.copy(_targetCamQuat);
        _snapCamNextOdom = false;
      }
      _camPoseValid = true;
    }

    if (msg.topic === "/odom_info") {
      // Occlusion detection keys off the RANSAC inlier count, NOT OdomInfo.lost.
      // With Odom/GuessMotion=true and F2M (Odom/Strategy=0), rgbd_odometry
      // bridges a brief cover by extrapolating motion and re-matching its
      // rolling local map, so .lost never goes true — the device keeps
      // "tracking" at a drifting, uncorrected pose.  inliers, however, drops
      // to near zero the instant the lens is blocked, so it reliably detects
      // the occlusion and forces a relocalization attempt on uncover.
      const inliers = msg.msg.inliers ?? 0;
      const visualOk = msg.msg.lost !== true && inliers >= _MIN_INLIERS;
      _noteVisualTracking(visualOk);
    }
  };

  ws.onerror = () => {
    if (_rosEverConnected) console.warn("[rosbridge] connection error");
  };
  ws.onclose = () => {
    _haveMapToOdom = false;
    _rosWs = null;
    if (!_rosEverConnected) {
      _rosFailCount++;
      if (_rosFailCount === 1 || _rosFailCount % 15 === 0) {
        console.error(
          `[rosbridge] cannot connect to ${_ROS_WS} (attempt ${_rosFailCount}) ` +
            "- no /odom, /tf or camera_info, so tracking stays inactive. " +
            "Is something else using the port?",
        );
      }
      setTimeout(_connectRosbridge, 2000);
      return;
    }
    console.warn("[rosbridge] closed — reconnecting in 3s");
    setTimeout(_connectRosbridge, 3000);
  };
}
let _rosbridgeEnabled = true;
appConfig
  .then((cfg) => {
    _rosbridgeEnabled = cfg?.rosbridge_enabled !== false;
    const port = Number(cfg?.rosbridge_port);
    if (Number.isFinite(port) && port > 0 && port !== _ROS_PORT_DEFAULT) {
      _ROS_WS = `ws://127.0.0.1:${port}`;
      console.warn(`[rosbridge] using configured port ${port}`);
    }
  })
  .catch((error) => console.error("Could not load rosbridge configuration:", error))
  .finally(() => {
    if (_rosbridgeEnabled) setTimeout(_connectRosbridge, 1500);
  });

// ── Managed map polling ───────────────────────────────────────────────────────
async function _loadMapColors() {
  try {
    const resp = await fetch("/managed_map/colors.json", { cache: "no-store" });
    if (resp.ok) {
      _mapColors = { ..._mapColors, ...(await resp.json()) };
      _applyMapColors();
    }
  } catch (e) {
    console.error("map colors load error:", e.message);
  }
}
_loadMapColors();

function _applyManagedMap(baseBuf) {
  _baselineChecked = true;
  if (baseBuf.byteLength < 12) {
    // Empty managed map — fall back to /cloud_map.bin during an active
    // SLAM session (backend can briefly return empty on restart).  After
    // Stop / Clear, wipe the cached layers so blue points do not linger.
    if (_managedMapActive || _hasBaseline) {
      _managedMapActive = false;
      _hasBaseline = false;
      if (!_slamRunning) {
        _setLayerPositions(_baselineLayer, null);
      }
      _syncMapVisibility();
    }
    _lastBaseLen = 0;
    _syncDataActivity();
    return;
  }

  _managedMapActive = true;
  _hasBaseline = true;
  // Always update baseline: the server caps _live_pts at PREVIEW_MAX_POINTS so
  // the bin's byte length can stay constant even as new geometry is mapped.
  // _setLayerPositions handles same-length updates via in-place Float32Array.set()
  // which is fast, so skipping the size guard here is safe.
  _setLayerPositions(_baselineLayer, baseBuf);
  _lastBaseLen = baseBuf.byteLength;
  _cloudLoaded = true;
  _syncMapVisibility();
  _syncPersistenceActions();
  _syncDataActivity();
}

function _applyCloudMap(buf) {
  if (buf.byteLength < 12) {
    // Keep the last good cloud while SLAM is running (restart / loop
    // closure can briefly publish an empty cloud).  Once SLAM is idle,
    // an empty backend means Clear Map actually cleared it.
    if (!_slamRunning && _cloudLoaded) {
      _setCloudPositions(null);
      _cloudLoaded = false;
      _syncMapVisibility();
      _syncPersistenceActions();
    }
    return;
  }
  _setCloudPositions(buf);
  _cloudLoaded = true;
  _syncMapVisibility();
  _syncPersistenceActions();
}

function _sessionDataVisible() {
  return !document.hidden && !isGalleryOpen();
}

function _uiElementVisible(element) {
  if (!element || !element.getClientRects().length) return false;
  const style = getComputedStyle(element);
  return style.visibility === "visible" && style.display !== "none";
}

function _syncDataActivity() {
  const orbitMode = !_slamRunning && _slamProcessState !== "stopping";
  _dataActivity.update({
    sessionKey: _mapStatusEpoch,
    mapSignature: _mapDataSignature,
    sessionVisible: _sessionDataVisible(),
    telemetryVisible: _uiElementVisible(document.getElementById("sys-telemetry")),
    detectionEnabled: _detectionEnabled === true,
    detectionVisible: [
      _detCanvas,
      document.getElementById("detect-fps"),
      document.querySelector('[data-pill="det"]'),
    ].some(_uiElementVisible),
    slamRunning: _slamRunning,
    floorCalActive: _floorCalActive,
    floorCalElapsedMs: _floorCalDoneMs > 0 ? performance.now() - _floorCalDoneMs : null,
    busy: _busyDepth > 0 || _slamProcessState === "stopping",
    tracking: _locState === "tracking",
    statusReady: _persistReady,
    mapClearing: _mapClearing,
    pointsVisible: _showPoints,
    meshVisible: orbitMode && _baselineView === "mesh" && _hasBaselineMesh,
    managedMapActive: _managedMapActive,
    baselineChecked: _baselineChecked,
    committedBaseline: _committedBaseline,
    hasLinkHealth: typeof backend?.getS2LinkHealth === "function",
  });
}

async function _readUiData(url, signal, binary = false) {
  const response = await fetch(url, { cache: "no-store", signal });
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  return binary ? response.arrayBuffer() : response.json();
}

_dataActivity.addPoll("telemetry", {
  read: (signal) => _readUiData("/telemetry.json", signal),
  apply: _applyTelemetry,
});
_dataActivity.addPoll("baseline", {
  read: (signal) => _readUiData("/managed_map/baseline.bin", signal, true),
  apply: _applyManagedMap,
});
_dataActivity.addPoll("cloud", {
  read: (signal) => _readUiData("/cloud_map.bin", signal, true),
  apply: _applyCloudMap,
});
_dataActivity.addPoll("detection", {
  read: (signal) => _readUiData("/detection/latest.json", signal),
  apply(data) {
    _detectionOverlay = data;
    _updateDetectFps(data);
    _recordDetCount((data.detections || []).length);
    _drawDetectionOverlay();
  },
});
_dataActivity.addPoll("apriltag", {
  read: _readAprilTagOverlay,
  apply: ({ overlay, uniqueTags }) => {
    _aprilTagOverlay = overlay;
    _aprilTagUniqueStore = uniqueTags;
    _syncDetectOverlayVisibility();
    _drawDetectionOverlay();
    _syncStatusPills();
  },
});
_dataActivity.addPoll("linkHealth", {
  read: async () => backend.getS2LinkHealth(),
  apply: (health) => {
    _s2RestAlive = !!health.rest_alive;
    _s2MappingAvailable = !!health.mapping_available;
    _s2MqttAlive = !!_linkedSceneUid && (_s2MqttConnected || !!health.mqtt_alive);
    _syncPersistenceActions();
    _syncS2ConnectionUi();
  },
});
function _syncSessionVisibility() {
  if (!_sessionDataVisible()) _baselineChecked = false;
  _syncDataActivity();
  _s2SyncTrackedSubscription();
}
document.addEventListener("visibilitychange", _syncSessionVisibility);
window.addEventListener("galleryvisibilitychanged", () => {
  _mapStatusEpoch++;
  _syncSessionVisibility();
});
window.addEventListener("pagehide", () => {
  _dataActivity.stop();
  _s2DropMqttClient();
});
window.addEventListener("pageshow", _syncSessionVisibility);
window.addEventListener("resize", _syncDataActivity);
new MutationObserver(_syncDataActivity).observe(document.body, {
  subtree: true,
  attributes: true,
  attributeFilter: ["class", "hidden", "style"],
});
_syncDataActivity();

// ── Lost-tracking watchdog ──────────────────────────────────────────────────
// Time-based safety net: if no GOOD /odom_info frame has arrived for
// _LOST_TIMEOUT_MS while "tracking", declare "lost".  Unlike the per-tick
// debounce in the /odom_info handler, this fires even when rgbd_odometry stops
// publishing entirely during a full blackout (no ticks => the handler never
// runs).  That gap was why a quick cover/uncover showed "Localized" instantly:
// detection never triggered, so the system never waited to relocalize.
setInterval(() => {
  if (!_slamRunning) return;
  if (_floorCalProtectsTracking()) return;
  // After a loop closure fires, wait for the corrected map→odom transform to
  // arrive on /tf (detected as a jump ≥ _RELOC_JUMP_M2).  If the jump arrives,
  // _commitRelocated() is called directly from the /tf handler — no timeout
  // needed.  The timeout path is a fallback ONLY for the "barely moved" case
  // where the correction is too small to trip the jump threshold (camera is
  // already very close to the correct pose so the correction is < 2 cm).
  //
  // Strict policy: only commit on timeout if ALL of the following hold:
  //   1. Odom is fresh — the camera is actively tracking features right now,
  //      confirming the current pose produces trackable geometry.
  //   2. WM was fully loaded before this loop closure was armed — protects
  //      against early wrong matches on an incomplete Working Memory.
  // If either check fails, cancel the pending commit (leave _awaitCorrection=false)
  // and stay in "relocating".  The next genuine loop closure will try again.
  if (_awaitCorrection && performance.now() - _loopMs > _RELOC_MAX_WAIT_MS) {
    // The correction we expected after a loop closure didn't arrive as a
    // map→odom jump.  Only commit in the "barely-moved" case: the correction
    // is real but tiny (camera already at correct pose → small delta).
    // Guard: odom must be fresh — the camera must be actively tracking
    // features at the purported location.  If odom went stale (camera moved
    // away or the matched pose is wrong), cancel and wait for the next loop.
    const odomFresh = performance.now() - _lastGoodOdomMs < 600;
    if (odomFresh) {
      console.info("[loc] relocalization: no map→odom jump (barely-moved) + odom fresh → commit");
      _commitRelocated();
    } else {
      console.info(
        "[loc] relocalization timeout: odom stale — cancelling, waiting for next loop closure",
      );
      _awaitCorrection = false;
    }
  }
  // Auto-recover a relocalization that stalls in a mapped area: reload SLAM from
  // the saved map (the manual stop/start fix), bounded by attempts + cooldown.
  if (_locState === "relocating") {
    const now = performance.now();
    const odomFresh = now - _lastGoodOdomMs < 600; // uncovered & tracking features
    const stalled = now - _relocatingSinceMs > _RELOC_STALL_MS;
    const cooled = now - _lastRelocRestartMs > _RELOC_RESTART_COOLDOWN_MS;
    if (odomFresh && stalled && cooled) {
      if (_relocRestartCount < _RELOC_MAX_RESTARTS) {
        _relocRestartCount++;
        _lastRelocRestartMs = now;
        console.warn(
          `[loc] relocalization stalled ${((now - _relocatingSinceMs) / 1000) | 0}s in a mapped area — auto-restarting SLAM (attempt ${_relocRestartCount}/${_RELOC_MAX_RESTARTS})`,
        );
        if (backend && backend.restartSlam) backend.restartSlam();
      } else {
        _lastRelocRestartMs = now; // throttle this warning via the cooldown
        console.error(
          "[loc] relocalization still failing after auto-restarts — move to a clearly mapped area, or stop and start SLAM manually",
        );
      }
    }
  }
  if (_locState !== "tracking") return;
  const stale = performance.now() - _lastGoodOdomMs;
  if (stale > _LOST_TIMEOUT_MS) {
    console.warn(`[loc] watchdog: no good odom for ${stale | 0} ms → lost`);
    _lostCount = 0;
    _goodCount = 0;
    _setLocState("lost");
  }
}, 150);
