# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Gravity-up direction in the SLAM map frame from the RealSense IMU.

Each accepted accelerometer sample is rotated into the map frame with the
camera pose at that instant and folded into an exponential moving average.
Averaging in the map frame is what cancels walking accelerations; averaging
in the body frame (the previous design) only works while the device never
changes orientation, which made the estimate drift by tens of degrees after
a minute of mapping.
"""

from __future__ import annotations

import logging
import threading

import numpy as np

from handheld.map_manager import config

log = logging.getLogger(__name__)

_instance: GravityEstimator | None = None


class GravityEstimator:
    """!EMA of gravity-up unit vectors expressed in the SLAM map frame."""

    def __init__(self):
        self._lock = threading.Lock()
        self._mean = np.zeros(3, dtype=np.float64)
        self._anchor = np.zeros(3, dtype=np.float64)
        self._count = 0

    def reset(self) -> None:
        with self._lock:
            self._mean[:] = 0.0
            self._anchor[:] = 0.0
            self._count = 0

    def add_sample(self, up_map: np.ndarray) -> None:
        """!Fold one map-frame gravity-up unit vector into the running estimate.

        The sign convention is fixed by the first sample; later samples that
        point more than 90° away are negated so an ambiguous initial frame does
        not cancel valid readings.  Plain mean until ``IMU_GRAVITY_EMA_SAMPLES``,
        then an EMA with that window so pose drift from minutes ago cannot bias
        the current direction.
        """
        v = np.asarray(up_map, dtype=np.float64).reshape(3)
        n = float(np.linalg.norm(v))
        if n < 1e-9 or not np.all(np.isfinite(v)):
            return
        v = v / n
        with self._lock:
            if self._count == 0:
                self._anchor = v.copy()
            if np.dot(v, self._anchor) < 0.0:
                v = -v
            self._count += 1
            alpha = 1.0 / min(self._count, config.IMU_GRAVITY_EMA_SAMPLES)
            self._mean += alpha * (v - self._mean)

    def sample_count(self) -> int:
        with self._lock:
            return self._count

    def map_up_vector(self) -> np.ndarray | None:
        """!Averaged gravity-up unit vector in the map frame, or ``None`` until
        ``IMU_GRAVITY_MIN_SAMPLES`` have been accumulated."""
        with self._lock:
            if self._count < config.IMU_GRAVITY_MIN_SAMPLES:
                return None
            n = float(np.linalg.norm(self._mean))
            if n < 1e-6:
                return None
            return (self._mean / n).copy()


def get_estimator() -> GravityEstimator:
    global _instance
    if _instance is None:
        _instance = GravityEstimator()
    return _instance
