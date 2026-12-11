# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import sys
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]


def _load():
  name = "ros_sources_under_test"
  if name in sys.modules:
    return sys.modules[name]
  path = _ROOT / "handheld" / "detection" / "ros_sources.py"
  spec = importlib.util.spec_from_file_location(name, path)
  mod = importlib.util.module_from_spec(spec)
  sys.modules[name] = mod
  spec.loader.exec_module(mod)
  return mod


class _Msg:
  def __init__(self, encoding, data, height, width):
    self.encoding = encoding
    self.data = data
    self.height = height
    self.width = width


def test_bgr_from_msg_copies_out_of_loaned_buffer():
  src = _load()
  payload = bytearray([10, 20, 30, 40, 50, 60])
  msg = _Msg("bgr8", memoryview(payload), 1, 2)
  bgr = src._bgr_from_msg(msg)
  assert bgr.shape == (1, 2, 3)
  payload[0] = 255
  assert int(bgr[0, 0, 0]) == 10
