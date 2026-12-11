# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Telemetry strip sources: CPU %, GPU busy %, package temperature."""

import sys
import types
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

# battery.py is import-light; avoid pulling the Qt notify module here.
sys.modules.setdefault("handheld.ui.notify", types.SimpleNamespace(user_notice=lambda *a, **k: None))

from handheld.ui import telemetry  # noqa: E402


def test_cpu_percent_from_proc_stat_deltas(tmp_path):
  stat = tmp_path / "stat"
  stat.write_text("cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 2 3 4 5 6 7 8 9 10\n")
  first = telemetry.read_cpu_times(str(stat))
  assert first == (200, 1000)
  stat.write_text("cpu  300 0 200 1500 0 0 0 0 0 0\n")
  second = telemetry.read_cpu_times(str(stat))
  # busy went 200 -> 500 (+300), total 1000 -> 2000 (+1000)
  assert telemetry.cpu_percent(second, first) == 30.0
  assert telemetry.cpu_percent(second, None) is None
  assert telemetry.cpu_percent(second, second) is None


def test_gpu_percent_from_idle_residency():
  prev = (10.0, 5000)
  # 1 s later, idle advanced 250 ms -> 75 % busy
  assert telemetry.gpu_percent(5250, 11.0, prev) == 75.0
  # idle advanced the full second -> 0 % busy; clamp above 100 % idle
  assert telemetry.gpu_percent(6000, 11.0, prev) == 0.0
  assert telemetry.gpu_percent(7000, 11.0, prev) == 0.0
  assert telemetry.gpu_percent(None, 11.0, prev) is None
  assert telemetry.gpu_percent(5250, 11.0, None) is None


def test_read_temp_millidegrees(tmp_path):
  f = tmp_path / "temp1_input"
  f.write_text("46500\n")
  assert telemetry.read_temp_c(str(f)) == 46.5
  assert telemetry.read_temp_c(str(tmp_path / "missing")) is None
  assert telemetry.read_temp_c(None) is None
