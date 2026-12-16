# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_CONFIG = _ROOT / "handheld" / "map_manager" / "config.py"
_spec = importlib.util.spec_from_file_location("map_config_under_test", _CONFIG)
config = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = config
_spec.loader.exec_module(config)


def test_phase_b_flags_enabled():
  assert config.RTAB_MAP_AUTHORITY is True
  assert not hasattr(config, "TSDF_DIFF_SURFACE")
  assert not hasattr(config, "TSDF_MESH_ON_SAVE")
  assert not hasattr(config, "DIFF_REQUIRE_SLAM_QUALITY")


def test_rtab_gather_thresholds_sane():
  assert config.RTAB_MIN_GATHER_POINTS >= 100
  assert 0.0 < config.CLOUD_COLLAPSE_KEEP_RATIO < 1.0


def test_loop_closure_local_cloud_is_a_collapse():
  peak = 181013
  assert config.is_transient_cloud_collapse(4774, peak)
  assert not config.is_transient_cloud_collapse(peak, peak)
  assert not config.is_transient_cloud_collapse(peak + 20000, peak)
  assert not config.is_transient_cloud_collapse(400, 400)
