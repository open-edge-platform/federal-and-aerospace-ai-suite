# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Stopping or losing localization pulses several empty detector frames (iOS parity)."""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]


def _load_worker():
  existing = sys.modules.get("handheld.detection.worker")
  if existing is not None and getattr(existing, "__file__", None):
    return existing
  pytest.importorskip("numpy")
  spec = importlib.util.spec_from_file_location(
    "handheld.detection.worker", _ROOT / "handheld" / "detection" / "worker.py")
  mod = importlib.util.module_from_spec(spec)
  try:
    spec.loader.exec_module(mod)
  except Exception as exc:  # heavy optional deps (cv2 / ros) missing
    pytest.skip(f"detection worker not importable here: {exc}")
  sys.modules[spec.name] = mod
  return mod


class _Mqtt:
  def __init__(self):
    self.published = []
    self.disconnected = False

  def publish_camera(self, payload, qos=0):
    self.published.append((payload, qos))

  def disconnect(self):
    self.disconnected = True


def _worker(monkeypatch, live=True):
  worker = _load_worker()
  monkeypatch.setattr(worker.time, "sleep", lambda s: None)
  monkeypatch.setattr(worker.map_ros, "snapshot_scene_T_optical", lambda stamp: None, raising=False)
  obj = worker.DetectionWorker.__new__(worker.DetectionWorker)
  obj._live_published = live
  obj._clear_thread = None
  obj._cfg = {"publish_mqtt": True, "camera_id": "handheld-01"}
  obj._mqtt = _Mqtt()
  obj._mqtt_scene_uid = None
  obj._ensure_mqtt = lambda cfg: True
  obj._camera_id = lambda cfg: "handheld-01"
  return worker, obj


def _wait(obj):
  if obj._clear_thread is not None:
    obj._clear_thread.join(timeout=5)


def test_clear_is_pulsed_long_enough_to_retire_static_tracks(monkeypatch):
  worker, obj = _worker(monkeypatch)
  obj.publish_empty_objects("test")
  _wait(obj)
  sent = obj._mqtt.published
  assert len(sent) == worker.CLEAR_PULSES
  assert worker.CLEAR_PULSES * worker.CLEAR_PULSE_INTERVAL_S > 1.6 + 1.0
  assert all(qos == 1 for _, qos in sent)
  assert all(p["objects"] == {} and "ttl_s" not in p for p, _ in sent)
  assert obj._live_published is False
  assert obj._mqtt.disconnected is False      # worker still owns the client


def test_burst_stops_when_detections_resume(monkeypatch):
  worker, obj = _worker(monkeypatch)
  client = obj._mqtt
  calls = {"n": 0}

  def publish(payload, qos=0):
    calls["n"] += 1
    if calls["n"] == 3:
      obj._live_published = True   # localization came back

  client.publish_camera = publish
  obj.publish_empty_objects("test")
  _wait(obj)
  assert calls["n"] == 3


def test_disconnect_during_burst_is_deferred_to_the_burst(monkeypatch):
  worker, obj = _worker(monkeypatch)
  client = obj._mqtt
  gate = __import__("threading").Event()
  orig = client.publish_camera

  def publish(payload, qos=0):
    orig(payload, qos)
    gate.wait(2)

  client.publish_camera = publish
  obj.publish_empty_objects("test")
  obj._disconnect_mqtt()               # scene close while the burst runs
  assert obj._mqtt is None
  assert client.disconnected is False  # not cut off mid-burst
  gate.set()
  _wait(obj)
  assert client.disconnected is True
  assert len(client.published) == worker.CLEAR_PULSES


def test_nothing_sent_when_nothing_was_live(monkeypatch):
  _, obj = _worker(monkeypatch, live=False)
  obj.publish_empty_objects("test")
  assert obj._clear_thread is None
  assert obj._mqtt.published == []
