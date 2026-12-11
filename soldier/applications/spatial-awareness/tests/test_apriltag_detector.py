# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!tag36h11 detection returns a quad for ID 1, including a close marker."""

import numpy as np
import pytest

from handheld.app_settings import tag_size_m
from handheld.map_manager.apriltag_detector import detect_tags_bgr


def _identity():
  return np.eye(4, dtype=np.float64)


def _render_tag(cv2, tag_id: int, side: int = 200, canvas: int = 480):
  dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
  marker = cv2.aruco.generateImageMarker(dictionary, tag_id, side)
  image = np.full((canvas, canvas), 255, np.uint8)
  origin = (canvas - side) // 2
  image[origin:origin + side, origin:origin + side] = marker
  return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)


def test_detects_tag36h11_id_1():
  cv2 = pytest.importorskip("cv2")
  bgr = _render_tag(cv2, 1)
  tags = detect_tags_bgr(
    bgr, map_T_optical=_identity(), fx=500.0, fy=500.0, cx=240.0, cy=240.0, tag_size_m=0.162,
  )
  assert any(tag.tag_id == "1" and len(tag.corners) == 4 for tag in tags)


def test_blank_frame_returns_no_tags():
  cv2 = pytest.importorskip("cv2")
  bgr = np.full((480, 480, 3), 255, np.uint8)
  tags = detect_tags_bgr(
    bgr, map_T_optical=_identity(), fx=500.0, fy=500.0, cx=240.0, cy=240.0, tag_size_m=0.162,
  )
  assert tags == []


def test_tag_size_rejects_non_positive():
  assert tag_size_m({}) == 0.162
  assert tag_size_m({"apriltag_size_m": 0}) == 0.162
  assert tag_size_m({"apriltag_size_m": -1}) == 0.162
  assert tag_size_m({"apriltag_size_m": "nope"}) == 0.162
  assert tag_size_m({"apriltag_size_m": 0.2}) == 0.2
