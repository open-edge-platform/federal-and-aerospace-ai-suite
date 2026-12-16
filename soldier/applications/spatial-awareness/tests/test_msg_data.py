# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import array

import numpy as np

from handheld.ros.msg_data import as_numpy_uint8


def test_as_numpy_uint8_views_memoryview_without_bytes():
  payload = bytearray([1, 2, 3, 4, 5])
  view = memoryview(payload)
  out = as_numpy_uint8(view)
  assert out.tolist() == [1, 2, 3, 4, 5]
  payload[0] = 9
  assert int(out[0]) == 9


def test_as_numpy_uint8_views_array_array():
  payload = array.array("B", [10, 20, 30, 40])
  out = as_numpy_uint8(payload)
  assert out.dtype == np.uint8
  assert out.tolist() == [10, 20, 30, 40]


def test_as_numpy_uint8_accepts_numpy():
  src = np.arange(6, dtype=np.uint8)
  out = as_numpy_uint8(src)
  assert out.tolist() == [0, 1, 2, 3, 4, 5]
