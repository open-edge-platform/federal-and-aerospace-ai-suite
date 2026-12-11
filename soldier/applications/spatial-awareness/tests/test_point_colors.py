# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import sys
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
_CODEC = _ROOT / "handheld" / "map_manager" / "points_codec.py"
_spec = importlib.util.spec_from_file_location("points_codec_under_test", _CODEC)
codec = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = codec
_spec.loader.exec_module(codec)


def test_colors_bin_roundtrip(tmp_path):
  path = tmp_path / "baseline_colors.bin"
  cols = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.5]], dtype=np.float32)
  codec.save_colors_bin(str(path), cols)
  loaded = codec.load_colors_bin(str(path), 2)
  assert loaded is not None
  assert loaded.shape == (2, 3)
  np.testing.assert_allclose(loaded[0], [1.0, 0.0, 0.0], atol=1 / 255)
  assert codec.load_colors_bin(str(path), 3) is None
