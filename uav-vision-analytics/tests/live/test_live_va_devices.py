# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Every inference device the host has runs a detection inside the deployed pipeline-server image."""

import pytest

from lib import devices, stack

pytestmark = pytest.mark.needs_docker


@pytest.mark.parametrize("device", ["cpu", "gpu", "npu"])
def test_detection_runs_on_every_device_the_host_has(dlsps, device):
    """A device whose node is present must infer: a broken GPU or NPU stack in a new image fails here instead of skipping."""
    if not devices.usable(device):
        pytest.skip(f"the host has no {device.upper()} (or UAV_TEST_DEVICES leaves it out)")
    result = devices.probe(device)
    if result is None:
        pytest.skip("the detection model is not built in the pipeline-server container (make model)")
    ok, output = result
    assert ok, f"gvadetect on {device.upper()} failed in {stack.DLSPS_CONTAINER}; set UAV_TEST_DEVICES to leave the device out on purpose:\n{output}"
