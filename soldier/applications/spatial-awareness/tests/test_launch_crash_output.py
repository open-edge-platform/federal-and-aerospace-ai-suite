# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import io
import logging
from unittest.mock import Mock

from handheld.ros.launch_process import RosLaunchProcess


def _drain(lines, caplog):
  launch = RosLaunchProcess("slam.launch.py")
  launch._proc = Mock(stdout=io.StringIO("\n".join(lines) + "\n"))
  launch._proc.wait.return_value = 0
  with caplog.at_level(logging.INFO, logger="handheld.ros.launch_process"):
    launch._drain()


def test_native_error_context_is_preserved_on_child_crash(caplog):
  _drain([
    "[rtabmap-1] terminate called after throwing an instance of 'cv::Exception'",
    "[rtabmap-1]   what(): native exception details",
    "[ERROR] [rtabmap-1]: process has died [exit code -6]",
  ], caplog)
  assert "native exception details" in caplog.text
  assert "terminate called" in caplog.text


def test_crash_context_is_bounded(caplog):
  _drain([
    "old discarded output",
    *[f"recent output {i}" for i in range(25)],
    "[ERROR] [rtabmap-1]: process has died [exit code -6]",
  ], caplog)
  assert "old discarded output" not in caplog.text
  assert "recent output 0" in caplog.text
  assert "recent output 24" in caplog.text


def test_expected_sigint_does_not_report_crash_context(caplog):
  _drain([
    "ordinary shutdown output",
    "[ERROR] [rtabmap-1]: process has died [exit code -2]",
  ], caplog)
  assert "Output preceding process failure" not in caplog.text
  assert "ordinary shutdown output" not in caplog.text
