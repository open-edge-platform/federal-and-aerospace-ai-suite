// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

export const BACKEND_TIMING = Object.freeze({
  telemetryMs: 2000, // Refresh system usage and battery indicators.
  detectionMs: 150, // Refresh local detection boxes and statistics.
  aprilTagMs: 120, // Refresh AprilTag overlays and tag counts during SLAM.
  linkHealthMs: 3000, // Check Scenescape connection and mapping service availability.
  statusActiveMs: 250, // Poll map status during SLAM, calibration or busy operations.
  statusIdleMs: 5000, // Poll map status while the open scene is idle.
  floorConfirmationMs: 6000, // Show the floor confirmation before returning to session guidance.
  statusAfterCalibrationMs: 500, // Extend fast polling beyond the floor confirmation display.
  baselineTrackingMs: 900, // Refresh the live managed cloud while tracking.
  baselineScanningMs: 500, // Refresh the live managed cloud while SLAM is not tracking.
  cloudMs: 1000, // Refresh the fallback RTAB-Map cloud during SLAM.
  retryInitialMs: 1000, // Delay before retrying a failed poll.
  retryMultiplier: 2, // Multiply the retry delay after each consecutive failure.
  retryMaxMs: 30000, // Cap the delay between poll retries.
  cameraRetryMs: 200, // Wait before reopening an ended or failed MJPEG stream.
});

// Omitted polls are inactive. Zero means a snapshot, positive values repeat in ms.
export function dataActivityPolicy(state) {
  if (!state.sessionVisible) return {};
  const polls = {};
  if (state.telemetryVisible) polls.telemetry = BACKEND_TIMING.telemetryMs;
  if (state.detectionEnabled === true && state.detectionVisible)
    polls.detection = BACKEND_TIMING.detectionMs;
  if (state.slamRunning) polls.apriltag = BACKEND_TIMING.aprilTagMs;
  if (state.hasLinkHealth) polls.linkHealth = BACKEND_TIMING.linkHealthMs;
  if (state.mapClearing) return polls;

  const afterCalibration =
    state.floorCalElapsedMs != null &&
    state.floorCalElapsedMs <
      BACKEND_TIMING.floorConfirmationMs + BACKEND_TIMING.statusAfterCalibrationMs;
  polls.status =
    state.slamRunning || state.floorCalActive || afterCalibration || state.busy
      ? BACKEND_TIMING.statusActiveMs
      : BACKEND_TIMING.statusIdleMs;
  if (!state.statusReady || !state.pointsVisible || state.meshVisible) return polls;

  polls.baseline = 0;
  if (state.slamRunning && (!state.committedBaseline || !state.managedMapActive)) {
    polls.baseline = state.tracking
      ? BACKEND_TIMING.baselineTrackingMs
      : BACKEND_TIMING.baselineScanningMs;
  }
  if (state.baselineChecked && !state.managedMapActive) {
    polls.cloud = state.slamRunning ? BACKEND_TIMING.cloudMs : 0;
  }
  return polls;
}

export class DataActivityController {
  sources = new Map();

  addPoll(name, { read, apply }) {
    this.sources.set(name, { read, apply, failures: 0 });
  }

  update(state) {
    if (this.sessionKey !== state.sessionKey) this.stop();
    this.sessionKey = state.sessionKey;
    const mapChanged = this.mapSignature !== state.mapSignature;
    this.mapSignature = state.mapSignature;
    const polls = dataActivityPolicy(state);
    for (const [name, source] of this.sources) {
      const interval = polls[name];
      if (interval === source.interval && !(mapChanged && interval === 0)) continue;
      if (interval == null) this._stop(source);
      else {
        source.interval = interval;
        this.refresh(name);
      }
    }
  }

  refresh(name) {
    const source = this.sources.get(name);
    if (!source) throw new Error(`Unknown data poller: ${name}`);
    if (source.interval == null) return;
    clearTimeout(source.timer);
    if (source.request) source.pending = true;
    else this._schedule(source, 0);
  }

  stop() {
    for (const source of this.sources.values()) this._stop(source);
  }

  _stop(source) {
    clearTimeout(source.timer);
    source.interval = undefined;
    source.pending = false;
    source.request?.abort();
    source.failures = 0;
  }

  _schedule(source, delay) {
    source.timer = setTimeout(() => this._run(source), delay);
  }

  async _run(source) {
    const request = new AbortController();
    source.request = request;
    source.pending = false;
    try {
      const data = await source.read(request.signal);
      if (!request.signal.aborted) {
        source.failures = 0;
        source.apply(data);
      }
    } catch (error) {
      if (!request.signal.aborted) {
        source.failures++;
        console.error("UI data request failed:", error);
      }
    } finally {
      source.request = null;
      if (source.interval != null) {
        if (source.pending) this._schedule(source, 0);
        else if (source.failures) {
          const { retryInitialMs, retryMultiplier, retryMaxMs } = BACKEND_TIMING;
          this._schedule(
            source,
            Math.min(retryMaxMs, retryInitialMs * retryMultiplier ** (source.failures - 1)),
          );
        } else if (source.interval > 0) this._schedule(source, source.interval);
      }
    }
  }
}
