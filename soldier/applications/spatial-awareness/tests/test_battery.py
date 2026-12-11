# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Battery indicator source: sysfs parsing and low-battery notices."""

import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("battery_mod", _ROOT / "handheld" / "ui" / "battery.py")
battery = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(battery)


def _supply(tmp_path, name, **fields):
  d = tmp_path / name
  d.mkdir(parents=True, exist_ok=True)
  for k, v in fields.items():
    (d / k).write_text(f"{v}\n")
  return d


def test_no_battery_returns_none(tmp_path):
  _supply(tmp_path, "ADP1", type="Mains", online=1)
  assert battery.read_battery(str(tmp_path)) is None
  assert battery.read_battery(str(tmp_path / "missing")) is None


def test_discharging_with_kernel_estimate(tmp_path):
  _supply(tmp_path, "ADP1", type="Mains")
  _supply(tmp_path, "BAT1", type="Battery", present=1, capacity=42, status="Discharging",
          time_to_empty_now=5400)
  info = battery.read_battery(str(tmp_path))
  assert info == {"percent": 42, "state": "discharging", "minutes_left": 90, "present": True}


def test_discharging_minutes_from_charge_and_current(tmp_path):
  _supply(tmp_path, "BAT0", type="Battery", present=1, capacity=50, status="Discharging",
          charge_now=2_000_000, current_now=1_000_000)
  assert battery.read_battery(str(tmp_path))["minutes_left"] == 120
  # energy/power variant
  _supply(tmp_path, "BAT0", energy_now=30_000_000, power_now=10_000_000)
  (tmp_path / "BAT0" / "charge_now").unlink()
  (tmp_path / "BAT0" / "current_now").unlink()
  assert battery.read_battery(str(tmp_path))["minutes_left"] == 180


def test_charging_and_full_states(tmp_path):
  _supply(tmp_path, "BAT1", type="Battery", present=1, capacity=77, status="Charging")
  info = battery.read_battery(str(tmp_path))
  assert info["state"] == "charging" and info["minutes_left"] is None
  _supply(tmp_path, "BAT1", status="Not charging", capacity=100)
  assert battery.read_battery(str(tmp_path))["state"] == "full"
  _supply(tmp_path, "BAT1", status="Full")
  assert battery.read_battery(str(tmp_path))["state"] == "full"


def test_low_battery_notices_fire_once_and_reset_on_charge(monkeypatch):
  notices = []
  import types
  fake_notify = types.ModuleType("handheld.ui.notify")
  fake_notify.user_notice = lambda text, tone="info": notices.append((tone, text))
  monkeypatch.setitem(sys.modules, "handheld.ui.notify", fake_notify)
  battery._warned.clear()

  battery._notify_low({"present": True, "state": "discharging", "percent": 14})
  battery._notify_low({"present": True, "state": "discharging", "percent": 12})
  assert [t for t, _ in notices] == ["warning"]
  battery._notify_low({"present": True, "state": "discharging", "percent": 4})
  assert [t for t, _ in notices] == ["warning", "error"]
  battery._notify_low({"present": True, "state": "discharging", "percent": 3})
  assert len(notices) == 2
  # Charging resets so the next discharge warns again.
  battery._notify_low({"present": True, "state": "charging", "percent": 20})
  battery._notify_low({"present": True, "state": "discharging", "percent": 10})
  assert len(notices) == 3
