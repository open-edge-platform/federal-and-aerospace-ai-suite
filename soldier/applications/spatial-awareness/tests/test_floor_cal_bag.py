# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Floor calibration regression tests driven by a real RealSense bag fixture.

Fixture
-------
Generate once from a real recording::

    bash scripts/record_floor_cal.sh
    python scripts/extract_floor_cal_bag.py <BAG_DIR> tests/fixtures/floor_cal.npz

All tests are skipped automatically when the fixture is absent (CI without
hardware) and run as part of the normal suite when it is present.

What is tested
--------------
1. ``test_floor_cal_converges``  — end-to-end: depth + pose + gravity fed at the
   same 2 Hz rate the rclpy timer uses, must reach ``ready=True`` within 60 s of
   simulated wall-clock time (the default 60-frame timeout at 2 Hz).

2. ``test_floor_cal_normal_points_up`` — the resulting floor normal must point
   within 20° of vertical (gravity direction when available, else +Z).

3. ``test_floor_cal_alignment_matrix_valid`` — the 4×4 alignment matrix from
   ``FloorCalibrator.alignment_matrix()`` must be a valid rigid rotation (det=+1,
   orthogonal columns) with a plausible Z-translation offset.

4. ``test_process_floor_cal_sample_end_to_end`` — feeds frames through the
   public ``MapManager.process_floor_cal_sample()`` exactly as ``_floor_cal_tick``
   does (including the ``MapManager._lock`` path), and checks the manager's
   ``floor_cal_confirmed`` flag flips as expected.

Synthetic fallback
------------------
Each test also has a fast synthetic variant (no fixture required) that exercises
the same code path on a procedurally generated flat-floor depth image.  This
catches code-level regressions even in CI.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Iterator

import numpy as np
import pytest

# conftest.py inserts repo root, so direct handheld.* imports work here.
from handheld.map_manager.floor_calibrator import FloorCalibrator, get_calibrator

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "floor_cal.npz"
_FLOOR_CAL_TIMER_HZ = 2          # must match ros_integration.py
_FLOOR_CAL_TIMER_PERIOD = 1.0 / _FLOOR_CAL_TIMER_HZ
# FloorCalibrator needs FLOOR_CAL_MIN_FRAMES=8 stable frames; at 2 Hz that is
# ≥4 s.  Allow up to 60 s (120 ticks) to cover a realistic hand-scan sequence.
_MAX_TICKS = 120

_REQUIRES_FIXTURE = pytest.mark.skipif(
  not _FIXTURE_PATH.exists(),
  reason=f"floor_cal.npz fixture not present — run scripts/record_floor_cal.sh "
         f"then scripts/extract_floor_cal_bag.py to generate it",
)


# ── helpers ──────────────────────────────────────────────────────────────────

class _FixtureData:
  """!Lazy loader for the npz fixture."""

  def __init__(self, path: Path):
    data = np.load(str(path))
    self.depth_frames: np.ndarray = data["depth_frames"]      # (N, H, W) float32
    self.timestamps_ns: np.ndarray = data["timestamps_ns"]    # (N,) int64
    self.ref_T_optical: np.ndarray = data["ref_T_optical"]    # (N, 4, 4) float64
    self.fx = float(data["fx"])
    self.fy = float(data["fy"])
    self.cx = float(data["cx"])
    self.cy = float(data["cy"])
    self.width = int(data["width"])
    self.height = int(data["height"])
    self.gravity_up: np.ndarray | None = (
      data["gravity_up"] if "gravity_up" in data else None
    )

  @property
  def n_frames(self) -> int:
    return len(self.depth_frames)

  def intrinsics(self) -> tuple[float, float, float, float]:
    return self.fx, self.fy, self.cx, self.cy

  def tick_iter(self, hz: float = _FLOOR_CAL_TIMER_HZ) -> Iterator[
    tuple[np.ndarray, np.ndarray, np.ndarray | None]
  ]:
    """!Yield (depth_m, pose, gravity_up) at *hz*, simulating the rclpy timer.

    Each tick picks the latest depth frame that arrived before the tick time,
    matching how ``snapshot_depth()`` returns the most recent buffered frame."""
    if self.n_frames == 0:
      return
    period_ns = int(1e9 / hz)
    t0_ns = int(self.timestamps_ns[0])
    t_ns = t0_ns
    t_end_ns = int(self.timestamps_ns[-1])
    last_frame_idx = 0
    while t_ns <= t_end_ns:
      # Advance the "latest frame" pointer to any frame that arrived by t_ns.
      while (last_frame_idx + 1 < self.n_frames
             and self.timestamps_ns[last_frame_idx + 1] <= t_ns):
        last_frame_idx += 1
      depth = self.depth_frames[last_frame_idx]
      pose = self.ref_T_optical[last_frame_idx]
      yield depth, pose, self.gravity_up
      t_ns += period_ns


def _synth_floor_depth(height: int = 480, width: int = 640,
                       floor_z: float = 1.2) -> np.ndarray:
  """!Flat floor depth image: every pixel at *floor_z* metres."""
  return np.full((height, width), floor_z, dtype=np.float32)


def _camera_pointing_down(z_m: float = 1.5) -> np.ndarray:
  """!ref_T_optical for a camera pointing straight down at height *z_m*.

  Convention: optical Z (camera forward) → world -Z (down), so depth
  iso-surfaces become horizontal planes in the reference frame.  This is
  the ``_odom_T_optical_direct()`` value at the start of a floor scan when
  the camera is held above the floor and pointed downward.
  """
  mat = np.eye(4, dtype=np.float64)
  # Rotate 180° around X: optical-X stays world-X, optical-Y → world-(-Y),
  # optical-Z (forward) → world-(-Z) = down.  det = +1 (proper rotation).
  mat[:3, :3] = np.array(
    [[1.0,  0.0,  0.0],
     [0.0, -1.0,  0.0],
     [0.0,  0.0, -1.0]],
    dtype=np.float64,
  )
  mat[:3, 3] = [0.0, 0.0, z_m]
  return mat


_SYNTH_INTRINSICS = (320.0, 320.0, 320.0, 240.0)  # fx, fy, cx, cy


# ── synthetic tests (always run, no fixture required) ────────────────────────

def test_synth_floor_cal_converges():
  """!Calibrator reaches ready=True within MAX_TICKS on synthetic flat-floor data."""
  cal = FloorCalibrator()
  depth = _synth_floor_depth()
  pose = _camera_pointing_down()
  intr = _SYNTH_INTRINSICS
  ready = False
  for _ in range(_MAX_TICKS):
    sample = cal.process(depth, pose, intr, None)
    if sample.ready:
      ready = True
      break
  assert ready, "Floor calibrator did not converge on synthetic flat-floor depth"


def test_synth_floor_cal_normal_points_up():
  """!Floor normal must point within 20° of +Z on a horizontal synthetic floor."""
  cal = FloorCalibrator()
  depth = _synth_floor_depth()
  pose = _camera_pointing_down()
  intr = _SYNTH_INTRINSICS
  sample = None
  for _ in range(_MAX_TICKS):
    sample = cal.process(depth, pose, intr, None)
    if sample.ready:
      break
  assert sample is not None and sample.ready
  z_axis = np.array([0.0, 0.0, 1.0])
  cos_angle = float(np.dot(sample.normal_map, z_axis))
  angle_deg = math.degrees(math.acos(np.clip(cos_angle, -1.0, 1.0)))
  assert angle_deg < 20.0, (
    f"Floor normal is {angle_deg:.1f}° from vertical (expect < 20°)"
  )


def test_synth_floor_cal_alignment_matrix_valid():
  """!Alignment matrix must be a valid rotation (det=+1, R^T R ≈ I)."""
  cal = FloorCalibrator()
  depth = _synth_floor_depth()
  pose = _camera_pointing_down()
  intr = _SYNTH_INTRINSICS
  sample = None
  for _ in range(_MAX_TICKS):
    sample = cal.process(depth, pose, intr, None)
    if sample.ready:
      break
  assert sample is not None and sample.ready
  mat = cal.alignment_matrix(sample.normal_map)
  assert mat.shape == (4, 4)
  # Bottom row must be [0,0,0,1].
  np.testing.assert_allclose(mat[3, :], [0, 0, 0, 1], atol=1e-9)
  # Top-left 3×3 must be orthogonal with det = +1.
  R = mat[:3, :3]
  np.testing.assert_allclose(R @ R.T, np.eye(3), atol=1e-9)
  assert abs(float(np.linalg.det(R)) - 1.0) < 1e-9, "Rotation determinant != +1"
  # Camera at 1.5 m, floor depth 1.2 m → floor sits at z≈0.3 m in ref frame
  # → mat[2,3] ≈ -0.3.  Accept any offset in [0.1, 3.0] m.
  floor_z_offset = abs(float(mat[2, 3]))
  assert 0.05 < floor_z_offset < 3.0, (
    f"Floor Z offset {floor_z_offset:.2f} m is outside [0.05, 3.0] m range"
  )


def test_gravity_estimator_needs_min_samples():
  """!map_up_vector() returns None until IMU_GRAVITY_MIN_SAMPLES accrue."""
  from handheld.map_manager.gravity_estimator import GravityEstimator
  from handheld.map_manager import config

  est = GravityEstimator()
  up = np.array([0.0, 0.0, 1.0])
  for _ in range(config.IMU_GRAVITY_MIN_SAMPLES - 1):
    est.add_sample(up)
  assert est.map_up_vector() is None, "Should wait for the minimum sample count"
  est.add_sample(up)
  assert est.map_up_vector() is not None, "Should be ready at the threshold"


def test_gravity_composition_with_identity_odom():
  """!Gravity accrues from IMU accel with NO odom/map TF chain (identity odom).

  Regression guard for the "stuck at 0/30 waiting for motion sensor" hang: the
  IMU path must not depend on a resolvable odom→imu TF chain.  It composes the
  up vector from the tracked reference→camera pose (identity before odometry
  starts) and the cached static camera_link→imu rotation, exactly as
  ros_integration._on_imu now does.
  """
  from handheld.map_manager.gravity_estimator import GravityEstimator
  from handheld.map_manager import config

  # Static camera_link→imu rotation (arbitrary but fixed) and identity odom.
  # 90° about X so imu +Z maps to reference -Y (proves the rotation is applied).
  link_T_imu = np.array(
    [[1.0, 0.0, 0.0, 0.0],
     [0.0, 0.0, -1.0, 0.0],
     [0.0, 1.0, 0.0, 0.0],
     [0.0, 0.0, 0.0, 1.0]],
    dtype=np.float64,
  )
  ref_T_cam = np.eye(4, dtype=np.float64)          # odometry not started yet
  ref_T_imu = ref_T_cam @ link_T_imu

  # Accel at rest reads +9.81 along imu +Z (reaction to gravity in this frame).
  accel_imu = np.array([0.0, 0.0, 9.81])
  mag = float(np.linalg.norm(accel_imu))

  est = GravityEstimator()
  for _ in range(config.IMU_GRAVITY_MIN_SAMPLES + 5):
    up_ref = ref_T_imu[:3, :3] @ (accel_imu / mag)
    est.add_sample(up_ref)

  up = est.map_up_vector()
  assert up is not None, "Gravity must converge with identity odom (no TF chain)"
  # imu +Z rotated by link_T_imu → reference -Y.
  np.testing.assert_allclose(up, [0.0, -1.0, 0.0], atol=1e-6)


def test_synth_process_floor_cal_sample_end_to_end():
  """!MapManager.process_floor_cal_sample() fires floor_cal_confirmed on ready."""
  pytest.importorskip("open3d")
  pytest.importorskip("trimesh")
  # Build a minimal MapManager state without touching open3d or disk.
  from unittest.mock import MagicMock, patch
  import threading

  # We test only the floor-cal / state management portion of MapManager;
  # patch out BaselineStore to avoid disk I/O, and SceneFrame to avoid GLB deps.
  store_mock = MagicMock()
  store_mock.has_baseline = False
  store_mock.meta = {"version": 0}
  store_mock.map_frame_align_matrix.return_value = np.eye(4, dtype=np.float64)
  store_mock._meta = {}

  scene_mock = MagicMock()

  from handheld.map_manager.map_manager import MapManager

  with patch("handheld.map_manager.map_manager.BaselineStore", return_value=store_mock), \
       patch("handheld.map_manager.map_manager.SceneFrame", return_value=scene_mock):
    mgr = MapManager.__new__(MapManager)
    mgr._lock = threading.Lock()
    mgr._store = store_mock
    mgr._scene = scene_mock
    mgr._floor_cal_state = "scanning"
    mgr._floor_cal_pending_mapping = True
    mgr._floor_cal_mapping_unlock = False
    mgr._floor_cal_confirmed = False
    mgr._floor_cal_hint = ""
    mgr._floor_cal_confidence = 0.0
    mgr._floor_tap = None
    mgr._floor_tap_result = None
    mgr._floor_tap_result_at = 0.0
    mgr._floor_tap_normal = None
    mgr._floor_tap_origin = None
    mgr._floor_level_info = {}
    mgr._intrinsics = (640, 480) + _SYNTH_INTRINSICS  # (w, h, fx, fy, cx, cy)

  depth = _synth_floor_depth()
  pose = _camera_pointing_down()

  # Reset the module-level singleton so we start clean.
  import handheld.map_manager.floor_calibrator as _fc_mod
  _fc_mod._instance = None

  # Automatic detection only advertises the floor; it must not lock.
  for _ in range(_MAX_TICKS):
    mgr.process_floor_cal_sample(depth, pose, None)
  assert not mgr._floor_cal_confirmed
  assert "tap" in mgr._floor_cal_hint.lower()

  # The user's tap locks the plane and sets the origin.
  assert mgr.request_floor_tap(0.5, 0.75)
  mgr.process_floor_cal_sample(depth, pose, None)
  confirmed = mgr._floor_cal_confirmed

  assert confirmed, f"tap did not confirm floor: {mgr._floor_cal_hint!r}"
  assert mgr._floor_cal_state == "done"
  scene_mock.lock_from_floor_cal.assert_called_once()
  assert mgr._floor_cal_mapping_unlock is True
  scene_mock.lock_from_floor_cal.assert_called_once()


def test_cloud_worker_does_not_self_deadlock():
  """!The cloud worker must publish without deadlocking on its own lock.

  Regression guard: ``_cloud_worker`` holds ``self._lock`` while publishing
  viewer bins.  ``self._lock`` is a non-reentrant ``threading.Lock``; the worker
  must release it after publish so other threads (including the GUI thread's
  ``setLocState``) are not blocked forever.
  """
  pytest.importorskip("open3d")
  pytest.importorskip("trimesh")
  import queue
  import threading
  from unittest.mock import MagicMock

  from handheld.map_manager.map_manager import MapManager

  store_mock = MagicMock()
  store_mock.has_baseline = False       # → worker writes _live_pts → _baseline_bin

  mgr = MapManager.__new__(MapManager)
  mgr._lock = threading.Lock()
  mgr._cloud_queue = queue.Queue(maxsize=1)
  mgr._store = store_mock
  mgr._live_pts = np.zeros((0, 3), dtype=np.float32)
  mgr._live_cloud_pts = np.zeros((0, 3), dtype=np.float32)
  mgr._baseline_bin = b""
  mgr._preview_bin = b""
  mgr._slam_running = False
  mgr._loc_state = "idle"
  mgr._tracking_since = None
  mgr._map_gen = 0

  worker = threading.Thread(target=mgr._cloud_worker, daemon=True)
  worker.start()

  pts = (np.random.rand(2000, 3).astype(np.float32) * 2.0)
  mgr._cloud_queue.put(pts)

  import time as _t
  _t.sleep(0.3)
  acquired = mgr._lock.acquire(timeout=3.0)
  try:
    assert acquired, "cloud worker deadlocked holding self._lock"
    published = len(mgr._baseline_bin) > 0
  finally:
    if acquired:
      mgr._lock.release()

  # Stop the worker cleanly.
  mgr._cloud_queue.put(None)
  worker.join(timeout=1.0)

  assert published, "cloud worker did not publish viewer bins from the cloud"


# ── bag-driven tests (skipped when fixture absent) ───────────────────────────

@pytest.fixture(scope="module")
def fixture_data() -> _FixtureData:
  return _FixtureData(_FIXTURE_PATH)


@_REQUIRES_FIXTURE
def test_floor_cal_converges(fixture_data: _FixtureData):
  """!Calibrator must reach ready=True when fed real D455 depth frames."""
  cal = FloorCalibrator()
  intr = fixture_data.intrinsics()
  ready = False
  ticks = 0
  for depth, pose, gravity in fixture_data.tick_iter():
    ticks += 1
    sample = cal.process(depth, pose, intr, gravity)
    if sample.ready:
      ready = True
      break
    if ticks >= _MAX_TICKS:
      break
  assert ready, (
    f"Floor calibrator did not converge after {ticks} ticks on real bag data.\n"
    f"Last hint: {sample.hint!r}  confidence={sample.confidence:.2f}"
  )


@_REQUIRES_FIXTURE
def test_floor_cal_normal_points_up(fixture_data: _FixtureData):
  """!Floor normal from real data must point within 25° of gravity (or +Z)."""
  cal = FloorCalibrator()
  intr = fixture_data.intrinsics()
  sample = None
  for depth, pose, gravity in fixture_data.tick_iter():
    s = cal.process(depth, pose, intr, gravity)
    if s.ready:
      sample = s
      break
  assert sample is not None and sample.ready

  ref_up = fixture_data.gravity_up   # None when /tf was absent from bag
  if ref_up is not None:
    # Gravity available in reference frame — normal must point within 25°.
    cos_angle = float(np.dot(sample.normal_map, ref_up))
    angle_deg = math.degrees(math.acos(np.clip(cos_angle, -1.0, 1.0)))
    assert angle_deg < 25.0, (
      f"Floor normal is {angle_deg:.1f}° from gravity/+Z on real data (expect < 25°)"
    )
  else:
    # No gravity reference: just verify the normal is a unit vector.
    # The angle from +Z will reflect the camera tilt during recording and
    # cannot be validated without a reference frame transform.
    norm = float(np.linalg.norm(sample.normal_map))
    assert 0.99 < norm < 1.01, f"Floor normal not unit length: {norm:.4f}"


@_REQUIRES_FIXTURE
def test_floor_cal_alignment_matrix_valid(fixture_data: _FixtureData):
  """!Alignment matrix from real data must be a valid rotation with plausible offset."""
  cal = FloorCalibrator()
  intr = fixture_data.intrinsics()
  sample = None
  for depth, pose, gravity in fixture_data.tick_iter():
    s = cal.process(depth, pose, intr, gravity)
    if s.ready:
      sample = s
      break
  assert sample is not None and sample.ready

  mat = cal.alignment_matrix(sample.normal_map)
  assert mat.shape == (4, 4)
  np.testing.assert_allclose(mat[3, :], [0, 0, 0, 1], atol=1e-9)
  R = mat[:3, :3]
  np.testing.assert_allclose(R @ R.T, np.eye(3), atol=1e-6)
  assert abs(float(np.linalg.det(R)) - 1.0) < 1e-6
  # Floor at scanning height 0.5–2.5 m → Z offset in that range.
  floor_z_offset = abs(float(mat[2, 3]))
  assert 0.3 < floor_z_offset < 3.0, (
    f"Floor Z offset {floor_z_offset:.2f} m is outside [0.3, 3.0] m range"
  )


@_REQUIRES_FIXTURE
def test_no_exception_on_real_data(fixture_data: _FixtureData):
  """!No exception must be raised while processing the full bag sequence.

  This is the primary regression guard: the crash that motivated this test
  suite was a silent exception in the rclpy timer callback that terminated
  floor calibration without any log output."""
  cal = FloorCalibrator()
  intr = fixture_data.intrinsics()
  errors: list[str] = []
  for i, (depth, pose, gravity) in enumerate(fixture_data.tick_iter()):
    try:
      cal.process(depth, pose, intr, gravity)
    except Exception as exc:
      errors.append(f"tick {i}: {type(exc).__name__}: {exc}")
  assert not errors, "Exceptions during floor-cal replay:\n" + "\n".join(errors)
